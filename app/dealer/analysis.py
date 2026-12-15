"""商品分析：价格、倒卖、跑商、制造、再生五种模式。

这是一个“本地数据计算器”：使用 SDE 物品/配方、本地市场价格缓存、市场盘口
与近 30 天成交历史，不主动发网络请求；界面上的刷新按钮负责更新本地数据。

统计口径（与原版尽量一致，并在界面说明）：
- 倒卖（纯改单）：最高买单价 × (1+中介费) 买入，最低卖单价 ×
  (1-销售税-中介费) 卖出；理想日利润 = 单件利润 × 交易量 × 0.5。
- 跑商：对选定的源/目标星域，分别计算“现买挂卖”和“挂买现卖”两种方式，
  取每单位利润更高的方式；交易量取两边较小的 30 日日均量（缺失时用当前盘口量）。
- 制造：复用制造利润排行，扣减成品销售税/中介费后重新计算利润；
  交易量优先使用 30 日日均量，缺失时使用当前卖单量。
- 再生：按局部精炼设置连续计算每单位物品的化矿价值；产物优先按买单估价，
  再扣销售税。直买按最低卖单，收购按最高买单 + 中介费。
- 没有历史成交数据时，交易量退回当前卖单量，并在行的 volume_source 中注明。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .. import config as cfgmod
from .. import utils
from .refining import RefiningCalculator

MODE_LABELS = {
    "price": "价格",
    "trade": "倒卖",
    "haul": "跑商",
    "manufacture": "制造",
    "reprocess": "再生",
}


class ProductAnalyzer:
    def __init__(self, store, market, config: dict):
        self.store = store
        self.market = market
        self.config = config or {}
        self.refining = RefiningCalculator(store, self.config)

    # ------------------------------------------------------------------
    # 基础数据
    # ------------------------------------------------------------------
    def _region_id(self, region_id=None):
        return int(region_id or self.config.get("region_id") or 10000002)

    def _region_name(self, region_id):
        for info in cfgmod.REGIONS.values():
            if int(info.get("id") or 0) == int(region_id):
                return info.get("name") or str(region_id)
        return str(region_id)

    def regions(self):
        """用于界面下拉框的星域列表。"""
        return [{"key": key, "id": int(info.get("id") or 0),
                 "name": info.get("name") or key}
                for key, info in cfgmod.REGIONS.items() if info.get("id")]

    def category_options(self):
        rows = self.store.q(
            "SELECT c.category_id, c.name, COUNT(t.type_id) AS n"
            " FROM categories c JOIN types t ON t.category_id=c.category_id"
            " WHERE t.published=1 AND t.market_group_id IS NOT NULL"
            " GROUP BY c.category_id, c.name ORDER BY c.name")
        return [{"id": int(r["category_id"]), "name": r["name"], "count": int(r["n"])}
                for r in rows]

    def _candidate_types(self, query="", category_id=None, group_id=None,
                         exclude_blueprints=True, limit=500):
        sql = ("SELECT t.type_id, t.name, t.name_en, t.group_id, t.category_id,"
               " t.market_group_id, t.volume,"
               " g.name AS group_name, g.name_en AS group_name_en,"
               " c.name AS category_name, c.name_en AS category_name_en"
               " FROM types t"
               " LEFT JOIN groups g ON g.group_id=t.group_id"
               " LEFT JOIN categories c ON c.category_id=t.category_id"
               " WHERE t.published=1 AND t.market_group_id IS NOT NULL")
        params = []
        if category_id:
            sql += " AND t.category_id=?"
            params.append(int(category_id))
        if group_id:
            sql += " AND t.group_id=?"
            params.append(int(group_id))
        if exclude_blueprints:
            sql += " AND t.category_id NOT IN (9,16)"
        query = (query or "").strip()
        if query:
            like = "%%%s%%" % query.replace("%", "")
            sql += " AND (t.name LIKE ? OR t.name_en LIKE ?)"
            params.extend([like, like])
        sql += " ORDER BY t.name LIMIT ?"
        params.append(int(limit))
        return [dict(r) for r in self.store.q(sql, params)]

    def _history_stats(self, type_ids, region_id, days=30):
        """返回 {type_id: {avg_volume, active_days, days}}；取最近 days 天有数据的日均量。"""
        type_ids = sorted({int(i) for i in type_ids if i})
        if not type_ids:
            return {}
        cutoff = (datetime.now(timezone.utc) - timedelta(days=int(days))).strftime("%Y-%m-%d")
        out = {}
        for part in utils.chunked(type_ids, 800):
            marks = ",".join("?" for _ in part)
            rows = self.store.q(
                "SELECT type_id, COUNT(*) AS days, SUM(volume) AS total_volume,"
                " SUM(CASE WHEN volume > 0 THEN 1 ELSE 0 END) AS active_days"
                " FROM market_history WHERE region_id=? AND type_id IN (%s)"
                " AND date >= ? GROUP BY type_id" % marks,
                [int(region_id)] + part + [cutoff])
            for row in rows:
                n = max(1, utils.as_int(row["days"]))
                out[int(row["type_id"])] = {
                    "avg_volume": utils.num(row["total_volume"]) / n,
                    "active_days": utils.as_int(row["active_days"]),
                    "days": utils.as_int(row["days"]),
                }
        return out

    @staticmethod
    def _volume_with_fallback(history_row, market_row, fallback_field="sell_volume"):
        """有历史就使用日均量，否则退回盘口量；返回 (量, 来源, 活跃天数)。"""
        if history_row and history_row.get("avg_volume"):
            return history_row["avg_volume"], "30日历史", history_row.get("active_days")
        value = utils.as_int((market_row or {}).get(fallback_field))
        return value, "当前卖单量", None

    def _fee_rates(self, sales_tax=None, broker_fee=None):
        return (
            utils.clamp(utils.num(self.config.get("market_sales_tax")
                                 if sales_tax is None else sales_tax), 0.0, 1.0),
            utils.clamp(utils.num(self.config.get("market_broker_fee")
                                 if broker_fee is None else broker_fee), 0.0, 1.0),
        )

    def _price_value(self, type_id, price_row, market_row, mode):
        """按指定口径取一个价格；缺失时按其它本地价格兜底。"""
        mode = str(mode or "sell")
        adjusted = utils.num((price_row or {}).get("adjusted_price"))
        average = utils.num((price_row or {}).get("average_price"))
        sell = utils.num((market_row or {}).get("sell"))
        buy = utils.num((market_row or {}).get("buy"))
        if mode == "buy" and buy:
            return buy, "买单"
        if mode == "sell" and sell:
            return sell, "卖单"
        if mode == "adjusted" and adjusted:
            return adjusted, "调整价"
        if mode == "average" and average:
            return average, "平均价"
        for value, label in ((buy, "买单"), (sell, "卖单"), (adjusted, "调整价"),
                             (average, "平均价")):
            if value:
                return value, label + "(兜底)"
        return 0.0, "无价格"

    # ------------------------------------------------------------------
    # 过滤 / 刷新
    # ------------------------------------------------------------------
    def _price_limit_ok(self, price, min_price, max_price):
        price = utils.num(price)
        if min_price and price < float(min_price):
            return False
        if max_price and price > float(max_price):
            return False
        return True

    def _refresh_candidates(self, mode, query, category_id, group_id, region_id,
                            dest_region_id, exclude_blueprints, limit,
                            refresh_max=120):
        """刷新当前筛选范围内需要用到的盘口与历史。返回刷新摘要。

        只刷新前 refresh_max 个候选，避免一次请求过多；制造模式由
        market.profit_ranking 自己处理（最多 400 个成品）。
        """
        refresh_max = max(1, int(refresh_max or 120))
        if mode == "manufacture":
            return {"ok": True, "note": "制造模式由利润排行刷新候选成品盘口。"}
        candidates = self._candidate_types(
            query, category_id, group_id, exclude_blueprints, refresh_max)
        if mode == "reprocess":
            candidates = self.refining.refinable_types(mode="all", query=query)
            if category_id:
                candidates = [r for r in candidates
                              if utils.as_int(r.get("category_id")) == int(category_id)]
            if group_id:
                candidates = [r for r in candidates
                              if utils.as_int(r.get("group_id")) == int(group_id)]
            candidates = candidates[:refresh_max]
        ids = [int(r["type_id"]) for r in candidates]
        materials = []
        if mode == "reprocess":
            for tid in ids:
                for mat in self.refining.materials_of(tid):
                    materials.append(mat["material_type_id"])
        results = []
        if ids:
            results.append(self.market.ensure_market_stats(
                ids, region_id=region_id, force=True))
        if mode == "haul" and ids:
            results.append(self.market.ensure_market_stats(
                ids, region_id=dest_region_id, force=True))
        if materials:
            results.append(self.market.ensure_market_stats(
                sorted(set(materials)), region_id=region_id, force=True))
        fetched = sum(utils.as_int(r.get("fetched")) for r in results)
        return {"ok": True, "candidates": len(ids), "fetched": fetched,
                "note": "已刷新前 %d 个候选的盘口。" % len(ids)}

    def refresh_prices(self):
        """刷新全局调整价/平均价（/markets/prices）。"""
        return self.market.ensure_prices(force=True)

    # ------------------------------------------------------------------
    # 五种模式
    # ------------------------------------------------------------------
    def _price_rows(self, query, category_id, group_id, region_id,
                    exclude_blueprints, limit, min_volume, min_price, max_price):
        candidates = self._candidate_types(
            query, category_id, group_id, exclude_blueprints, limit)
        ids = [r["type_id"] for r in candidates]
        prices = self.market.price_rows(ids)
        market = self.store.get_market_stats(ids, region_id)
        history = self._history_stats(ids, region_id)
        rows = []
        for item in candidates:
            tid = item["type_id"]
            price = prices.get(tid) or {}
            mk = market.get(tid) or {}
            sell = utils.num(mk.get("sell"))
            buy = utils.num(mk.get("buy"))
            volume, volume_source, active = self._volume_with_fallback(
                history.get(tid), mk)
            if min_volume and volume < float(min_volume):
                continue
            if not self._price_limit_ok(sell, min_price, max_price):
                continue
            spread = (sell - buy) if (sell and buy) else 0.0
            rows.append({
                "type_id": tid, "name": item["name"],
                "group_name": item.get("group_name") or "",
                "category_name": item.get("category_name") or "",
                "sell": sell, "buy": buy,
                "adjusted": utils.num(price.get("adjusted_price")),
                "average": utils.num(price.get("average_price")),
                "spread": spread,
                "spread_pct": (spread / buy * 100.0) if buy else 0.0,
                "volume": volume, "volume_source": volume_source,
                "active_days": active,
                "sell_volume": utils.as_int(mk.get("sell_volume")),
                "buy_volume": utils.as_int(mk.get("buy_volume")),
                "updated_at": mk.get("updated_at"),
                "price": sell,
            })
        rows.sort(key=lambda r: (-r["volume"], r["name"]))
        return rows

    def _trade_rows(self, query, category_id, group_id, region_id,
                    exclude_blueprints, limit, min_volume, min_price, max_price,
                    positive_only, sales_tax, broker_fee):
        candidates = self._candidate_types(
            query, category_id, group_id, exclude_blueprints, limit)
        ids = [r["type_id"] for r in candidates]
        market = self.store.get_market_stats(ids, region_id)
        history = self._history_stats(ids, region_id)
        rows = []
        for item in candidates:
            tid = item["type_id"]
            mk = market.get(tid) or {}
            buy = utils.num(mk.get("buy"))
            sell = utils.num(mk.get("sell"))
            if buy <= 0 or sell <= 0:
                continue
            buy_cost = buy * (1.0 + broker_fee)
            sell_revenue = sell * (1.0 - sales_tax - broker_fee)
            profit = sell_revenue - buy_cost
            margin = (profit / buy_cost) if buy_cost else None
            volume, volume_source, active = self._volume_with_fallback(
                history.get(tid), mk)
            if not self._price_limit_ok(sell, min_price, max_price):
                continue
            if min_volume and volume < float(min_volume):
                continue
            if positive_only and profit <= 0:
                continue
            ideal = max(0.0, profit * volume * 0.5)
            rows.append({
                "type_id": tid, "name": item["name"],
                "group_name": item.get("group_name") or "",
                "category_name": item.get("category_name") or "",
                "buy": buy, "sell": sell, "buy_cost": buy_cost,
                "sell_revenue": sell_revenue, "profit": profit,
                "margin": margin, "volume": volume,
                "volume_source": volume_source, "active_days": active,
                "sell_volume": utils.as_int(mk.get("sell_volume")),
                "buy_volume": utils.as_int(mk.get("buy_volume")),
                "ideal_profit": ideal, "price": sell,
            })
        rows.sort(key=lambda r: (-r["ideal_profit"], r["name"]))
        return rows

    def _haul_rows(self, query, category_id, group_id, region_id, dest_region_id,
                   exclude_blueprints, limit, min_volume, min_price, max_price,
                   positive_only, sales_tax, broker_fee):
        candidates = self._candidate_types(
            query, category_id, group_id, exclude_blueprints, limit)
        ids = [r["type_id"] for r in candidates]
        source = self.store.get_market_stats(ids, region_id)
        dest = self.store.get_market_stats(ids, dest_region_id)
        hist_source = self._history_stats(ids, region_id)
        hist_dest = self._history_stats(ids, dest_region_id)
        rows = []
        for item in candidates:
            tid = item["type_id"]
            a = source.get(tid) or {}
            b = dest.get(tid) or {}
            # 现买挂卖：源星域最低卖单直接买，目标星域最低卖单挂单卖
            a_profit = None
            if utils.num(a.get("sell")) > 0 and utils.num(b.get("sell")) > 0:
                a_cost = utils.num(a.get("sell"))
                a_rev = utils.num(b.get("sell")) * (1.0 - sales_tax - broker_fee)
                a_profit = a_rev - a_cost
            # 挂买现卖：源星域最高买单挂单买，目标星域最高买单直接卖
            b_profit = None
            if utils.num(a.get("buy")) > 0 and utils.num(b.get("buy")) > 0:
                b_cost = utils.num(a.get("buy")) * (1.0 + broker_fee)
                b_rev = utils.num(b.get("buy")) * (1.0 - sales_tax)
                b_profit = b_rev - b_cost
            if a_profit is None and b_profit is None:
                continue
            if b_profit is not None and (a_profit is None or b_profit > a_profit):
                method = "挂买现卖"
                cost = utils.num(a.get("buy")) * (1.0 + broker_fee)
                revenue = utils.num(b.get("buy")) * (1.0 - sales_tax)
                profit = b_profit
                fallback_field = "buy_volume"
            else:
                method = "现买挂卖"
                cost = utils.num(a.get("sell"))
                revenue = utils.num(b.get("sell")) * (1.0 - sales_tax - broker_fee)
                profit = a_profit
                fallback_field = "sell_volume"
            margin = (profit / cost) if cost else None
            hv_a = hist_source.get(tid)
            hv_b = hist_dest.get(tid)
            if hv_a and hv_b and hv_a.get("avg_volume") and hv_b.get("avg_volume"):
                volume = min(hv_a["avg_volume"], hv_b["avg_volume"])
                volume_source = "30日历史"
                active = min(hv_a.get("active_days") or 0, hv_b.get("active_days") or 0)
            else:
                volume = min(utils.as_int(a.get(fallback_field)),
                             utils.as_int(b.get(fallback_field)))
                volume_source = "当前盘口量"
                active = None
            # 价格过滤使用目标星域的卖出参考价
            dest_price = utils.num(b.get("sell")) or utils.num(b.get("buy"))
            if not self._price_limit_ok(dest_price, min_price, max_price):
                continue
            if min_volume and volume < float(min_volume):
                continue
            if positive_only and profit <= 0:
                continue
            ideal = max(0.0, profit * volume * 0.5)
            rows.append({
                "type_id": tid, "name": item["name"],
                "group_name": item.get("group_name") or "",
                "category_name": item.get("category_name") or "",
                "method": method, "source_price": utils.num(a.get("buy" if method == "挂买现卖" else "sell")),
                "dest_price": utils.num(b.get("buy" if method == "挂买现卖" else "sell")),
                "source_cost": cost, "dest_revenue": revenue,
                "profit": profit, "margin": margin,
                "volume": volume, "volume_source": volume_source,
                "active_days": active, "ideal_profit": ideal,
                "source_region": self._region_name(region_id),
                "dest_region": self._region_name(dest_region_id),
                "source_market": a, "dest_market": b,
                "price": dest_price,
            })
        rows.sort(key=lambda r: (-r["ideal_profit"], r["name"]))
        return rows

    def _manufacture_rows(self, query, category_id, group_id, region_id,
                          limit, min_volume, min_price, max_price, positive_only,
                          sales_tax, broker_fee, me, te, scan_limit,
                          refresh_market):
        ranking = self.market.profit_ranking(
            category_id=category_id, group_id=group_id, limit=max(1, int(scan_limit)),
            min_price=0, min_volume=0, sort="margin", me=me, te=te,
            activity="manufacturing", refresh_market=refresh_market,
            region_id=region_id, scan_limit=scan_limit, query=query)
        raw_rows = ranking.get("rows") or []
        ids = [r["type_id"] for r in raw_rows]
        history = self._history_stats(ids, region_id)
        market_stats = self.store.get_market_stats(ids, region_id)
        rows = []
        for item in raw_rows:
            tid = item["type_id"]
            # 利润排行已经带出了当前卖单量，但没有原始盘口明细；
            # 这里再用本地盘口补齐卖出量，以便缺历史时做交易量兜底。
            mk = market_stats.get(tid) or {}
            volume, volume_source, active = self._volume_with_fallback(
                history.get(tid), mk)
            if min_volume and volume < float(min_volume):
                continue
            price = utils.num(item.get("unit_price"))
            if not self._price_limit_ok(price, min_price, max_price):
                continue
            cost = utils.num(item.get("unit_cost"))
            net_price = price * (1.0 - sales_tax - broker_fee)
            profit = net_price - cost
            margin = (profit / cost) if cost else None
            if positive_only and profit <= 0:
                continue
            ideal = max(0.0, profit * volume)
            rows.append({
                "type_id": tid, "name": item.get("name"),
                "blueprint_type_id": item.get("blueprint_type_id"),
                "group_name": "", "category_name": "",
                "unit_cost": cost, "unit_price": price,
                "net_price": net_price, "profit": profit, "margin": margin,
                "volume": volume, "volume_source": volume_source,
                "active_days": active, "product": item.get("name"),
                "me": item.get("me"), "te": item.get("te"),
                "time_seconds": item.get("time_seconds") or 0,
                "time_text": item.get("time_text") or "-",
                "material_cost": item.get("material_cost") or 0.0,
                "job_cost": item.get("job_cost") or 0.0,
                "price_source": item.get("price_source"),
                "ideal_profit": ideal, "price": price,
            })
        rows.sort(key=lambda r: (-r["ideal_profit"], r["name"]))
        return rows

    def _reprocess_rows(self, query, category_id, group_id, region_id, limit,
                        min_volume, min_price, max_price, positive_only,
                        sales_tax, broker_fee, material_price_mode):
        types = self.refining.refinable_types(mode="all", query=query)
        if category_id:
            types = [t for t in types if utils.as_int(t.get("category_id")) == int(category_id)]
        if group_id:
            types = [t for t in types if utils.as_int(t.get("group_id")) == int(group_id)]
        if limit:
            types = types[:int(limit)]
        ids = [int(t["type_id"]) for t in types]
        market = self.store.get_market_stats(ids, region_id)
        history = self._history_stats(ids, region_id)
        # 化矿产物所有可能用到的材料
        material_ids = set()
        materials_by_type = {}
        for item in types:
            mats = self.refining.materials_of(int(item["type_id"]))
            materials_by_type[int(item["type_id"])] = mats
            material_ids.update(int(m["material_type_id"]) for m in mats)
        mat_market = self.store.get_market_stats(sorted(material_ids), region_id)
        mat_prices = self.market.price_rows(sorted(material_ids))
        rows = []
        for item in types:
            tid = int(item["type_id"])
            mk = market.get(tid) or {}
            sell = utils.num(mk.get("sell"))
            buy = utils.num(mk.get("buy"))
            volume, volume_source, active = self._volume_with_fallback(
                history.get(tid), mk)
            if min_volume and volume < float(min_volume):
                continue
            if not self._price_limit_ok(sell, min_price, max_price):
                continue
            info = self.refining.type_info(tid)
            portion = utils.as_int(info.get("portion_size")) or 1
            details = self.refining.yield_details(tid)
            fraction = utils.num(details.get("fraction"))
            value = 0.0
            for mat in materials_by_type.get(tid) or []:
                mid = int(mat["material_type_id"])
                base_qty = utils.as_int(mat["quantity"])
                price, _src = self._price_value(
                    mid, mat_prices.get(mid), mat_market.get(mid),
                    material_price_mode)
                value += base_qty * price * fraction / portion
            net_value = value * (1.0 - sales_tax)
            direct_cost = sell
            direct_profit = (net_value - direct_cost) if (direct_cost and net_value) else None
            direct_margin = (direct_profit / direct_cost
                             if direct_profit is not None and direct_cost else None)
            buy_cost = buy * (1.0 + broker_fee) if buy else 0.0
            buy_profit = (net_value - buy_cost) if (buy_cost and net_value) else None
            buy_margin = (buy_profit / buy_cost
                          if buy_profit is not None and buy_cost else None)
            if positive_only and (buy_profit is None or buy_profit <= 0) and \
                    (direct_profit is None or direct_profit <= 0):
                continue
            ideal = max(0.0, (buy_profit or 0.0) * volume)
            rows.append({
                "type_id": tid, "name": item.get("name"),
                "group_name": item.get("group_name") or "",
                "category_name": item.get("category_name") or "",
                "portion_size": portion, "reprocess_value": value,
                "reprocess_net_value": net_value,
                "direct_buy_cost": direct_cost, "direct_profit": direct_profit,
                "direct_margin": direct_margin,
                "buy_order_cost": buy_cost, "buy_order_profit": buy_profit,
                "buy_order_margin": buy_margin, "profit": buy_profit if buy_profit is not None else direct_profit,
                "margin": buy_margin if buy_margin is not None else direct_margin,
                "volume": volume, "volume_source": volume_source,
                "active_days": active, "ideal_profit": ideal,
                "material_price_mode": material_price_mode,
                "price": sell,
            })
        rows.sort(key=lambda r: (-r["ideal_profit"], r["name"]))
        return rows

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------
    def analyze(self, mode="price", query="", category_id=None, group_id=None,
                region_id=None, dest_region_id=None,
                min_volume=0, min_price=0, max_price=0, limit=None,
                me=None, te=None, exclude_blueprints=None,
                material_price_mode=None, positive_only=False,
                refresh_market=False, refresh_max=120, scan_limit=None,
                sales_tax=None, broker_fee=None) -> dict:
        mode = str(mode or "price")
        if mode not in MODE_LABELS:
            raise ValueError("未知的商品分析模式：%s" % mode)
        region_id = self._region_id(region_id)
        dest_region_id = int(dest_region_id or region_id)
        limit = utils.clamp(utils.as_int(limit or self.config.get("analysis_limit") or 300),
                            1, 2000)
        scan_limit = utils.clamp(
            utils.as_int(scan_limit or self.config.get("analysis_scan_limit") or 800),
            40, 3000)
        if me is None:
            me = utils.num(self.config.get("analysis_me"), 10)
        if te is None:
            te = utils.num(self.config.get("analysis_te"), 20)
        if exclude_blueprints is None:
            exclude_blueprints = bool(self.config.get("analysis_exclude_blueprints", True))
        material_price_mode = str(material_price_mode or
                                  self.config.get("analysis_material_price_mode") or "buy")
        if material_price_mode not in ("buy", "sell", "adjusted", "average"):
            material_price_mode = "buy"
        sales_tax, broker_fee = self._fee_rates(sales_tax, broker_fee)

        refresh_note = ""
        if refresh_market:
            summary = self._refresh_candidates(
                mode, query, category_id, group_id, region_id, dest_region_id,
                exclude_blueprints, limit, refresh_max)
            refresh_note = summary.get("note") or ""

        if mode == "price":
            rows = self._price_rows(
                query, category_id, group_id, region_id, exclude_blueprints,
                limit, min_volume, min_price, max_price)
        elif mode == "trade":
            rows = self._trade_rows(
                query, category_id, group_id, region_id, exclude_blueprints,
                limit, min_volume, min_price, max_price, positive_only,
                sales_tax, broker_fee)
        elif mode == "haul":
            rows = self._haul_rows(
                query, category_id, group_id, region_id, dest_region_id,
                exclude_blueprints, limit, min_volume, min_price, max_price,
                positive_only, sales_tax, broker_fee)
        elif mode == "manufacture":
            rows = self._manufacture_rows(
                query, category_id, group_id, region_id, limit, min_volume,
                min_price, max_price, positive_only, sales_tax, broker_fee,
                me, te, scan_limit, refresh_market)
        else:  # reprocess
            rows = self._reprocess_rows(
                query, category_id, group_id, region_id, limit, min_volume,
                min_price, max_price, positive_only, sales_tax, broker_fee,
                material_price_mode)
        return {
            "ok": True, "mode": mode, "mode_label": MODE_LABELS[mode],
            "rows": rows[:limit], "matched": len(rows),
            "region_id": region_id, "dest_region_id": dest_region_id,
            "sales_tax": sales_tax, "broker_fee": broker_fee,
            "me": me, "te": te, "exclude_blueprints": exclude_blueprints,
            "material_price_mode": material_price_mode,
            "refresh_note": refresh_note,
        }

    def history(self, type_id, region_id=None, days=30):
        region_id = self._region_id(region_id)
        rows = [dict(r) for r in self.store.q(
            "SELECT date, average, highest, lowest, volume, order_count"
            " FROM market_history WHERE type_id=? AND region_id=?"
            " ORDER BY date DESC LIMIT ?", (int(type_id), int(region_id), int(days)))]
        return rows

    def history_stats(self, type_id, region_id=None, days=30):
        return self._history_stats([int(type_id)], self._region_id(region_id), days).get(int(type_id))
