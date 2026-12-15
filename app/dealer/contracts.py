"""公开合同分析：缓存候选合同、分批抓取合同物品、估算蓝图拷贝制造。

ESI 的公开合同列表对一个星域可能有数万条，因此本模块先按合同标题筛选
疑似蓝图/BPC 的合同，只缓存这些候选合同；用户再分批拉取候选合同的物品列表。
不需要新增任何 ESI scope。公开合同列表没有 `status`/`buyout` 字段，价格使用列表
中的 `price`（item_exchange 的成交价；auction 的起拍价）。

成本估算复用现有的工业内核：
- 材料数量/制造费用来自 SDE 蓝图配方与当前本地物价缓存；
- 估价使用配置的价格来源（默认吉他卖单，盘口缺失时回退调整价/平均价）；
- 成本指数使用当前配置空间站所在星系的制造成本指数；
- 建筑/改装件只应用设置里的手动减免项，没有读取具体建筑和改装件。
发明成本的“评论”计 SDE 发明材料与制造费用；设置页选了发明解码器时，
还会计入该解码器的成功率/流程修正和本地价格。仍不包含 T1 拷贝成本。
"""

from __future__ import annotations

from .. import industry, utils
from . import invention as inventionmod


BLUEPRINT_TITLE_KEYWORDS = (
    "blueprint", "blueprints", "bpc", "blueprint copy", "blueprint copies",
    "copy", "copies", "蓝图", "拷贝", "复制", "图纸",
)

CATEGORY_ANCIENT = "挖坟任务"
CATEGORY_INVENTED = "发明获得"
CATEGORY_ORIGINAL = "原本拷贝"
CATEGORY_UNKNOWN = "未知"
CATEGORY_MIXED = "混合"


def is_blueprint_title(title) -> bool:
    """标题是否像蓝图/BPC 合同。只用于减少需要拉取物品的合同数量。"""
    text = str(title or "").casefold()
    if not text:
        return False
    return any(keyword in text for keyword in BLUEPRINT_TITLE_KEYWORDS)


def be_int(value, default=0):
    try:
        return int(value)
    except Exception:
        return default


class ContractService:
    """公开合同的本地缓存与分批扫描。"""

    def __init__(self, store, esi, config: dict):
        self.store = store
        self.esi = esi
        self.config = config or {}

    # ------------------------------------------------------------------
    # 列表刷新
    # ------------------------------------------------------------------
    def refresh_region(self, region_id, max_pages: int = 200) -> dict:
        """拉取一个星域的全部公开合同，并缓存标题疑似蓝图/BPC 的候选合同。"""
        if self.esi is None:
            raise RuntimeError("没有可用的 ESI 客户端。")
        region_id = int(region_id)
        path = "/contracts/public/%d/" % region_id
        rows = self.esi.get_paged(path, max_pages=max_pages)
        if not isinstance(rows, list):
            raise RuntimeError("公开合同列表返回格式异常。")
        now = utils.now()
        now_iso = utils.iso_utc()
        candidates = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if row.get("type") not in ("item_exchange", "auction"):
                continue
            if not is_blueprint_title(row.get("title")):
                continue
            candidates.append(row)
        with self.store.conn() as c:
            # 先标记为“本次列表未出现”，随后把本次快照中仍然存在的候选改回 1。
            c.execute("UPDATE public_contracts SET listed=0 WHERE region_id=?", (region_id,))
            for row in candidates:
                contract_id = be_int(row.get("contract_id"))
                if not contract_id:
                    continue
                c.execute(
                    "INSERT INTO public_contracts("
                    "contract_id, region_id, type, title, price, reward, collateral, volume,"
                    " issuer_id, issuer_corporation_id, date_issued, date_expired,"
                    " days_to_complete, start_location_id, end_location_id, for_corporation,"
                    " listed, listed_at, fetched_at"
                    ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?) "
                    "ON CONFLICT(contract_id) DO UPDATE SET"
                    " region_id=excluded.region_id, type=excluded.type, title=excluded.title,"
                    " price=excluded.price, reward=excluded.reward,"
                    " collateral=excluded.collateral, volume=excluded.volume,"
                    " issuer_id=excluded.issuer_id,"
                    " issuer_corporation_id=excluded.issuer_corporation_id,"
                    " date_issued=excluded.date_issued, date_expired=excluded.date_expired,"
                    " days_to_complete=excluded.days_to_complete,"
                    " start_location_id=excluded.start_location_id,"
                    " end_location_id=excluded.end_location_id,"
                    " for_corporation=excluded.for_corporation, listed=1,"
                    " listed_at=excluded.listed_at, fetched_at=excluded.fetched_at",
                    (contract_id, region_id, row.get("type"), row.get("title"),
                     utils.num(row.get("price")), utils.num(row.get("reward")),
                     utils.num(row.get("collateral")), utils.num(row.get("volume")),
                     be_int(row.get("issuer_id")), be_int(row.get("issuer_corporation_id")),
                     row.get("date_issued"), row.get("date_expired"),
                     be_int(row.get("days_to_complete")), be_int(row.get("start_location_id")),
                     be_int(row.get("end_location_id")),
                     1 if row.get("for_corporation") else 0, now, now))
            c.execute(
                "INSERT INTO contract_scan_state(region_id,last_listed_at) VALUES(?,?)"
                " ON CONFLICT(region_id) DO UPDATE SET"
                " last_listed_at=excluded.last_listed_at",
                (region_id, now))
            c.commit()
        listed = self.store.q1(
            "SELECT COUNT(*) AS n FROM public_contracts WHERE region_id=? AND listed=1",
            (region_id,))
        return {
            "total": len(rows),
            "candidates": len(candidates),
            "listed": utils.as_int((listed or {})["n"]) if listed else 0,
            "last_listed_at": now,
        }

    # ------------------------------------------------------------------
    # 计数/批次扫描
    # ------------------------------------------------------------------
    def count_pending(self, region_id) -> int:
        row = self.store.q1(
            "SELECT COUNT(*) AS n FROM public_contracts"
            " WHERE region_id=? AND listed=1 AND items_scanned_at IS NULL"
            " AND (date_expired IS NULL OR date_expired > ?)",
            (int(region_id), utils.iso_utc()))
        return utils.as_int(row["n"]) if row else 0

    def stats(self, region_id) -> dict:
        region_id = int(region_id)
        now_iso = utils.iso_utc()
        base = ("SELECT COUNT(*) AS n FROM public_contracts"
                " WHERE region_id=? AND listed=1")
        unexpired = " AND (date_expired IS NULL OR date_expired > ?)"
        def one(sql, params):
            row = self.store.q1(sql, params)
            return utils.as_int(row["n"]) if row else 0
        candidates = one(base, (region_id,))
        pending = one(base + " AND items_scanned_at IS NULL" + unexpired,
                      (region_id, now_iso))
        scanned = one(base + " AND items_scanned_at IS NOT NULL AND scan_error IS NULL"
                      + unexpired, (region_id, now_iso))
        failed = one(base + " AND scan_error IS NOT NULL", (region_id,))
        bpc = one(base + " AND items_scanned_at IS NOT NULL AND scan_error IS NULL"
                  " AND EXISTS (SELECT 1 FROM contract_items i"
                  " WHERE i.contract_id=public_contracts.contract_id"
                  " AND i.is_blueprint_copy=1)" + unexpired, (region_id, now_iso))
        state = self.store.q1(
            "SELECT last_listed_at,last_scan_at FROM contract_scan_state WHERE region_id=?",
            (region_id,))
        return {
            "candidates": candidates,
            "pending": pending,
            "scanned": scanned,
            "failed": failed,
            "bpc_contracts": bpc,
            "last_listed_at": utils.as_int(state["last_listed_at"]) if state else 0,
            "last_scan_at": utils.as_int(state["last_scan_at"]) if state else 0,
        }

    def retry_failed(self, region_id) -> int:
        with self.store.conn() as c:
            cur = c.execute(
                "UPDATE public_contracts SET items_scanned_at=NULL, scan_error=NULL"
                " WHERE region_id=? AND listed=1 AND scan_error IS NOT NULL",
                (int(region_id),))
            c.commit()
            return int(cur.rowcount or 0)

    def _fetch_items(self, contract_id):
        try:
            items = self.esi.get_data("/contracts/public/items/%d/" % int(contract_id))
        except Exception as exc:
            return int(contract_id), None, str(exc) or exc.__class__.__name__
        if not isinstance(items, list):
            return int(contract_id), None, "合同物品返回格式异常"
        return int(contract_id), items, None

    @staticmethod
    def _item_row(item, idx):
        return (
            utils.as_int(item.get("record_id")) or (idx + 1),
            utils.as_int(item.get("item_id")),
            utils.as_int(item.get("type_id")),
            utils.as_int(item.get("quantity")),
            1 if item.get("is_included") else 0,
            1 if item.get("is_blueprint_copy") else 0,
            utils.as_int(item.get("material_efficiency")),
            utils.as_int(item.get("time_efficiency")),
            utils.as_int(item.get("runs")),
        )

    def scan_pending(self, region_id, limit=None, progress=None) -> dict:
        """分批拉取未扫描候选合同的物品列表。"""
        if self.esi is None:
            raise RuntimeError("没有可用的 ESI 客户端。")
        region_id = int(region_id)
        if limit is None:
            limit = be_int(self.config.get("contract_scan_batch"), 80)
        limit = max(1, min(int(limit), 2000))
        now_iso = utils.iso_utc()
        pending = [dict(r) for r in self.store.q(
            "SELECT contract_id FROM public_contracts"
            " WHERE region_id=? AND listed=1 AND items_scanned_at IS NULL"
            " AND (date_expired IS NULL OR date_expired > ?)"
            " ORDER BY date_issued DESC LIMIT ?",
            (region_id, now_iso, limit))]
        ids = [utils.as_int(r.get("contract_id")) for r in pending]
        if not ids:
            return {"scanned": 0, "ok": 0, "errors": 0, "bpc_contracts": 0,
                    "pending_remaining": self.count_pending(region_id), "total": 0}
        workers = max(1, min(be_int(self.config.get("concurrency"), 4), 8, len(ids)))
        total = len(ids)
        done = ok = errors = bpc_contracts = 0
        for chunk in utils.chunked(ids, workers):
            if hasattr(self.esi, "map_concurrent"):
                results = self.esi.map_concurrent(self._fetch_items, chunk, workers=workers)
            else:
                results = [self._fetch_items(cid) for cid in chunk]
            now = utils.now()
            with self.store.conn() as c:
                for contract_id, items, error in results:
                    if error is not None:
                        c.execute(
                            "UPDATE public_contracts SET items_scanned_at=?, scan_error=?"
                            " WHERE contract_id=?",
                            (now, str(error)[:500], int(contract_id)))
                        errors += 1
                        continue
                    c.execute("DELETE FROM contract_items WHERE contract_id=?", (int(contract_id),))
                    has_bpc = False
                    for idx, item in enumerate(items or []):
                        if not isinstance(item, dict):
                            continue
                        row = self._item_row(item, idx)
                        if row[5]:
                            has_bpc = True
                        c.execute(
                            "INSERT OR REPLACE INTO contract_items("
                            "contract_id,record_id,item_id,type_id,quantity,is_included,"
                            "is_blueprint_copy,material_efficiency,time_efficiency,runs,fetched_at"
                            ") VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                            (int(contract_id),) + row + (now,))
                    c.execute(
                        "UPDATE public_contracts SET items_scanned_at=?, scan_error=NULL"
                        " WHERE contract_id=?", (now, int(contract_id)))
                    ok += 1
                    if has_bpc:
                        bpc_contracts += 1
                c.commit()
            done += len(results)
            if progress:
                progress(done, total, ok, errors, bpc_contracts)
        with self.store.conn() as c:
            c.execute(
                "INSERT INTO contract_scan_state(region_id,last_scan_at) VALUES(?,?)"
                " ON CONFLICT(region_id) DO UPDATE SET"
                " last_scan_at=excluded.last_scan_at",
                (region_id, utils.now()))
            c.commit()
        return {
            "scanned": total,
            "ok": ok,
            "errors": errors,
            "bpc_contracts": bpc_contracts,
            "pending_remaining": self.count_pending(region_id),
            "total": total,
        }

    # ------------------------------------------------------------------
    # 读取已扫描合同
    # ------------------------------------------------------------------
    def list_scanned(self, region_id) -> list:
        """返回包含蓝图拷贝的已扫描合同及其全部物品。"""
        now_iso = utils.iso_utc()
        contracts = [dict(r) for r in self.store.q(
            "SELECT c.* FROM public_contracts c"
            " WHERE c.region_id=? AND c.listed=1 AND c.items_scanned_at IS NOT NULL"
            " AND c.scan_error IS NULL"
            " AND (c.date_expired IS NULL OR c.date_expired > ?)"
            " AND EXISTS (SELECT 1 FROM contract_items i"
            " WHERE i.contract_id=c.contract_id AND i.is_blueprint_copy=1)",
            (int(region_id), now_iso))]
        if not contracts:
            return []
        items_by_id = {}
        ids = [utils.as_int(c.get("contract_id")) for c in contracts]
        for part in utils.chunked(ids, 500):
            marks = ",".join("?" for _ in part)
            for row in self.store.q(
                    "SELECT * FROM contract_items WHERE contract_id IN (%s)" % marks,
                    part):
                item = dict(row)
                items_by_id.setdefault(item["contract_id"], []).append(item)
        out = []
        for contract in contracts:
            cid = contract["contract_id"]
            out.append({"contract": contract, "items": items_by_id.get(cid, [])})
        return out


class ContractAnalyzer:
    """把合同中的蓝图拷贝转换成制造/收益估算。"""

    def __init__(self, store, market, config: dict, cost_index=None,
                 bonuses=None, skill_levels=None):
        self.store = store
        self.market = market
        self.config = config or {}
        self.price_region_id = be_int(self.config.get("region_id"), 10000002)
        self._price_rows = {}
        self._market_rows = {}
        self._loaded_prices = set()
        self._loaded_market = set()
        self._breakdown_cache = {}
        self._invention_cache = {}
        self.skill_levels = skill_levels or {}
        self.bonuses = bonuses if bonuses is not None else self._manual_bonuses()
        self.station_id = be_int(self.config.get("station_id"))
        self.system_id = self._resolve_system()
        self.cost_index = cost_index
        if self.cost_index is None:
            self.cost_index = industry.cost_index_for(
                store, self.system_id, "manufacturing") if self.system_id else 0.0
        self.invention_cost_index = (
            industry.cost_index_for(store, self.system_id, "invention")
            if self.system_id else 0.0)

    def _manual_bonuses(self) -> dict:
        def factor(key):
            bonus = utils.clamp(utils.num(self.config.get(key)), 0.0, 1.0)
            return 1.0 - bonus
        return {
            "material_factor": factor("structure_material_bonus"),
            "time_factor": factor("structure_time_bonus"),
            "cost_factor": factor("structure_cost_bonus"),
        }

    def _resolve_system(self):
        if self.station_id:
            row = self.store.q1(
                "SELECT solar_system_id FROM stations WHERE station_id=?",
                (self.station_id,))
            if row and row["solar_system_id"]:
                return utils.as_int(row["solar_system_id"])
        current = self.store.kv_get("current_system_id")
        if current:
            return be_int(current)
        best = industry.best_cost_index_system(self.store, "manufacturing")
        if best:
            return utils.as_int(best.get("system_id"))
        return None

    def _ensure_prices(self, ids):
        ids = sorted({int(i) for i in ids if i})
        missing_price = [i for i in ids if i not in self._loaded_prices]
        if missing_price:
            if self.market is not None:
                self._price_rows.update(self.market.price_rows(missing_price) or {})
            self._loaded_prices.update(missing_price)
        missing_market = [i for i in ids if i not in self._loaded_market]
        if missing_market:
            self._market_rows.update(
                self.store.get_market_stats(missing_market, self.price_region_id) or {})
            self._loaded_market.update(missing_market)

    def unit_price(self, type_id) -> float:
        type_id = int(type_id)
        self._ensure_prices([type_id])
        price, _source = industry.resolve_price(
            self._price_rows.get(type_id) or {},
            self._market_rows.get(type_id) or {},
            self.config, type_id)
        return utils.num(price)

    @staticmethod
    def category_for_product(product: dict) -> str:
        if not product:
            return CATEGORY_UNKNOWN
        tech = utils.as_int(product.get("tech_level"))
        meta = utils.as_int(product.get("meta_group_id"))
        if tech >= 2:
            return CATEGORY_INVENTED
        if meta >= 4:
            return CATEGORY_ANCIENT
        return CATEGORY_ORIGINAL

    def primary_product(self, blueprint_type_id):
        acts = self.store.blueprint_activities(int(blueprint_type_id))
        manufacturing = acts.get("manufacturing") or {}
        products = manufacturing.get("products") or []
        return products[0] if products else None

    def category_for(self, blueprint_type_id) -> str:
        product = self.primary_product(blueprint_type_id)
        if not product:
            return CATEGORY_UNKNOWN
        return self.category_for_product(
            self.store.type_by_id(product.get("type_id")) or {})

    def _manufacturing_result(self, blueprint_type_id, me, te, runs):
        key = (int(blueprint_type_id), utils.num(me), utils.num(te), int(runs))
        if key in self._breakdown_cache:
            return self._breakdown_cache[key]
        acts = self.store.blueprint_activities(int(blueprint_type_id))
        manufacturing = acts.get("manufacturing")
        if not manufacturing:
            self._breakdown_cache[key] = None
            return None
        material_ids = [m.get("type_id") for m in manufacturing.get("materials") or []]
        product_ids = [p.get("type_id") for p in manufacturing.get("products") or []]
        self._ensure_prices(material_ids + product_ids)
        result = industry.product_breakdown(
            self.store, int(blueprint_type_id), "manufacturing",
            me, te, runs, self._price_rows, self._market_rows, self.config,
            self.bonuses, self.skill_levels, self.cost_index, {}, {})
        self._breakdown_cache[key] = result
        return result

    def _invention_result(self, source_blueprint_id):
        key = ("invention", int(source_blueprint_id))
        if key in self._breakdown_cache:
            return self._breakdown_cache[key]
        acts = self.store.blueprint_activities(int(source_blueprint_id))
        invention = acts.get("invention")
        if not invention:
            self._breakdown_cache[key] = None
            return None
        material_ids = [m.get("type_id") for m in invention.get("materials") or []]
        product_ids = [p.get("type_id") for p in invention.get("products") or []]
        self._ensure_prices(material_ids + product_ids)
        result = industry.product_breakdown(
            self.store, int(source_blueprint_id), "invention",
            0, 0, 1, self._price_rows, self._market_rows, self.config,
            self.bonuses, self.skill_levels, self.invention_cost_index, {}, {})
        self._breakdown_cache[key] = result
        return result

    def invention_cost(self, blueprint_type_id, target_runs):
        """估算发明出目标 BPC 的期望成本；可应用设置页选择的发明解码器。"""
        bp_type = int(blueprint_type_id)
        target_runs = max(1, utils.as_int(target_runs, 1))
        key = (bp_type, target_runs)
        if key in self._invention_cache:
            return self._invention_cache[key]
        decryptor = inventionmod.decryptor_info(
            self.config.get("invention_decryptor_type_id") or 0)
        decryptor_cost = self.unit_price(decryptor["type_id"]) if decryptor else 0.0
        sources = self.store.q(
            "SELECT blueprint_type_id, quantity, probability"
            " FROM activity_products WHERE product_type_id=? AND activity='invention'",
            (bp_type,))
        best = None
        for row in sources:
            source_bp = utils.as_int(row["blueprint_type_id"])
            result = self._invention_result(source_bp)
            if not result or not result.get("available"):
                continue
            target = None
            for product in result.get("products") or []:
                if utils.as_int(product.get("type_id")) == bp_type:
                    target = product
                    break
            if target is None:
                continue
            probability = utils.num(row["probability"]) or utils.num(target.get("probability")) or 1.0
            runs_per_success = (utils.as_int(target.get("quantity"))
                                or utils.as_int(row["quantity"]) or 1)
            cost = utils.num(result.get("total_cost"))
            if decryptor:
                probability *= utils.num(decryptor.get("probability_multiplier"), 1.0)
                probability = min(1.0, probability)
                runs_per_success = max(
                    1, runs_per_success + utils.as_int(decryptor.get("runs_modifier")))
                cost += decryptor_cost
            expected = cost / max(probability, 0.001) * (
                target_runs / max(1, runs_per_success))
            if best is None or expected < best:
                best = expected
        self._invention_cache[key] = best
        return best

    def bpc_detail(self, item) -> dict:
        bp_type = utils.as_int(item.get("type_id"))
        copies = max(1, utils.as_int(item.get("quantity"), 1))
        runs = max(1, utils.as_int(item.get("runs"), 1))
        total_runs = runs * copies
        me = utils.as_int(item.get("material_efficiency"))
        te = utils.as_int(item.get("time_efficiency"))
        result = self._manufacturing_result(bp_type, me, te, total_runs)
        if not result or not result.get("available"):
            return None
        category = self.category_for(bp_type)
        revenue = 0.0
        for product in result.get("products") or []:
            revenue += utils.num(product.get("quantity")) * self.unit_price(product.get("type_id"))
        invention_cost = None
        bpo_price = None
        if category == CATEGORY_INVENTED:
            invention_cost = self.invention_cost(bp_type, total_runs)
        elif category == CATEGORY_ORIGINAL:
            # 约原图价：按合同里这一蓝图记录的实际份数计
            bpo_price = self.unit_price(bp_type) * copies
        product_row = result.get("product") or {}
        return {
            "type_id": bp_type,
            "name": (self.store.type_by_id(bp_type) or {}).get("name") or ("蓝图 %s" % bp_type),
            "category": category,
            "me": me,
            "te": te,
            "copies": copies,
            "runs": runs,
            "total_runs": total_runs,
            "material_cost": utils.num(result.get("material_cost")),
            "job_cost": utils.num(result.get("job_cost")),
            "total_manufacturing_cost": utils.num(result.get("total_cost")),
            "revenue": revenue,
            "time_seconds": utils.num(result.get("time_seconds")),
            "invention_cost": invention_cost,
            "bpo_price": bpo_price,
            "product_name": (self.store.type_by_id(product_row.get("type_id")) or {}).get("name"),
            "product_quantity": utils.as_int(product_row.get("quantity")),
        }

    def analyze_contract(self, contract: dict, items: list) -> dict:
        bpc_items = [item for item in (items or [])
                     if utils.as_int(item.get("is_blueprint_copy"))]
        if not bpc_items:
            return None
        details = []
        for item in bpc_items:
            detail = self.bpc_detail(item)
            if detail:
                details.append(detail)
        if not details:
            return None
        contract_price = utils.num(contract.get("price"))
        material_cost = sum(d["material_cost"] for d in details)
        job_cost = sum(d["job_cost"] for d in details)
        revenue = sum(d["revenue"] for d in details)
        time_seconds = sum(d["time_seconds"] for d in details)
        total_cost = contract_price + material_cost + job_cost
        profit = revenue - total_cost
        category_set = sorted({d["category"] for d in details})
        if len(category_set) == 1:
            category = category_set[0]
        else:
            category = CATEGORY_MIXED
        if len({(d["me"], d["te"]) for d in details}) == 1:
            me_te = "%d/%d" % (details[0]["me"], details[0]["te"])
        else:
            me_te = "多种"
        names = []
        for detail in details:
            if detail["name"] not in names:
                names.append(detail["name"])
        name_summary = " + ".join(names[:3]) + (" 等" if len(names) > 3 else "")
        invention_cost = sum(d["invention_cost"] or 0.0 for d in details)
        bpo_price = sum(d["bpo_price"] or 0.0 for d in details)
        comment = ""
        if category == CATEGORY_ANCIENT:
            comment = ("蓝图成本占总成本 %.2f%%"
                       % ((contract_price / total_cost * 100.0) if total_cost else 0.0))
        elif category == CATEGORY_INVENTED:
            if invention_cost > 0:
                comment = ("约发明成本 %.2f%%（未计T1拷贝）"
                           % (contract_price / invention_cost * 100.0))
            else:
                comment = "发明成本未知"
        elif category == CATEGORY_ORIGINAL:
            if bpo_price > 0:
                comment = ("约原图价 %.2f%%"
                           % (contract_price / bpo_price * 100.0))
            else:
                comment = "原图价未知"
        elif category == CATEGORY_MIXED:
            comment = "混合类别，见明细"
        else:
            comment = "类别未知"
        other_count = sum(1 for item in (items or [])
                          if not utils.as_int(item.get("is_blueprint_copy"))
                          and utils.as_int(item.get("quantity")) > 0)
        return {
            "contract_id": utils.as_int(contract.get("contract_id")),
            "title": contract.get("title") or "",
            "type": contract.get("type") or "",
            "contract_price": contract_price,
            "date_issued": contract.get("date_issued"),
            "date_expired": contract.get("date_expired"),
            "blueprint_names": name_summary,
            "blueprints": details,
            "category": category,
            "categories": category_set,
            "me_te": me_te,
            "bpc_count": sum(d["copies"] for d in details),
            "runs": sum(d["total_runs"] for d in details),
            "material_cost": material_cost,
            "job_cost": job_cost,
            "total_cost": total_cost,
            "revenue": revenue,
            "profit": profit,
            "profit_rate": (profit / total_cost) if total_cost else None,
            "time_seconds": time_seconds,
            "invention_cost": invention_cost or None,
            "bpo_price": bpo_price or None,
            "comment": comment,
            "other_item_count": other_count,
        }
