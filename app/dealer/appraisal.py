"""物资估价：剪贴板物品清单解析、市场价估值与可选精炼。

本模块不发起网络请求。价格来自本地 SQLite 的物价/盘口缓存；调用方可以在
提取估价前先刷新物价缓存。
"""

from __future__ import annotations

import re

from .. import utils
from .pricing import unit_prices
from .refining import RefiningCalculator


def normalize_name(value) -> str:
    text = str(value or "").strip().strip("\ufeff")
    text = text.replace("\u00a0", " ")
    text = re.sub(r"\s+", " ", text).strip()
    while text.endswith("*"):
        text = text[:-1].rstrip()
    return text


def parse_item_lines(text) -> list:
    """解析从 EVE 机库/合同复制出来的物品文本。

    每行通常以 Tab 分隔：名称、数量、……。也接受没有 Tab、末尾为数量的简单文本。
    """
    out = []
    for raw in str(text or "").splitlines():
        line = raw.strip("\ufeff\r\n ")
        if not line:
            continue
        fields = line.split("\t")
        if len(fields) >= 2 and fields[1].strip():
            name = fields[0]
            qty_text = fields[1]
        else:
            match = re.match(r"^(.*?)(?:\s+|[xX×])(\d[\d,]*)\s*$", line)
            if not match:
                continue
            name = match.group(1)
            qty_text = match.group(2)
        qty_text = qty_text.replace(",", "").replace(" ", "")
        if not re.fullmatch(r"\d+(?:\.\d+)?", qty_text or ""):
            continue
        qty = int(float(qty_text))
        name = normalize_name(name)
        if name and qty > 0:
            out.append({"name": name, "quantity": qty})
    return out


class TypeIndex:
    """名称（中文/英文）到 type_id 的本地索引。"""

    def __init__(self, store):
        self.store = store
        self.by_name = {}
        self._id_cache = {}
        rows = store.q("SELECT type_id, name, name_en FROM types WHERE published=1")
        for row in rows:
            for raw in (row["name"], row["name_en"]):
                key = normalize_name(raw).casefold()
                if key:
                    self.by_name.setdefault(key, row["type_id"])
        self._known_ids = {r["type_id"] for r in rows}

    def resolve(self, name):
        clean = normalize_name(name)
        key = clean.casefold()
        found = self.by_name.get(key)
        if found is not None:
            return found
        # 直接粘 type_id 的兼容
        if clean.isdigit() and int(clean) in self._known_ids:
            return int(clean)
        return None


class Appraiser:
    def __init__(self, store, market, config: dict, refining=None):
        self.store = store
        self.market = market
        self.config = config or {}
        self.refining = refining or RefiningCalculator(store, self.config)
        self.index = TypeIndex(store)

    # ------------------------------------------------------------------
    def appraise(self, text=None, items=None, settings=None, options=None,
                 skill_levels=None) -> dict:
        options = dict(options or {})
        refine_ores = bool(options.get("refine_ores", True))
        refine_other = bool(options.get("refine_other", False))
        discount = utils.clamp(utils.num(options.get("discount"), 1.0), 0.0, 10.0)
        freight = max(0.0, utils.num(options.get("freight"), 0.0))
        parsed = list(items) if items is not None else parse_item_lines(text)

        # 合并同名/同类型输入
        grouped = {}
        unresolved = []
        for item in parsed:
            name = normalize_name(item.get("name"))
            qty = max(0, utils.as_int(item.get("quantity")))
            if not name or not qty:
                continue
            type_id = self.index.resolve(name)
            if type_id is None:
                unresolved.append({"name": name, "quantity": qty})
                continue
            g = grouped.setdefault(type_id, {"type_id": type_id, "quantity": 0,
                                             "raw_name": name})
            g["quantity"] += qty

        type_ids = set(grouped.keys())
        metas = self.store.types_by_ids(sorted(type_ids)) if type_ids else {}
        out_ids = set()
        for type_id in type_ids:
            info = metas.get(type_id) or {}
            materials = self.refining.materials_of(type_id)
            if not materials:
                continue
            is_ore = utils.as_int(info.get("category_id")) == 25
            if is_ore and refine_ores:
                out_ids.update(m["material_type_id"] for m in materials)
            elif not is_ore and refine_other:
                out_ids.update(m["material_type_id"] for m in materials)

        all_price_ids = sorted(type_ids | out_ids)
        sell_prices = unit_prices(self.store, self.market, self.config, all_price_ids, "sell")
        buy_prices = unit_prices(self.store, self.market, self.config, all_price_ids, "buy")

        rows = []
        total_raw_sell = total_raw_buy = 0.0
        total_chosen_sell = total_chosen_buy = 0.0
        total_volume = 0.0
        for type_id, g in grouped.items():
            info = metas.get(type_id) or {}
            qty = utils.as_int(g["quantity"])
            name = info.get("name") or g.get("raw_name") or ("物品 %s" % type_id)
            volume_unit = utils.num(info.get("volume"))
            volume = volume_unit * qty
            sell_unit = utils.num(sell_prices.get(type_id))
            buy_unit = utils.num(buy_prices.get(type_id))
            raw_sell = qty * sell_unit
            raw_buy = qty * buy_unit
            total_raw_sell += raw_sell
            total_raw_buy += raw_buy
            total_volume += volume
            is_ore = utils.as_int(info.get("category_id")) == 25
            materials = self.refining.materials_of(type_id)
            can_refine = bool(materials)
            should_refine = bool(materials) and (
                (is_ore and refine_ores) or (not is_ore and refine_other))
            refined_sell = refined_buy = None
            leftover = 0
            refine_detail = None
            if should_refine:
                refine_detail = self.refining.reprocess_outputs(
                    type_id, qty, settings, skill_levels)
                leftover = refine_detail["leftover"]
                out_sell = out_buy = 0.0
                for mat_id, mat in refine_detail["materials"].items():
                    mat_qty = utils.as_int(mat.get("quantity"))
                    out_sell += mat_qty * utils.num(sell_prices.get(mat_id))
                    out_buy += mat_qty * utils.num(buy_prices.get(mat_id))
                # 不足一份的剩余物按原物品价格计入，避免低估。
                refined_sell = out_sell + leftover * sell_unit
                refined_buy = out_buy + leftover * buy_unit
            chosen_sell = refined_sell if should_refine else raw_sell
            chosen_buy = refined_buy if should_refine else raw_buy
            total_chosen_sell += chosen_sell
            total_chosen_buy += chosen_buy

            if should_refine:
                recommendation = ("精炼后更值钱" if refined_sell > raw_sell
                                  else "按原物品卖")
                method = "精炼后" + (" (余 %d)" % leftover if leftover else "")
            else:
                recommendation = ""
                method = "原物品"
            rows.append({
                "type_id": type_id,
                "name": name,
                "quantity": qty,
                "volume": volume,
                "sell_unit": sell_unit,
                "buy_unit": buy_unit,
                "raw_sell": raw_sell,
                "raw_buy": raw_buy,
                "refined_sell": refined_sell,
                "refined_buy": refined_buy,
                "leftover": leftover,
                "chosen_sell": chosen_sell,
                "chosen_buy": chosen_buy,
                "discounted_sell": chosen_sell * discount,
                "discounted_buy": chosen_buy * discount,
                "per_m3": (chosen_sell / volume) if volume > 0 else 0.0,
                "method": method,
                "recommendation": recommendation,
                "can_refine": can_refine,
                "is_ore": is_ore,
                "refine_detail": refine_detail,
            })
        rows.sort(key=lambda r: -r["discounted_sell"])
        total_disc_sell = total_chosen_sell * discount
        total_disc_buy = total_chosen_buy * discount
        return {
            "rows": rows,
            "unresolved": unresolved,
            "totals": {
                "raw_sell": total_raw_sell,
                "raw_buy": total_raw_buy,
                "refined_sell": total_chosen_sell,
                "refined_buy": total_chosen_buy,
                "discounted_sell": total_disc_sell,
                "discounted_buy": total_disc_buy,
                "freight": freight,
                "net_sell": total_disc_sell - freight,
                "net_buy": total_disc_buy - freight,
                "volume": total_volume,
                "item_types": len(rows),
                "quantity": sum(r["quantity"] for r in rows),
                "unresolved": len(unresolved),
            },
            "options": {
                "refine_ores": refine_ores,
                "refine_other": refine_other,
                "discount": discount,
                "freight": freight,
            },
            "price_note": "价格为本地缓存；卖单/买单优先用盘口，缺失时回退平均价。",
        }
