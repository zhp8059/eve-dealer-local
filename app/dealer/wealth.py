"""资产财富：资产估值、分类、快照和现金。

估值使用本地 SQLite 中的 ESI 物价缓存（调整价/平均价/盘口）；如果某个物品没有
物价，则退回 SDE 的基础价。没有 wallet scope 时，现金由用户手动设置。
"""

from __future__ import annotations

import datetime as _dt

from .. import utils


BUCKET_LABELS = {
    "inventory": "库存物资",
    "production": "生产物资",
    "plex": "金库/PLEX",
    "blueprint": "蓝图",
}


class WealthData:
    def __init__(self, store, market, config: dict):
        self.store = store
        self.market = market
        self.config = config
        self._blueprint_ids = None
        self._plex_ids = None

    # ------------------------------------------------------------------
    # 类别识别
    # ------------------------------------------------------------------
    @property
    def blueprint_ids(self) -> set:
        if self._blueprint_ids is None:
            try:
                self._blueprint_ids = {
                    r["blueprint_type_id"] for r in self.store.q(
                        "SELECT DISTINCT blueprint_type_id FROM blueprint_activities")
                    if r["blueprint_type_id"]
                }
            except Exception:
                self._blueprint_ids = set()
        return self._blueprint_ids

    @property
    def plex_ids(self) -> set:
        """PLEX / 伊甸币：金库统计的两种常见 PLEX 物品。"""
        if self._plex_ids is None:
            try:
                rows = self.store.q(
                    "SELECT type_id FROM types WHERE name=? OR name_en=?"
                    " OR name_en LIKE ?",
                    ("伊甸币", "PLEX", "%Pilot's License Extension%"))
                self._plex_ids = {r["type_id"] for r in rows if r["type_id"]}
            except Exception:
                self._plex_ids = set()
        return self._plex_ids

    def production_locations(self, scope: str) -> set:
        """把有进行中工业项目的设施/蓝图地点当作“生产物资”位置。"""
        try:
            rows = self.store.q(
                "SELECT facility_id AS location FROM industry_jobs"
                " WHERE scope=? AND status IN ('active','ready','paused')"
                " UNION "
                "SELECT blueprint_location_id AS location FROM industry_jobs"
                " WHERE scope=? AND status IN ('active','ready','paused')",
                (scope, scope))
            return {int(r["location"]) for r in rows
                    if r["location"] is not None}
        except Exception:
            return set()

    # ------------------------------------------------------------------
    # 价格
    # ------------------------------------------------------------------
    def _prices(self, type_ids, mode: str):
        type_ids = [int(i) for i in type_ids if i is not None]
        prices = self.market.price_rows(type_ids)
        stats = {}
        if mode in ("sell", "buy"):
            region_id = int(self.config.get("region_id") or 10000002)
            stats = self.store.get_market_stats(type_ids, region_id)
        out = {}
        for type_id in type_ids:
            p = prices.get(type_id) or {}
            st = stats.get(type_id) or {}
            unit = None
            if mode == "sell":
                unit = st.get("sell") or p.get("average_price")
            elif mode == "buy":
                unit = st.get("buy") or p.get("average_price")
            elif mode == "adjusted":
                unit = p.get("adjusted_price")
            elif mode == "base":
                unit = None
            else:
                unit = p.get("average_price")
            if not unit:
                unit = p.get("average_price") or p.get("adjusted_price") or 0.0
            out[type_id] = utils.num(unit)
        return out, prices

    # ------------------------------------------------------------------
    # 估值
    # ------------------------------------------------------------------
    def valuation(self, scope: str, price_mode: str = "average",
                  discount: float = 1.0) -> dict:
        scope = str(scope)
        discount = utils.clamp(utils.num(discount, 1.0), 0.0, 10.0)
        production = self.production_locations(scope)
        raw = [dict(r) for r in self.store.q(
            "SELECT a.type_id, a.location_id, SUM(a.quantity) AS quantity"
            " FROM assets a WHERE a.scope=? GROUP BY a.type_id, a.location_id",
            (scope,))]
        type_ids = sorted({r["type_id"] for r in raw if r["type_id"]})
        info = {}
        for part in utils.chunked(type_ids, 800):
            marks = ",".join("?" for _ in part)
            for row in self.store.q(
                    "SELECT t.type_id, t.name, t.name_en, t.base_price, t.volume,"
                    " t.category_id, t.group_id,"
                    " COALESCE(c.name, '') AS category_name,"
                    " COALESCE(g.name, '') AS group_name"
                    " FROM types t"
                    " LEFT JOIN categories c ON c.category_id=t.category_id"
                    " LEFT JOIN groups g ON g.group_id=t.group_id"
                    " WHERE t.type_id IN (%s)" % marks, part):
                info[row["type_id"]] = dict(row)
        prices, _ = self._prices(type_ids, price_mode)
        blueprints = self.blueprint_ids
        plex = self.plex_ids

        rows = {}
        for r in raw:
            type_id = r.get("type_id")
            qty = utils.as_int(r.get("quantity"))
            if not type_id or qty <= 0:
                continue
            if type_id in plex:
                bucket = "plex"
            elif type_id in blueprints:
                bucket = "blueprint"
            elif r.get("location_id") in production:
                bucket = "production"
            else:
                bucket = "inventory"
            meta = info.get(type_id) or {}
            unit = prices.get(type_id) or 0.0
            if not unit:
                unit = utils.num(meta.get("base_price"))
            key = (type_id, bucket)
            item = rows.get(key)
            if item is None:
                item = {
                    "type_id": type_id,
                    "name": meta.get("name") or "物品 %s" % type_id,
                    "name_en": meta.get("name_en") or "",
                    "category_name": meta.get("category_name") or "",
                    "group_name": meta.get("group_name") or "",
                    "bucket": bucket,
                    "bucket_label": BUCKET_LABELS.get(bucket, bucket),
                    "quantity": 0,
                    "unit_price": unit,
                    "value": 0.0,
                }
                rows[key] = item
            item["quantity"] += qty
            item["value"] += qty * unit

        rows = list(rows.values())
        for r in rows:
            r["value"] *= discount
        rows.sort(key=lambda r: (-r["value"], r["name"]))

        buckets = {k: 0.0 for k in BUCKET_LABELS}
        for r in rows:
            buckets[r["bucket"]] = buckets.get(r["bucket"], 0.0) + r["value"]
        cash_row = self.store.wallet_balance(scope) or {}
        cash = utils.num(cash_row.get("cash"))
        orders_value = self._orders_value(scope)
        summary = {
            "inventory_value": buckets.get("inventory", 0.0),
            "production_value": buckets.get("production", 0.0),
            "plex_value": buckets.get("plex", 0.0),
            "blueprint_value": buckets.get("blueprint", 0.0),
            "orders_value": orders_value,
            "cash": cash,
            "total_value": (sum(buckets.values()) + orders_value + cash),
            "asset_rows": len(rows),
            "cash_source": cash_row.get("source") or "",
        }
        return {
            "scope": scope,
            "rows": rows,
            "summary": summary,
            "price_mode": price_mode,
            "discount": discount,
            "price_note": "估值使用本地市场价缓存；无物价时退回 SDE 基础价。",
        }

    def _orders_value(self, scope: str) -> float:
        if not str(scope).startswith("char:"):
            return 0.0
        try:
            cid = int(str(scope).split(":", 1)[1])
        except ValueError:
            return 0.0
        row = self.store.q1(
            "SELECT COALESCE(SUM(price * volume_remain), 0) AS v"
            " FROM character_orders WHERE character_id=? AND is_buy_order=0",
            (cid,))
        return utils.num(row["v"] if row else 0.0)

    # ------------------------------------------------------------------
    # 快照 / 现金
    # ------------------------------------------------------------------
    @staticmethod
    def _today():
        return _dt.datetime.now().strftime("%Y-%m-%d")

    def save_snapshot(self, scope: str, snapshot_date: str = None,
                      valuation: dict = None) -> dict:
        snapshot_date = snapshot_date or self._today()
        val = valuation or self.valuation(scope)
        totals = dict(val.get("summary") or {})
        details = {
            "price_mode": val.get("price_mode"),
            "discount": val.get("discount"),
            "summary": totals,
            "top": (val.get("rows") or [])[:80],
        }
        self.store.save_asset_snapshot(scope, snapshot_date, totals, details)
        return {"scope": scope, "snapshot_date": snapshot_date, "summary": totals}

    def history(self, scope: str):
        return self.store.asset_snapshots(scope)

    def set_cash(self, scope: str, cash, source: str = "manual") -> dict:
        self.store.set_wallet_balance(scope, cash, source)
        return {"scope": scope, "cash": utils.num(cash), "source": source}

    def cash(self, scope: str) -> dict:
        row = self.store.wallet_balance(scope) or {"cash": 0.0, "source": ""}
        row["cash"] = utils.num(row.get("cash"))
        return row
