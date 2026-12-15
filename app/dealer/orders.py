"""角色市场订单：活动订单、订单历史、供销历史估算。

数据源是 EVE ESI：
    GET /characters/{character_id}/orders/            esi-markets.read_character_orders.v1
    GET /characters/{character_id}/orders/history/    同一 scope

本模块只需要现有内置 Client ID 已经注册的 scope，不额外要求钱包或公司授权。
"""

from __future__ import annotations

import time

from .. import utils


class OrdersData:
    def __init__(self, store, esi, config: dict):
        self.store = store
        self.esi = esi
        self.config = config

    # ------------------------------------------------------------------
    # 拉取
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize(item: dict, active: bool) -> dict:
        return {
            "order_id": item.get("order_id"),
            "type_id": item.get("type_id"),
            "region_id": item.get("region_id"),
            "location_id": item.get("location_id"),
            "is_buy_order": 1 if item.get("is_buy_order") else 0,
            "is_corporation": 1 if item.get("is_corporation") else 0,
            "price": item.get("price"),
            "volume_total": item.get("volume_total") or 0,
            "volume_remain": item.get("volume_remain") or 0,
            "min_volume": item.get("min_volume") or 0,
            "issued": item.get("issued"),
            "duration": item.get("duration") or 0,
            "state": "active" if active else (item.get("state") or "unknown"),
        }

    def fetch_character_orders(self, character_id: int) -> dict:
        character_id = int(character_id)
        data = self.esi.get_data(
            "/characters/%d/orders/" % character_id, character_id=character_id)
        rows = [self._normalize(item, True) for item in (data or [])
                if item.get("order_id") is not None]
        self.store.replace_character_orders(character_id, rows)
        utils.log("角色 %s：%d 个当前市场订单", character_id, len(rows))
        return {"count": len(rows), "character_id": character_id}

    def fetch_order_history(self, character_id: int) -> dict:
        character_id = int(character_id)
        data = self.esi.get_data(
            "/characters/%d/orders/history/" % character_id,
            character_id=character_id)
        rows = [self._normalize(item, False) for item in (data or [])
                if item.get("order_id") is not None]
        self.store.replace_order_history(character_id, rows)
        utils.log("角色 %s：%d 条历史订单", character_id, len(rows))
        return {"count": len(rows), "character_id": character_id}

    # ------------------------------------------------------------------
    # 查询视图
    # ------------------------------------------------------------------
    @staticmethod
    def _issued_ts(row: dict):
        return utils.parse_esi_time(row.get("issued"))

    @classmethod
    def expires_ts(cls, row: dict):
        issued = cls._issued_ts(row)
        if issued is None:
            return None
        duration = utils.as_int(row.get("duration")) or 0
        return issued + duration * 86400

    def _add_view_fields(self, rows, now=None):
        now = int(now if now is not None else time.time())
        names = self.store.type_names([r["type_id"] for r in rows])
        out = []
        for row in rows:
            item = dict(row)
            item["name"] = names.get(item.get("type_id")) or "物品 %s" % item.get("type_id")
            issued = self._issued_ts(item)
            expires = self.expires_ts(item)
            item["issued_ts"] = issued
            item["expires_ts"] = expires
            item["expires_text"] = utils.iso_utc(expires) if expires else ""
            item["remaining_text"] = (utils.fmt_duration(expires - now)
                                      if expires and expires > now else "已到期")
            out.append(item)
        return out

    def list_orders(self, character_id: int, active: bool = True) -> list:
        rows = (self.store.character_orders(character_id) if active
                else self.store.character_order_history(character_id))
        return self._add_view_fields(rows)

    def list_order_history(self, character_id: int, days: int = None) -> list:
        rows = self.store.character_order_history(character_id)
        if days is not None:
            cutoff = time.time() - float(days) * 86400
            rows = [r for r in rows
                    if (self._issued_ts(r) or 0) >= cutoff]
        return self._add_view_fields(rows)

    # ------------------------------------------------------------------
    # 统计
    # ------------------------------------------------------------------
    def summary(self, character_id: int) -> dict:
        rows = self.store.character_orders(character_id)
        sells = [r for r in rows if not r.get("is_buy_order")]
        buys = [r for r in rows if r.get("is_buy_order")]

        def value(orders):
            return sum(utils.num(r.get("price")) * utils.as_int(r.get("volume_remain"))
                       for r in orders)

        sell_value = value(sells)
        buy_value = value(buys)
        return {
            "count": len(rows),
            "sell_count": len(sells),
            "buy_count": len(buys),
            "sell_value": sell_value,
            "buy_value": buy_value,
            "sell_volume": sum(utils.as_int(r.get("volume_remain")) for r in sells),
            "buy_volume": sum(utils.as_int(r.get("volume_remain")) for r in buys),
            "sell_by_type": self._by_type(sells),
            "buy_by_type": self._by_type(buys),
        }

    def _by_type(self, orders) -> list:
        grouped = {}
        for r in orders:
            key = r.get("type_id")
            g = grouped.setdefault(key, {
                "type_id": key, "count": 0, "volume": 0,
                "value": 0.0, "orders": [],
            })
            g["count"] += 1
            g["volume"] += utils.as_int(r.get("volume_remain"))
            g["value"] += utils.num(r.get("price")) * utils.as_int(r.get("volume_remain"))
            g["orders"].append(r)
        names = self.store.type_names([k for k in grouped if k is not None])
        out = list(grouped.values())
        for row in out:
            row["name"] = names.get(row["type_id"]) or "物品 %s" % row["type_id"]
        out.sort(key=lambda x: -x["value"])
        return out

    def sales_summary(self, character_id: int, days: int = None) -> dict:
        """按订单历史估算的卖出成交。

        说明：ESI 的订单历史只给 issued/duration/state/volume_total/volume_remain，
        没有逐笔成交时间。这里按“订单创建时间”选窗口，并把
        volume_total-volume_remain 视为已成交数量（仅对卖单有效）。它是
        资产财富的快速估算，不等于钱包流水里的精确成交。
        """
        rows = self.store.character_order_history(character_id)
        cutoff = (time.time() - float(days) * 86400) if days is not None else None
        grouped = {}
        for r in rows:
            if r.get("is_buy_order"):
                continue
            issued = self._issued_ts(r) or 0
            if cutoff is not None and issued < cutoff:
                continue
            sold = max(0, utils.as_int(r.get("volume_total"))
                       - utils.as_int(r.get("volume_remain")))
            if sold <= 0:
                continue
            key = r.get("type_id")
            g = grouped.setdefault(key, {
                "type_id": key, "quantity": 0, "revenue": 0.0,
                "order_count": 0, "cost_known": True, "cost": 0.0,
            })
            g["quantity"] += sold
            g["revenue"] += sold * utils.num(r.get("price"))
            g["order_count"] += 1
            if r.get("cost") is None:
                g["cost_known"] = False
            else:
                g["cost"] += sold * utils.num(r.get("cost"))
        names = self.store.type_names([k for k in grouped if k is not None])
        out = []
        for key, g in grouped.items():
            row = dict(g)
            row["name"] = names.get(key) or "物品 %s" % key
            row["profit"] = (row["revenue"] - row["cost"]) if row["cost_known"] else None
            out.append(row)
        out.sort(key=lambda x: -x["revenue"])
        return {"rows": out, "days": days,
                "note": "按订单创建日期与 volume_total-volume_remain 估算，不含钱包流水。"}
