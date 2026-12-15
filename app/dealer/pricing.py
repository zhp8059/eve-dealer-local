"""商人模块共用的价格口径。"""

from __future__ import annotations

from .. import utils


PRICE_MODES = {
    "average": "平均价",
    "adjusted": "调整价",
    "sell": "卖单",
    "buy": "买单",
    "base": "SDE 基础价",
}


def unit_prices(store, market, config: dict, type_ids, mode: str = "average") -> dict:
    """批量取本地缓存中的单价。

    sell/buy 优先用当前星域盘口；盘口缺失或只有平均价时使用平均价；
    完全没有物价时使用 adjusted_price，再没有就使用 SDE base_price。
    本函数不发起网络请求；调用方需要时先调用 market.ensure_prices()。
    """
    ids = sorted({int(i) for i in (type_ids or []) if i})
    if not ids:
        return {}
    prices = market.price_rows(ids) if market is not None else {}
    stats = {}
    if mode in ("sell", "buy"):
        region_id = int(config.get("region_id") or 10000002)
        stats = store.get_market_stats(ids, region_id)
    out = {}
    for type_id in ids:
        p = prices.get(type_id) or {}
        st = stats.get(type_id) or {}
        if mode == "sell":
            unit = st.get("sell") or p.get("average_price") or p.get("adjusted_price")
        elif mode == "buy":
            unit = st.get("buy") or p.get("average_price") or p.get("adjusted_price")
        elif mode == "adjusted":
            unit = p.get("adjusted_price") or p.get("average_price")
        else:
            unit = p.get("average_price") or p.get("adjusted_price")
        if not unit:
            ty = store.type_by_id(type_id) or {}
            unit = ty.get("base_price") or 0.0
        out[type_id] = utils.num(unit)
    return out
