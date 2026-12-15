"""宏观经济：吉他制造市场环境与采购价格指数。

本模块是一个本地报表：
* 制造环境使用当前本地价格/盘口缓存，按原版“一般人标准”的主要参数扫描
  可制造产品：成品图 ME2/TE4、NPC 站无建筑加成、系统成本指数 5.5%、
  销售税 2.5%、挂单中介费 3.5%，利润率 >5% 记为有利润产品。
* 当前版本**不递归拆解组件**，组件的直接材料按市场价计；这会在报告里注明。
* 价格指数使用吉他本地盘口中间价与最近 30 天成交数据；缺失时退回调整价/平均价。
  ```样本指数 = 中间价 × 100 / 基础价```，按 30 天成交额加权。
"""

from __future__ import annotations

import time
from collections import defaultdict

from .. import config as cfgmod
from .. import industry, utils

MACRO_REGION_ID = 10000002
SALES_TAX = 0.025
BROKER_FEE = 0.035
TARGET_MARGIN = 0.05
SYSTEM_COST_INDEX = 0.055
PRODUCT_ME = 2.0
PRODUCT_TE = 4.0

PRICE_INDEX_GROUPS = (
    {
        "key": "minerals", "name": "矿物",
        "ids": (34, 35, 36, 37, 38, 39, 40, 11399),
        "base_override": {},
    },
    {
        "key": "planetary", "name": "行星产物",
        # 8 个 P4 产物 + 机器人技术（原版口径）
        "ids": (2870, 2875, 2869, 2872, 2871, 2867, 2868, 2876, 9848),
        "base_override": {},
    },
    {
        "key": "moon", "name": "月矿产物",
        "ids": (16670, 16671, 16672, 16673, 16678, 16679, 16680,
                16681, 16682, 16683, 17317),
        "base_override": {},
    },
    {
        "key": "fuel", "name": "燃料块",
        "ids": (4051, 4246, 4247, 4312),
        "base_override": {4051: 1000.0, 4246: 1000.0, 4247: 1000.0, 4312: 1000.0},
    },
)

_INDEX_HISTORY_KEY = "macro_price_index_history"


def all_sample_type_ids():
    out = set()
    for group in PRICE_INDEX_GROUPS:
        out.update(int(i) for i in group["ids"])
    return sorted(out)


def _history_stats(store, type_ids, region_id, days=30):
    type_ids = sorted({int(i) for i in type_ids if i})
    if not type_ids:
        return {}
    # 与商品分析一致：按真实有数据的天数取平均成交量。
    import datetime
    cutoff = (datetime.datetime.now(datetime.timezone.utc)
              - datetime.timedelta(days=int(days))).strftime("%Y-%m-%d")
    out = {}
    for part in utils.chunked(type_ids, 800):
        marks = ",".join("?" for _ in part)
        for row in store.q(
                "SELECT type_id, COUNT(*) AS days, SUM(volume) AS total_volume"
                " FROM market_history WHERE region_id=? AND type_id IN (%s)"
                " AND date >= ? GROUP BY type_id" % marks,
                [int(region_id)] + part + [cutoff]):
            n = max(1, utils.as_int(row["days"]))
            out[int(row["type_id"])] = utils.num(row["total_volume"]) / n
    return out


def _index_history(store):
    data = store.kv_get(_INDEX_HISTORY_KEY, {}) or {}
    if not isinstance(data, dict):
        data = {}
    return data


def _previous_value(history_list, today):
    prior = []
    for entry in history_list or []:
        if not isinstance(entry, dict):
            continue
        date = str(entry.get("date") or "")
        if date and date < today:
            prior.append(entry)
    if not prior:
        return None
    prior.sort(key=lambda x: str(x.get("date") or ""))
    return utils.num(prior[-1].get("value"))


def price_indices(store, market, region_id=MACRO_REGION_ID, record=True) -> dict:
    """计算四类采购价格指数；record=True 时写入当天的本地快照。"""
    region_id = int(region_id or MACRO_REGION_ID)
    ids = all_sample_type_ids()
    prices = market.price_rows(ids)
    stats = store.get_market_stats(ids, region_id)
    volume_history = _history_stats(store, ids, region_id)
    history = _index_history(store)
    today = time.strftime("%Y-%m-%d")
    groups = []
    for spec in PRICE_INDEX_GROUPS:
        samples = []
        total_value = 0.0
        weighted = 0.0
        for type_id in spec["ids"]:
            tid = int(type_id)
            info = store.type_by_id(tid) or {}
            price = prices.get(tid) or {}
            mstat = stats.get(tid) or {}
            buy = utils.num(mstat.get("buy"))
            sell = utils.num(mstat.get("sell"))
            adjusted = utils.num(price.get("adjusted_price"))
            average = utils.num(price.get("average_price"))
            if buy > 0 and sell > 0:
                mid, source = (buy + sell) / 2.0, "盘口中间价"
            elif buy > 0:
                mid, source = buy, "买单"
            elif sell > 0:
                mid, source = sell, "卖单"
            elif adjusted > 0:
                mid, source = adjusted, "调整价"
            elif average > 0:
                mid, source = average, "平均价"
            else:
                mid, source = 0.0, "无价格"
            base = utils.num(spec["base_override"].get(tid, info.get("base_price")))
            sample_index = ((mid * 100.0 / base) if (mid > 0 and base > 0) else None)
            volume = utils.num(volume_history.get(tid))
            volume_source = "30日历史"
            if volume <= 0:
                volume = utils.as_int(mstat.get("sell_volume"))
                volume_source = "当前卖单量"
            value = (volume * mid) if (volume > 0 and mid > 0) else 0.0
            if sample_index is not None:
                total_value += value
                weighted += value * sample_index
            samples.append({
                "type_id": tid, "name": info.get("name") or ("物品 %s" % tid),
                "base_price": base, "buy": buy, "sell": sell, "mid_price": mid,
                "price_source": source, "volume": volume,
                "volume_source": volume_source, "value": value,
                "sample_index": sample_index, "weight": 0.0,
            })
        index = (weighted / total_value) if total_value > 0 else None
        for sample in samples:
            sample["weight"] = ((sample["value"] / total_value * 100.0)
                                if total_value > 0 else 0.0)
        hist_list = list(history.get(spec["key"]) or [])
        previous = _previous_value(hist_list, today)
        change = (((index - previous) / previous * 100.0)
                  if (index is not None and previous) else None)
        groups.append({
            "key": spec["key"], "name": spec["name"], "index": index,
            "previous": previous, "change_pct": change,
            "total_value": total_value, "samples": samples,
        })
        if record and index is not None:
            # 当天只保留最后一次快照，限制历史长度。
            hist_list = [entry for entry in hist_list if entry.get("date") != today]
            hist_list.append({"date": today, "value": round(index, 4)})
            hist_list.sort(key=lambda entry: str(entry.get("date") or ""))
            history[spec["key"]] = hist_list[-180:]
    if record:
        store.kv_set(_INDEX_HISTORY_KEY, history)
    return {"region_id": region_id, "groups": groups, "date": today}


def index_history(store, group_key, region_id=MACRO_REGION_ID, days=30) -> list:
    """按本地 30 天成交历史估算某个价格指数的每日走势。"""
    spec = next((item for item in PRICE_INDEX_GROUPS if item["key"] == group_key), None)
    if not spec:
        return []
    import datetime
    cutoff = (datetime.datetime.now(datetime.timezone.utc)
              - datetime.timedelta(days=int(days))).strftime("%Y-%m-%d")
    ids = tuple(int(i) for i in spec["ids"])
    info = store.types_by_ids(ids)
    marks = ",".join("?" for _ in ids)
    by_date = defaultdict(dict)
    for row in store.q(
            "SELECT type_id, date, average, volume FROM market_history"
            " WHERE region_id=? AND type_id IN (%s) AND date>=?"
            " ORDER BY date" % marks, (int(region_id),) + ids + (cutoff,)):
        mid = utils.num(row["average"])
        volume = utils.as_int(row["volume"])
        if mid > 0 and volume > 0:
            by_date[row["date"]][int(row["type_id"])] = (mid, volume)
    out = []
    for date in sorted(by_date):
        daily = by_date[date]
        total_value = 0.0
        weighted = 0.0
        count = 0
        for tid in ids:
            data = daily.get(tid)
            if not data:
                continue
            mid, volume = data
            base = utils.num(spec["base_override"].get(tid, (info.get(tid) or {}).get("base_price")))
            if base <= 0:
                continue
            value = volume * mid
            total_value += value
            weighted += value * (mid * 100.0 / base)
            count += 1
        if total_value > 0 and count:
            out.append({
                "date": date, "index": weighted / total_value, "samples": count,
            })
    return out


def _candidate_products(store, limit=6000):
    """当前可制造、非势力物品的产品（直接使用 SDE）。"""
    base = (
        "FROM types t JOIN activity_products b ON b.product_type_id=t.type_id"
        " LEFT JOIN categories c ON c.category_id=t.category_id"
        " WHERE b.activity='manufacturing' AND t.published=1"
        " AND t.market_group_id IS NOT NULL"
        " AND COALESCE(t.meta_group_id, 0) != 4"
        " AND t.category_id NOT IN (9,16)"
    )
    total = store.q1("SELECT COUNT(DISTINCT t.type_id) AS n " + base)
    rows = [dict(r) for r in store.q(
        "SELECT DISTINCT t.type_id, t.name, t.group_id, t.category_id,"
        " t.market_group_id, t.meta_group_id, t.tech_level,"
        " b.blueprint_type_id, c.name AS category_name " + base +
        " ORDER BY t.type_id LIMIT ?", (int(limit),))]
    # 同一产品若有多个制造蓝图，只取第一个参与宏观扫描。
    seen = set()
    unique = []
    for row in rows:
        tid = int(row["type_id"])
        if tid in seen:
            continue
        seen.add(tid)
        unique.append(row)
    return unique, int((total or {"n": 0})["n"])


def _aggregate(rows):
    total = len(rows)
    profitable = [row for row in rows if row.get("margin", 0) > TARGET_MARGIN]
    profit_space = sum(row["profit"] * row["daily_volume"] for row in profitable)
    line_demand = sum((row["daily_volume"] / row["daily_output"])
                      for row in profitable if row.get("daily_output"))
    avg_profit = (sum(row["daily_profit_per_line"] for row in profitable) /
                  len(profitable)) if profitable else 0.0
    return {
        "products": total,
        "profitable": len(profitable),
        "prosperity": (len(profitable) / total) if total else 0.0,
        "profit_space": profit_space,
        "line_demand": line_demand,
        "average_profit": avg_profit,
    }


def _group_rows(rows, field):
    groups = defaultdict(list)
    for row in rows:
        groups[row.get(field)].append(row)
    out = []
    for key, items in groups.items():
        metrics = _aggregate(items)
        first = items[0] if items else {}
        name = first.get("category_name") if field == "category_id" else \
            ("T%s" % first.get("tech_level") if first.get("tech_level") else "未知")
        out.append({
            "key": key, "name": name or "未知", **metrics,
            "products": metrics["products"],
        })
    out.sort(key=lambda x: (-utils.num(x.get("profit_space")), -utils.num(x.get("products"))))
    return out


def manufacturing_environment(store, market, config, region_id=MACRO_REGION_ID,
                              scan_limit=6000) -> dict:
    """按原版“一般人标准”的主要参数计算制造市场环境。"""
    region_id = int(region_id or MACRO_REGION_ID)
    candidates, total_candidates = _candidate_products(store, scan_limit)
    if not candidates:
        return {
            "ok": True, "metrics": _aggregate([]), "rows": [],
            "by_category": [], "by_tech": [], "by_techlevel": [],
            "candidate_count": total_candidates, "computed_count": 0,
            "missing": total_candidates, "region_id": region_id,
            "notes": ["没有可制造且非势力的产品候选。"],
        }

    blueprint_ids = sorted({int(r["blueprint_type_id"]) for r in candidates
                            if r.get("blueprint_type_id")})
    material_ids = set()
    for part in utils.chunked(blueprint_ids, 400):
        marks = ",".join("?" for _ in part)
        for row in store.q(
                "SELECT DISTINCT material_type_id FROM activity_materials"
                " WHERE activity='manufacturing' AND blueprint_type_id IN (%s)" % marks,
                part):
            material_ids.add(int(row["material_type_id"]))
    product_ids = [int(r["type_id"]) for r in candidates]
    all_ids = sorted(set(product_ids) | material_ids)
    prices = market.price_rows(all_ids)
    market_stats = store.get_market_stats(all_ids, region_id)
    volume_history = _history_stats(store, product_ids, region_id)

    cfg = dict(config or {})
    cfg.update({
        "price_source": "jita_sell",
        "scc_surcharge": 0.04,
        "job_tax_rate": 0.0025,
        "alpha_clone_tax": 0.0,
        "include_job_cost": True,
        "include_job_tax": True,
        "material_rounding": "ceil",
        "structure_material_bonus": 0.0,
        "structure_time_bonus": 0.0,
        "structure_cost_bonus": 0.0,
    })
    rows = []
    missing = 0
    for candidate in candidates:
        tid = int(candidate["type_id"])
        bp_id = int(candidate.get("blueprint_type_id") or 0)
        if not bp_id:
            missing += 1
            continue
        detail = industry.product_breakdown(
            store, bp_id, "manufacturing", PRODUCT_ME, PRODUCT_TE, 1,
            prices, market_stats, cfg, None, None, cost_index=SYSTEM_COST_INDEX)
        unit_cost = utils.num(detail.get("unit_cost"))
        unit_price, _source = industry.resolve_price(
            prices.get(tid), market_stats.get(tid), cfg, tid)
        unit_price = utils.num(unit_price)
        if unit_cost <= 0 or unit_price <= 0:
            missing += 1
            continue
        net_price = unit_price * (1.0 - SALES_TAX - BROKER_FEE)
        profit = net_price - unit_cost
        margin = profit / unit_cost if unit_cost else 0.0
        volume = utils.num(volume_history.get(tid))
        if volume <= 0:
            volume = utils.as_int((market_stats.get(tid) or {}).get("sell_volume"))
        time_seconds = utils.num(detail.get("time_seconds"))
        units = utils.num(detail.get("units"))
        daily_output = (units * 86400.0 / time_seconds) if time_seconds > 0 else 0.0
        daily_profit_per_line = profit * daily_output
        rows.append({
            "type_id": tid, "name": candidate.get("name") or "",
            "category_id": candidate.get("category_id"),
            "category_name": candidate.get("category_name") or "",
            "tech_level": candidate.get("tech_level"),
            "blueprint_type_id": bp_id,
            "unit_cost": unit_cost, "unit_price": unit_price,
            "net_price": net_price, "profit": profit, "margin": margin,
            "daily_volume": volume, "time_seconds": time_seconds,
            "units_per_run": units, "daily_output": daily_output,
            "daily_profit_per_line": daily_profit_per_line,
        })
    metrics = _aggregate(rows)
    by_category = _group_rows(rows, "category_id")
    by_tech = _group_rows(rows, "tech_level")
    notes = [
        "参数：产品蓝图 ME2/TE4；NPC 空间站无建筑/改装件加成；系统成本指数 5.5%；"
        "NPC 设施税 0.25%；SCC 附加 4%；成品销售扣销售税 2.5% + 中介费 3.5%；"
        "利润率 >5% 记为有利润产品。",
        "利润空间 = Σ(有利润产品 × 日均交易量 × 单件利润)；"
        "产线需求 = Σ(日均交易量 / 单条产线日产量)；"
        "平均单线日利润 = 有利润产品的平均日利润（单线满产）。",
        "当前版本未递归拆解组件；组件直接材料按本地盘口/调整价的市场价计。"
        "这是和原版“组件全分解、反应不分解”的已知差异。",
        "材料和产品优先使用本地缓存盘口卖价；缺失盘口时退回调整价/平均价。"
        "势力物品（meta group 4）已排除。扫描使用本地缓存，不会自动联网更新。",
    ]
    return {
        "ok": True, "metrics": metrics, "rows": rows,
        "by_category": by_category, "by_tech": by_tech,
        "by_techlevel": by_tech, "candidate_count": total_candidates,
        "computed_count": len(rows), "missing": missing,
        "region_id": region_id,
        "notes": notes,
        "parameter": {
            "me": PRODUCT_ME, "te": PRODUCT_TE,
            "sales_tax": SALES_TAX, "broker_fee": BROKER_FEE,
            "target_margin": TARGET_MARGIN, "cost_index": SYSTEM_COST_INDEX,
        },
    }
