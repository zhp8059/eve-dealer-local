"""NPC 军团 LP 商店：缓存报价、按照原版口径计算 LP 兑换价值。

说明：
- NPC 军团/势力数据来自官方 SDE 的 npcCorporations.jsonl / factions.jsonl；
- LP 报价来自 ESI 公开接口 /loyalty/stores/{corporation_id}/offers/，不需要登录 scope；
- 报价中的 quantity 对蓝图类商品按原版 EVE Dealer 的口径视为“流程数”；
- 蓝图的“获得价值”按“制造产品出售价值”，并扣除直接制造材料成本，而不是
  使用蓝图自身的市场价（它通常没有参考意义）；
- 所需物品/制造材料按“所需物品价格口径”计价，产出按“获得商品价格口径”计价；
- 税费规则与原版一致：按买单买入时加中介费，按卖单出售时扣销售税+中介费。
"""

from __future__ import annotations

import glob
import json
import os
import zipfile

from .. import config as cfgmod
from .. import utils
from .pricing import PRICE_MODES, unit_prices


def localized_name(value, langs=("zh", "en")):
    if value is None:
        return None
    if isinstance(value, str):
        return value
    for lang in langs:
        if value.get(lang):
            return value[lang]
    for lang in ("zh", "en", "de", "fr", "ru", "ja", "ko", "es"):
        if value.get(lang):
            return value[lang]
    return next(iter(value.values()), None)


def _find_sde_zip(zip_path=None):
    if zip_path:
        return zip_path
    preferred = os.path.join(cfgmod.SDE_DIR, "sde-latest-jsonl.zip")
    if os.path.isfile(preferred):
        return preferred
    candidates = glob.glob(os.path.join(cfgmod.SDE_DIR, "*.zip"))
    return candidates[0] if candidates else None


def ensure_npc_data(store, zip_path=None, langs=("zh", "en")) -> dict:
    """如果本地还没有 NPC 军团/势力，则从本地 SDE zip 懒加载。"""
    corp_count = store.q1("SELECT COUNT(*) AS n FROM npc_corporations")
    faction_count = store.q1("SELECT COUNT(*) AS n FROM npc_factions")
    corp_n = utils.as_int(corp_count["n"]) if corp_count else 0
    faction_n = utils.as_int(faction_count["n"]) if faction_count else 0
    if corp_n > 0 and faction_n > 0:
        return {"cached": True, "npc_corporations": corp_n, "npc_factions": faction_n}
    path = _find_sde_zip(zip_path)
    if not path or not os.path.isfile(path):
        raise FileNotFoundError("找不到本地 SDE 压缩包；请先在设置中更新 SDE。")
    factions = []
    corporations = []
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        if "factions.jsonl" in names:
            with zf.open("factions.jsonl") as fh:
                for raw in fh:
                    record = json.loads(raw.decode("utf-8"))
                    factions.append((
                        utils.as_int(record.get("_key")),
                        localized_name(record.get("name"), langs),
                        localized_name(record.get("name"), ("en",)),
                        utils.as_int(record.get("corporationID")),
                        utils.as_int(record.get("militiaCorporationID")),
                    ))
        if "npcCorporations.jsonl" in names:
            with zf.open("npcCorporations.jsonl") as fh:
                for raw in fh:
                    record = json.loads(raw.decode("utf-8"))
                    lp_tables = record.get("lpOfferTables") or []
                    corporations.append((
                        utils.as_int(record.get("_key")),
                        localized_name(record.get("name"), langs),
                        localized_name(record.get("name"), ("en",)),
                        utils.as_int(record.get("factionID")) or None,
                        record.get("tickerName"),
                        utils.jdumps(lp_tables),
                        1 if lp_tables else 0,
                        1 if record.get("deleted") else 0,
                    ))
    if not corporations:
        raise RuntimeError("SDE 中没有 NPC 军团数据。")
    with store.conn() as c:
        c.execute("DELETE FROM npc_corporations")
        c.execute("DELETE FROM npc_factions")
        if factions:
            c.executemany(
                "INSERT INTO npc_factions(faction_id,name,name_en,corporation_id,"
                "militia_corporation_id) VALUES(?,?,?,?,?)", factions)
        c.executemany(
            "INSERT INTO npc_corporations(corporation_id,name,name_en,faction_id,"
            "ticker,lp_offer_tables,has_lp_store,deleted) VALUES(?,?,?,?,?,?,?,?)",
            corporations)
        c.commit()
    return {"cached": False, "npc_corporations": len(corporations),
            "npc_factions": len(factions)}


class LPStoreService:
    def __init__(self, store, esi, config: dict):
        self.store = store
        self.esi = esi
        self.config = config or {}
        self.languages = tuple(self.config.get("sde_languages") or ("zh", "en"))

    def ensure_npc_data(self, zip_path=None):
        return ensure_npc_data(self.store, zip_path, self.languages)

    def factions(self) -> list:
        return [dict(r) for r in self.store.q(
            "SELECT * FROM npc_factions ORDER BY name COLLATE NOCASE")]

    def corporations(self, faction_id=None, query: str = "", only_lp: bool = True) -> list:
        sql = ("SELECT c.*, f.name AS faction_name, f.name_en AS faction_name_en"
               " FROM npc_corporations c"
               " LEFT JOIN npc_factions f ON f.faction_id=c.faction_id"
               " WHERE 1=1")
        params = []
        if only_lp:
            sql += " AND c.has_lp_store=1 AND c.deleted=0"
        if faction_id is not None:
            if int(faction_id) == 0:
                sql += " AND c.faction_id IS NULL"
            else:
                sql += " AND c.faction_id=?"
                params.append(int(faction_id))
        query = (query or "").strip()
        if query:
            sql += " AND (c.name LIKE ? OR c.name_en LIKE ? OR c.ticker LIKE ?)"
            like = "%%%s%%" % query
            params.extend([like, like, like])
        sql += " ORDER BY COALESCE(f.name,''), c.name COLLATE NOCASE"
        return [dict(r) for r in self.store.q(sql, params)]

    def corp_by_id(self, corporation_id):
        row = self.store.q1(
            "SELECT c.*, f.name AS faction_name FROM npc_corporations c"
            " LEFT JOIN npc_factions f ON f.faction_id=c.faction_id"
            " WHERE c.corporation_id=?", (int(corporation_id),))
        return dict(row) if row else None

    def cached_state(self, corporation_id) -> dict:
        row = self.store.q1(
            "SELECT * FROM lp_store_state WHERE corporation_id=?",
            (int(corporation_id),))
        return dict(row) if row else {}

    def load_offers(self, corporation_id) -> list:
        rows = self.store.q(
            "SELECT * FROM lp_offers WHERE corporation_id=? ORDER BY offer_id",
            (int(corporation_id),))
        out = []
        for row in rows:
            offer = dict(row)
            offer["required_items"] = utils.jloads(
                offer.get("required_items") or "[]", []) or []
            out.append(offer)
        return out

    def refresh_offers(self, corporation_id, force: bool = True) -> int:
        if self.esi is None:
            raise RuntimeError("没有可用的 ESI 客户端。")
        cid = int(corporation_id)
        path = "/loyalty/stores/%d/offers/" % cid
        data = self.esi.get_data(path, force=force)
        if not isinstance(data, list):
            raise RuntimeError("LP 商店返回格式异常。")
        now = utils.now()
        rows = []
        for item in data:
            if not isinstance(item, dict):
                continue
            offer_id = utils.as_int(item.get("offer_id"))
            type_id = utils.as_int(item.get("type_id"))
            if not offer_id or not type_id:
                continue
            rows.append((
                cid,
                offer_id,
                type_id,
                utils.as_int(item.get("quantity")),
                utils.as_int(item.get("lp_cost")),
                utils.num(item.get("isk_cost")),
                utils.as_int(item.get("ak_cost")),
                utils.jdumps(item.get("required_items") or []),
                now,
            ))
        with self.store.conn() as c:
            c.execute("DELETE FROM lp_offers WHERE corporation_id=?", (cid,))
            c.executemany(
                "INSERT OR REPLACE INTO lp_offers(corporation_id,offer_id,type_id,"
                "quantity,lp_cost,isk_cost,ak_cost,required_items,fetched_at)"
                " VALUES(?,?,?,?,?,?,?,?,?)", rows)
            c.execute(
                "INSERT INTO lp_store_state(corporation_id,fetched_at,offer_count,error)"
                " VALUES(?,?,?,NULL) ON CONFLICT(corporation_id) DO UPDATE SET"
                " fetched_at=excluded.fetched_at, offer_count=excluded.offer_count,"
                " error=NULL", (cid, now, len(rows)))
            c.commit()
        return len(rows)


class LPEvaluator:
    def __init__(self, store, market, config: dict):
        self.store = store
        self.market = market
        self.config = config or {}
        self._blueprint_cache = {}

    def blueprint_info(self, type_id) -> dict:
        type_id = int(type_id)
        if type_id in self._blueprint_cache:
            return self._blueprint_cache[type_id]
        row = self.store.type_by_id(type_id) or {}
        info = {"is_blueprint": utils.as_int(row.get("category_id")) == 9,
                "has_manufacturing": False, "materials": [], "products": []}
        if info["is_blueprint"]:
            activities = self.store.blueprint_activities(type_id)
            manufacturing = activities.get("manufacturing") or {}
            info["has_manufacturing"] = bool(manufacturing)
            info["materials"] = list(manufacturing.get("materials") or [])
            info["products"] = list(manufacturing.get("products") or [])
        self._blueprint_cache[type_id] = info
        return info

    def evaluate(self, offers, output_mode=None, required_mode=None,
                 sales_tax=None, broker_fee=None) -> list:
        output_mode = output_mode or self.config.get("lp_output_price_mode") or "sell"
        required_mode = required_mode or self.config.get("lp_required_price_mode") or "buy"
        if output_mode not in PRICE_MODES:
            output_mode = "sell"
        if required_mode not in PRICE_MODES:
            required_mode = "buy"
        if sales_tax is None:
            sales_tax = self.config.get("lp_sales_tax")
        if broker_fee is None:
            broker_fee = self.config.get("lp_broker_fee")
        sales_tax = utils.clamp(utils.num(sales_tax), 0.0, 1.0)
        broker_fee = utils.clamp(utils.num(broker_fee), 0.0, 1.0)

        all_ids = set()
        offer_infos = []
        for offer in offers or []:
            type_id = utils.as_int(offer.get("type_id"))
            if not type_id:
                continue
            info = self.blueprint_info(type_id)
            offer_infos.append((offer, info))
            all_ids.add(type_id)
            for req in offer.get("required_items") or []:
                rid = utils.as_int(req.get("type_id"))
                if rid:
                    all_ids.add(rid)
            if info["is_blueprint"] and info["has_manufacturing"]:
                for material in info["materials"]:
                    mid = utils.as_int(material.get("type_id"))
                    if mid:
                        all_ids.add(mid)
                for product in info["products"]:
                    pid = utils.as_int(product.get("type_id"))
                    if pid:
                        all_ids.add(pid)

        ids = sorted(all_ids)
        output_prices = unit_prices(self.store, self.market, self.config, ids, output_mode)
        required_prices = unit_prices(self.store, self.market, self.config, ids, required_mode)
        names = self.store.type_names(ids)

        def buy_price(type_id):
            price = utils.num(required_prices.get(int(type_id)))
            if required_mode == "buy":
                price *= 1.0 + broker_fee
            return price

        def sell_price(type_id):
            price = utils.num(output_prices.get(int(type_id)))
            if output_mode == "sell":
                price *= max(0.0, 1.0 - sales_tax - broker_fee)
            return price

        rows = []
        for offer, info in offer_infos:
            type_id = utils.as_int(offer.get("type_id"))
            itype = self.store.type_by_id(type_id) or {}
            quantity = max(0, utils.as_int(offer.get("quantity")))
            lp_cost = max(0, utils.as_int(offer.get("lp_cost")))
            isk_cost = utils.num(offer.get("isk_cost"))
            ak_cost = max(0, utils.as_int(offer.get("ak_cost")))
            required_items = []
            required_cost = 0.0
            missing = []
            for req in offer.get("required_items") or []:
                rid = utils.as_int(req.get("type_id"))
                qty = max(0, utils.as_int(req.get("quantity")))
                if not rid or not qty:
                    continue
                unit_price = buy_price(rid)
                cost = unit_price * qty
                required_cost += cost
                required_items.append({
                    "type_id": rid,
                    "name": names.get(rid) or ("物品 %s" % rid),
                    "quantity": qty,
                    "unit_price": unit_price,
                    "cost": cost,
                })
                if unit_price <= 0:
                    missing.append(names.get(rid) or str(rid))

            income = 0.0
            manufacturing_cost = 0.0
            bp_materials = []
            bp_products = []
            valuation_note = ""
            if info["is_blueprint"] and info["has_manufacturing"]:
                runs = max(1, quantity)
                for material in info["materials"]:
                    mid = utils.as_int(material.get("type_id"))
                    qty = max(0, utils.as_int(material.get("quantity"))) * runs
                    unit_price = buy_price(mid)
                    cost = unit_price * qty
                    manufacturing_cost += cost
                    bp_materials.append({
                        "type_id": mid,
                        "name": names.get(mid) or ("物品 %s" % mid),
                        "quantity": qty,
                        "unit_price": unit_price,
                        "cost": cost,
                    })
                    if unit_price <= 0:
                        missing.append(names.get(mid) or str(mid))
                for product in info["products"]:
                    pid = utils.as_int(product.get("type_id"))
                    qty = max(0, utils.as_int(product.get("quantity"))) * runs
                    unit_price = sell_price(pid)
                    value = unit_price * qty
                    income += value
                    bp_products.append({
                        "type_id": pid,
                        "name": names.get(pid) or ("物品 %s" % pid),
                        "quantity": qty,
                        "unit_price": unit_price,
                        "value": value,
                    })
                    if unit_price <= 0:
                        missing.append(names.get(pid) or str(pid))
                kind = "蓝图"
                quantity_label = "%d 流程" % runs
                valuation_note = "蓝图按制造后产品价值和直接材料成本估值"
            elif info["is_blueprint"]:
                income = sell_price(type_id) * quantity
                kind = "蓝图(无配方)"
                quantity_label = "%d 件" % quantity
                valuation_note = "蓝图没有制造配方，按蓝图自身市场价估值"
                if sell_price(type_id) <= 0:
                    missing.append(names.get(type_id) or str(type_id))
            else:
                income = sell_price(type_id) * quantity
                kind = "物品"
                quantity_label = "%d 件" % quantity
                if sell_price(type_id) <= 0:
                    missing.append(names.get(type_id) or str(type_id))

            profit = income - manufacturing_cost - required_cost - isk_cost
            profit_per_lp = None
            if lp_cost > 0 and ak_cost == 0:
                profit_per_lp = profit / lp_cost
            rows.append({
                "corporation_id": utils.as_int(offer.get("corporation_id")),
                "offer_id": utils.as_int(offer.get("offer_id")),
                "type_id": type_id,
                "name": names.get(type_id) or itype.get("name") or ("物品 %s" % type_id),
                "kind": kind,
                "quantity": quantity,
                "quantity_label": quantity_label,
                "lp_cost": lp_cost,
                "isk_cost": isk_cost,
                "ak_cost": ak_cost,
                "required_items": required_items,
                "required_cost": required_cost,
                "income": income,
                "manufacturing_cost": manufacturing_cost,
                "bp_materials": bp_materials,
                "bp_products": bp_products,
                "profit": profit,
                "profit_per_lp": profit_per_lp,
                "valuation_note": valuation_note,
                "missing_prices": sorted(set(missing)),
                "output_mode": output_mode,
                "required_mode": required_mode,
                "sales_tax": sales_tax,
                "broker_fee": broker_fee,
            })

        def sort_key(row):
            ratio = row.get("profit_per_lp")
            if ratio is None:
                return (1, -(row.get("profit") or 0.0))
            return (0, -ratio)

        rows.sort(key=sort_key)
        return rows
