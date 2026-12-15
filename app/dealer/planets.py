"""行星开发：SDE 行星配方、加工链与加工方案估值。

数据来源：官方 SDE `planetSchematics.jsonl`。
本模块是一个本地计算器：不读取/修改角色行星殖民地，也不依赖额外 ESI scope。

口径（尽量贴近原版 EVE Dealer）：
- 每张加工方案以 1 座目标工厂为基准，按每小时物料流量计算；
- P1 使用基础工业设施，P2/P3 使用高级工业设施，P4 使用高科技工厂；
- 固定预置 1 座发射台用于进出口；
- 默认 `min_tier=2`：P1 作为来料采购，自己生产 P2-P4；
- "优化"会在某个中间环节的直接投入市值高于该产物市值时改为采购中间产物；
- 进口材料按输入价格口径计算，出口成品按输出价格口径计算；
- 销售税/中介费适用于市场买卖；进口关税/出口关税是行星海关税；
- 每种行星矿物的 P0 原始资源视为本星采集，不计采购价格。
"""

from __future__ import annotations

import glob
import json
import math
import os
import zipfile

from .. import config as cfgmod
from .. import utils
from .pricing import PRICE_MODES, unit_prices


# 设施规格：PG（能量栅格）、CPU
FACILITY_SPECS = {
    "basic": {"name": "基础工业设施", "pg": 800, "cpu": 200},
    "advanced": {"name": "高级工业设施", "pg": 700, "cpu": 500},
    "high_tech": {"name": "高科技工厂", "pg": 400, "cpu": 1100},
    "launchpad": {"name": "发射台", "pg": 700, "cpu": 3600},
}

# 指挥中心升级理论等级 -> (CPU, PG)。值与原版 EVE Dealer 一致。
CC_CAPACITY = {
    0: (1675, 6000),
    1: (7057, 9000),
    2: (12136, 12000),
    3: (17215, 15000),
    4: (21315, 17000),
    5: (25415, 19000),
}

TIER_FACILITY = {1: "basic", 2: "advanced", 3: "advanced", 4: "high_tech"}


def _find_sde_zip(zip_path=None):
    if zip_path:
        return zip_path
    preferred = os.path.join(cfgmod.SDE_DIR, "sde-latest-jsonl.zip")
    if os.path.isfile(preferred):
        return preferred
    candidates = glob.glob(os.path.join(cfgmod.SDE_DIR, "*.zip"))
    return candidates[0] if candidates else None


def _loc(value, langs=("zh", "en")):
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


def ensure_planet_data(store, zip_path=None, langs=("zh", "en")) -> dict:
    """如果本地还没有行星配方，则从本地 SDE zip 懒加载。"""
    row = store.q1("SELECT COUNT(*) AS n FROM planet_schematics")
    if row and utils.as_int(row["n"]) > 0:
        return {"cached": True, "planet_schematics": utils.as_int(row["n"])}
    path = _find_sde_zip(zip_path)
    if not path or not os.path.isfile(path):
        raise FileNotFoundError("找不到本地 SDE 压缩包；请先在设置中更新 SDE。")
    rows = []
    with zipfile.ZipFile(path) as zf:
        if "planetSchematics.jsonl" not in zf.namelist():
            raise RuntimeError("SDE 中没有 planetSchematics.jsonl。")
        with zf.open("planetSchematics.jsonl") as fh:
            for raw in fh:
                record = json.loads(raw.decode("utf-8"))
                item_types = record.get("types") or []
                outputs = [item for item in item_types if not item.get("isInput")]
                inputs = [
                    {"type_id": item.get("_key"),
                     "quantity": utils.as_int(item.get("quantity"))}
                    for item in item_types if item.get("isInput")
                ]
                if not outputs:
                    continue
                output = outputs[0]
                rows.append((
                    utils.as_int(record.get("_key")),
                    _loc(record.get("name"), langs),
                    _loc(record.get("name"), ("en",)),
                    utils.as_int(record.get("cycleTime")),
                    utils.as_int(output.get("_key")),
                    utils.as_int(output.get("quantity")),
                    utils.jdumps(inputs),
                    utils.jdumps(record.get("pins") or []),
                ))
    if not rows:
        raise RuntimeError("SDE 中没有可用的行星配方。")
    with store.conn() as c:
        c.execute("DELETE FROM planet_schematics")
        c.executemany(
            "INSERT INTO planet_schematics(schematic_id,name,name_en,cycle_time,"
            "output_type_id,output_quantity,inputs,pins) VALUES(?,?,?,?,?,?,?,?)",
            rows)
        c.commit()
    return {"cached": False, "planet_schematics": len(rows)}


class PlanetPlanner:
    def __init__(self, store, market, config: dict):
        self.store = store
        self.market = market
        self.config = config or {}
        self.by_output = {}
        self.recipes = []
        self.used_by = {}
        self.names = {}
        self._price_cache = {}
        self._load()

    # ------------------------------------------------------------------
    # 数据
    # ------------------------------------------------------------------
    def _load(self):
        rows = list(self.store.q(
            "SELECT * FROM planet_schematics ORDER BY schematic_id"))
        if not rows:
            raise RuntimeError("行星配方尚未加载。")
        all_ids = set()
        recipes = []
        for row in rows:
            inputs = utils.jloads(row["inputs"] or "[]", []) or []
            rec = {
                "schematic_id": utils.as_int(row["schematic_id"]),
                "name": row["name"] or ("配方 %s" % row["schematic_id"]),
                "name_en": row["name_en"],
                "cycle_time": max(1, utils.as_int(row["cycle_time"])),
                "output_type_id": utils.as_int(row["output_type_id"]),
                "output_quantity": max(1, utils.as_int(row["output_quantity"])),
                "inputs": [
                    {"type_id": utils.as_int(item.get("type_id")),
                     "quantity": utils.as_int(item.get("quantity"))}
                    for item in inputs
                    if utils.as_int(item.get("type_id"))
                ],
                "pins": utils.jloads(row["pins"] or "[]", []) or [],
            }
            recipes.append(rec)
            all_ids.add(rec["output_type_id"])
            for item in rec["inputs"]:
                all_ids.add(item["type_id"])
        # 以输出物品为键；正常情况下一个产物只有一个配方
        self.by_output = {}
        for rec in recipes:
            self.by_output.setdefault(rec["output_type_id"], rec)
        self.recipes = [self.by_output[key] for key in self.by_output]
        used_by = {}
        for rec in self.recipes:
            for item in rec["inputs"]:
                used_by.setdefault(item["type_id"], set()).add(rec["output_type_id"])
        self.used_by = used_by
        self.names = self.store.type_names(sorted(all_ids)) if all_ids else {}
        self._compute_tiers()

    def _compute_tiers(self):
        for rec in self.recipes:
            rec["tier"] = 0
        tier_cache = {}

        def tier_of(type_id, stack=()):
            if type_id in tier_cache:
                return tier_cache[type_id]
            if type_id not in self.by_output or type_id in stack:
                return 0
            rec = self.by_output[type_id]
            vals = [tier_of(item["type_id"], stack + (type_id,))
                    for item in rec["inputs"]]
            max_in = max(vals) if vals else 0
            tier_cache[type_id] = 1 + max_in
            return tier_cache[type_id]

        for rec in self.recipes:
            rec["tier"] = tier_of(rec["output_type_id"])

    def schematics(self, query: str = "", tier_from=None, tier_to=None) -> list:
        query = (query or "").strip().casefold()
        out = []
        for rec in self.recipes:
            if tier_from is not None and rec["tier"] < int(tier_from):
                continue
            if tier_to is not None and rec["tier"] > int(tier_to):
                continue
            if query:
                haystack = " ".join([
                    str(self.names.get(rec["output_type_id"]) or ""),
                    str(rec["name"]), str(rec["name_en"] or ""),
                ]).casefold()
                if query not in haystack:
                    continue
            out.append(rec)
        out.sort(key=lambda r: (r["tier"], str(self.names.get(r["output_type_id"]) or r["name"])))
        return out

    def recipe_for(self, type_id):
        return self.by_output.get(int(type_id))

    def used_by_products(self, type_id) -> list:
        tids = self.used_by.get(int(type_id), set())
        return sorted(
            (self.by_output[tid] for tid in tids if tid in self.by_output),
            key=lambda r: (r["tier"], str(self.names.get(r["output_type_id"]) or r["name"])))

    def recipe_tree(self, type_id, max_depth=4) -> dict:
        """递归返回一个产物的配方树，用于「加工链」界面。"""

        def build(tid, depth, seen):
            tid = int(tid)
            rec = self.by_output.get(tid)
            name = self.names.get(tid) or (rec["name"] if rec else ("物品 %s" % tid))
            node = {
                "type_id": tid, "name": name, "tier": rec["tier"] if rec else 0,
                "is_recipe": bool(rec), "cycle_time": rec["cycle_time"] if rec else 0,
                "output_quantity": rec["output_quantity"] if rec else 0,
                "inputs": [],
            }
            if rec and depth < max_depth and tid not in seen:
                for item in rec["inputs"]:
                    child = build(item["type_id"], depth + 1, seen | {tid})
                    child["quantity"] = item["quantity"]
                    node["inputs"].append(child)
            elif rec and tid in seen:
                node["cycle"] = True
            return node

        return build(type_id, 0, frozenset())

    # ------------------------------------------------------------------
    # 价格
    # ------------------------------------------------------------------
    def prices(self, mode="sell") -> dict:
        mode = str(mode or "sell")
        if mode not in PRICE_MODES:
            mode = "sell"
        if mode not in self._price_cache:
            ids = sorted({rec["output_type_id"] for rec in self.recipes})
            self._price_cache[mode] = unit_prices(
                self.store, self.market, self.config, ids, mode)
        return self._price_cache[mode]

    def clear_price_cache(self):
        self._price_cache.clear()

    @staticmethod
    def _input_price(raw_price, mode, broker_fee):
        price = utils.num(raw_price)
        if mode == "buy":
            price *= 1.0 + utils.clamp(utils.num(broker_fee), 0.0, 1.0)
        return price

    @staticmethod
    def _output_price(raw_price, mode, sales_tax, broker_fee):
        price = utils.num(raw_price)
        if mode == "sell":
            price *= max(0.0, 1.0 - utils.clamp(utils.num(sales_tax), 0.0, 1.0)
                         - utils.clamp(utils.num(broker_fee), 0.0, 1.0))
        return price

    # ------------------------------------------------------------------
    # 加工方案
    # ------------------------------------------------------------------
    def build_plan(self, target_type_id, input_mode=None, output_mode=None,
                   sales_tax=None, broker_fee=None, import_tax=None,
                   export_tax=None, cc_skill=None, min_tier=None,
                   optimize=None, hours=None) -> dict:
        target_type_id = int(target_type_id)
        rec = self.by_output.get(target_type_id)
        if not rec:
            return None
        input_mode = input_mode or self.config.get("planet_input_price_mode") or "buy"
        output_mode = output_mode or self.config.get("planet_output_price_mode") or "sell"
        if input_mode not in PRICE_MODES:
            input_mode = "buy"
        if output_mode not in PRICE_MODES:
            output_mode = "sell"
        sales_tax = utils.clamp(utils.num(
            self.config.get("planet_sales_tax") if sales_tax is None else sales_tax), 0.0, 1.0)
        broker_fee = utils.clamp(utils.num(
            self.config.get("planet_broker_fee") if broker_fee is None else broker_fee), 0.0, 1.0)
        import_tax = utils.clamp(utils.num(
            self.config.get("planet_import_tax") if import_tax is None else import_tax), 0.0, 1.0)
        export_tax = utils.clamp(utils.num(
            self.config.get("planet_export_tax") if export_tax is None else export_tax), 0.0, 1.0)
        cc_skill = utils.clamp(utils.as_int(
            self.config.get("planet_cc_skill") if cc_skill is None else cc_skill), 0, 5)
        min_tier = utils.clamp(utils.as_int(
            self.config.get("planet_min_tier") if min_tier is None else min_tier), 1, 4)
        if optimize is None:
            optimize = bool(self.config.get("planet_optimize"))
        optimize = bool(optimize)
        hours = utils.clamp(utils.as_int(
            self.config.get("planet_hours") if hours is None else hours), 1, 720)

        input_prices = self.prices(input_mode)
        output_prices = self.prices(output_mode)

        def in_price(type_id):
            if int(type_id) not in self.by_output:
                return 0.0  # P0 原始资源按本星采集
            return self._input_price(input_prices.get(int(type_id)), input_mode, broker_fee)

        def out_price(type_id):
            return self._output_price(output_prices.get(int(type_id)), output_mode,
                                      sales_tax, broker_fee)

        # 每个配方的环节利润率（原版 Rate / baseinterest 的作用）
        step_info = {}
        for item in self.recipes:
            income = out_price(item["output_type_id"]) * item["output_quantity"]
            cost = sum(in_price(inp["type_id"]) * inp["quantity"]
                       for inp in item["inputs"])
            rate = ((income - cost) / cost) if cost > 0 else None
            step_info[item["output_type_id"]] = {
                "income": income, "cost": cost, "rate": rate
            }

        # 哪些产物自己生产，哪些直接采购
        choices = {}
        for item in self.recipes:
            tid = item["output_type_id"]
            if tid == target_type_id:
                choices[tid] = "produce"
            elif item["tier"] < min_tier:
                choices[tid] = "import"
            elif optimize and step_info.get(tid, {}).get("cost", 0) > 0 and \
                    step_info[tid]["income"] < step_info[tid]["cost"]:
                choices[tid] = "import"
            else:
                choices[tid] = "produce"

        # 从目标工厂开始向下展开物料流。每个输入配方的产出层级都严格更低。
        demand = {target_type_id: rec["output_quantity"] * 3600.0 / rec["cycle_time"]}
        factories = {}
        imports = {}
        raw_rates = {}
        produced = []
        for tier in range(5, 0, -1):
            for item in self.recipes:
                if item["tier"] != tier:
                    continue
                tid = item["output_type_id"]
                rate = demand.get(tid, 0.0)
                if rate <= 0 or choices.get(tid) != "produce":
                    continue
                production_rate = item["output_quantity"] * 3600.0 / item["cycle_time"]
                count = rate / production_rate
                factories[tid] = count
                produced.append({
                    "type_id": tid, "name": self.names.get(tid) or item["name"],
                    "tier": item["tier"], "factories": count,
                    "facility": TIER_FACILITY.get(item["tier"], "advanced"),
                    "profit_rate": step_info.get(tid, {}).get("rate"),
                })
                for inp in item["inputs"]:
                    iid = inp["type_id"]
                    qty_rate = count * inp["quantity"] * 3600.0 / item["cycle_time"]
                    if iid in self.by_output:
                        if choices.get(iid) == "produce":
                            demand[iid] = demand.get(iid, 0.0) + qty_rate
                        else:
                            imports[iid] = imports.get(iid, 0.0) + qty_rate
                    else:
                        raw_rates[iid] = raw_rates.get(iid, 0.0) + qty_rate

        output_rate = rec["output_quantity"] * 3600.0 / rec["cycle_time"]

        # 设施统计
        facility_counts = {}
        for data in produced:
            kind = data["facility"]
            facility_counts[kind] = facility_counts.get(kind, 0.0) + data["factories"]
        # 固定预留 1 座发射台（原版也预留 3600 CPU / 700 PG）
        facility_counts["launchpad"] = 1.0

        # 进口、出口估值与税费明细
        import_rows = []
        import_cost = 0.0
        import_tax_cost = 0.0
        for tid, qty in imports.items():
            raw_price = utils.num(input_prices.get(tid))
            unit_price = self._input_price(raw_price, input_mode, broker_fee)
            cost_before_tax = qty * unit_price
            tax_cost = cost_before_tax * import_tax
            total_cost = cost_before_tax + tax_cost
            import_cost += total_cost
            import_tax_cost += tax_cost
            import_rows.append({
                "type_id": tid, "name": self.names.get(tid) or ("物品 %s" % tid),
                "tier": self._tier_of(tid), "quantity": qty,
                "quantity_period": qty * hours,
                "base_price": raw_price, "unit_price": unit_price,
                "cost_before_tax": cost_before_tax, "import_tax": tax_cost,
                "total_cost": total_cost,
                "cost_before_tax_period": cost_before_tax * hours,
                "import_tax_period": tax_cost * hours,
                "total_cost_period": total_cost * hours,
            })
        import_rows.sort(key=lambda r: (-r["total_cost"], r["name"]))

        raw_rows = []
        for tid, qty in raw_rates.items():
            raw_rows.append({
                "type_id": tid, "name": self.names.get(tid) or ("物品 %s" % tid),
                "quantity": qty, "quantity_period": qty * hours, "tier": 0,
            })
        raw_rows.sort(key=lambda r: r["name"])

        output_raw_price = utils.num(output_prices.get(target_type_id))
        output_unit_price = self._output_price(
            output_raw_price, output_mode, sales_tax, broker_fee)
        output_before_tax = output_rate * output_unit_price
        export_tax_cost = output_before_tax * export_tax
        revenue = output_before_tax - export_tax_cost
        profit_hour = revenue - import_cost
        profit_day = profit_hour * 24.0
        margin = (profit_hour / revenue) if revenue > 0 else None

        pg_need = 0.0
        cpu_need = 0.0
        facility_rows = []
        for kind, count in facility_counts.items():
            if count <= 0:
                continue
            spec = FACILITY_SPECS[kind]
            pg = count * spec["pg"]
            cpu = count * spec["cpu"]
            pg_need += pg
            cpu_need += cpu
            facility_rows.append({
                "kind": kind, "name": spec["name"],
                "count": count if abs(count - round(count)) > 1e-6 else int(round(count)),
                "pg": spec["pg"], "cpu": spec["cpu"],
                "pg_total": pg, "cpu_total": cpu,
            })
        facility_rows.sort(key=lambda r: r["name"])
        cpu_cap, pg_cap = CC_CAPACITY.get(cc_skill, CC_CAPACITY[0])
        fits = pg_need <= pg_cap + 1e-6 and cpu_need <= cpu_cap + 1e-6
        min_cc = None
        for level in range(6):
            lcpu, lpg = CC_CAPACITY[level]
            if pg_need <= lpg + 1e-6 and cpu_need <= lcpu + 1e-6:
                min_cc = level
                break
        notes = []
        if min_cc is None:
            notes.append("单座指挥中心无法容纳该方案，需要拆分到多个行星或提高相关技能/设施。")
        elif not fits:
            notes.append("当前指挥中心技能 %d 放不下；至少需要技能 %d。" % (cc_skill, min_cc))
        if any(d["tier"] >= 4 for d in produced):
            notes.append("P4 需要高科技工厂（通常在贫瘠/温和行星上）。")
        if import_tax == 0 or export_tax == 0:
            notes.append("当前有海关税率为 0，请按游戏内海关实际情况设置。")

        # 将设施/产物按名称排一下，便于显示
        produced.sort(key=lambda r: (-r["tier"], r["name"]))
        return {
            "target_type_id": target_type_id,
            "target_name": self.names.get(target_type_id) or rec["name"],
            "target_tier": rec["tier"],
            "target_facility": TIER_FACILITY.get(rec["tier"], "advanced"),
            "target_schematic_id": rec["schematic_id"],
            "cycle_time": rec["cycle_time"],
            "output_per_cycle": rec["output_quantity"],
            "output_per_hour": output_rate,
            "target_factories": 1,
            "step_rate": step_info.get(target_type_id, {}).get("rate"),
            "input_mode": input_mode,
            "output_mode": output_mode,
            "sales_tax": sales_tax, "broker_fee": broker_fee,
            "import_tax": import_tax, "export_tax": export_tax,
            "cc_skill": cc_skill, "min_tier": min_tier, "optimize": optimize,
            "hours": hours,
            "choices": choices,
            "produced": produced,
            "facilities": facility_rows,
            "imports": import_rows,
            "raw_materials": raw_rows,
            "import_cost": import_cost,
            "import_cost_period": import_cost * hours,
            "import_tax_cost": import_tax_cost,
            "import_tax_period": import_tax_cost * hours,
            "import_market_cost": sum(r["cost_before_tax"] for r in import_rows),
            "output": {
                "type_id": target_type_id, "name": self.names.get(target_type_id) or rec["name"],
                "quantity_per_hour": output_rate, "base_price": output_raw_price,
                "unit_price": output_unit_price, "value_before_tax": output_before_tax,
                "export_tax": export_tax_cost, "revenue": revenue,
                "quantity_period": output_rate * hours,
                "export_tax_period": export_tax_cost * hours,
                "revenue_period": revenue * hours,
            },
            "revenue": revenue,
            "revenue_period": revenue * hours,
            "profit_hour": profit_hour,
            "profit_day": profit_day,
            "profit_period": profit_hour * hours,
            "margin": margin,
            "pg_need": pg_need, "cpu_need": cpu_need,
            "pg_cap": pg_cap, "cpu_cap": cpu_cap,
            "fits": fits, "min_cc_skill": min_cc,
            "notes": notes,
        }

    def _tier_of(self, type_id):
        rec = self.by_output.get(int(type_id))
        return rec["tier"] if rec else 0
