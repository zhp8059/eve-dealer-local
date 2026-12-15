"""矿石/物品精炼计算。

公式与设置参考原版 EVE_Dealer 及 EVE University 的精炼公式：

    Yield = 设施基础产率
          × (1 + Reprocessing × 0.03)
          × (1 + Reprocessing Efficiency × 0.02)
          × (1 + 对应处理技术 × 0.02)
          × (1 + 精炼植入体加成)

设施基础产率已经包含建筑类型、安等、改装件等（可以是 50% 的 NPC 站，
也可以是 55.12% / 60.48% 等建筑）。NPC 站声望修正只在设施基础产率=50% 时可选启用。

每份（portion_size）的产出按 floor(基础产出 × Yield) 向下取整，再乘以可精炼份数；
不足一份的矿石保留为未精炼余量。
"""

from __future__ import annotations

import math

from .. import utils


SKILL_REPROCESSING = 3385
SKILL_REPROCESSING_EFFICIENCY = 3389
SKILL_SCRAPMETAL = 12196
SKILL_ICE = 18025

IMPLANT_MULTIPLIERS = {
    "none": 1.0,
    "RX-801": 1.01,
    "RX-802": 1.02,
    "RX-804": 1.04,
}
IMPLANT_LABELS = [
    ("none", "无植入体"),
    ("RX-801", "RX-801 (+1%)"),
    ("RX-802", "RX-802 (+2%)"),
    ("RX-804", "RX-804 (+4%)"),
]

# 原版设置页中“精炼设施”的基础产率预设（已含建筑、安等和改装件）。
FACILITY_PRESETS = [
    ("50.00% - NPC站 / 无改装高安堡垒", 50.0),
    ("52.00% - AGC 1级 / M站0级 / T1改高安堡垒", 52.0),
    ("54.00% - AGC 2级 / M站1级 / T2改高安堡垒", 54.0),
    ("57.00% - AGC 3级 / M站2级", 57.0),
    ("60.00% - M站3级", 60.0),
    ("55.12% - T1改低安堡垒", 55.12),
    ("58.24% - T1改00堡垒", 58.24),
    ("57.24% - T2改低安堡垒", 57.24),
    ("60.48% - T2改00堡垒", 60.48),
]

# 小行星分组 -> 对应处理技术。分组 ID 来自官方 SDE。
ORE_GROUP_SKILLS = {
    450: 12180,  # Arkonor
    451: 12181,  # Bistot
    452: 12182,  # Crokite
    453: 12183,  # Dark Ochre
    454: 12185,  # Hedbergite
    455: 12186,  # Hemorphite
    456: 12187,  # Jaspet
    457: 12188,  # Kernite
    458: 12191,  # Plagioclase
    459: 12192,  # Pyroxeres
    460: 12193,  # Scordite
    461: 12194,  # Spodumain
    462: 12195,  # Veldspar
    465: SKILL_ICE,
    467: 12184,  # Gneiss
    468: 12189,  # Mercoxit
    469: 12190,  # Omber
    903: SKILL_ICE,
    4029: 56632,  # Talassonite
    4030: 56633,  # Rakovene
    4031: 56631,  # Bezdnacine
    1884: 46152,  # Ubiquitous Moon
    1920: 46153,  # Common Moon
    1921: 46154,  # Uncommon Moon
    1922: 46155,  # Rare Moon
    1923: 46156,  # Exceptional Moon
}
ICE_GROUPS = {465, 903}
MOON_GROUPS = {1884, 1920, 1921, 1922, 1923}

# 原版说明中“七大矿物”以及 Morphite；界面可扩展到其它精炼产物。
COMMON_MINERALS = [34, 35, 36, 37, 38, 39, 40, 11399]


def settings_from_config(config: dict) -> dict:
    cfg = config or {}
    return {
        "facility_percent": utils.num(cfg.get("refining_facility_percent"), 50.0),
        "reprocessing": utils.clamp(utils.num(cfg.get("refining_reprocessing_level"), 5), 0, 5),
        "efficiency": utils.clamp(utils.num(cfg.get("refining_efficiency_level"), 5), 0, 5),
        "ore_skill": utils.clamp(utils.num(cfg.get("refining_ore_level"), 5), 0, 5),
        "scrapmetal": utils.clamp(utils.num(cfg.get("refining_scrapmetal_level"), 5), 0, 5),
        "implant": str(cfg.get("refining_implant") or "none"),
        "use_npc_standing": bool(cfg.get("refining_use_npc_standing")),
        "npc_standing": utils.clamp(utils.num(cfg.get("refining_npc_standing"), 0.0), 0, 10),
    }


def settings_to_config(config: dict, settings: dict) -> dict:
    cfg = config or {}
    s = settings or {}
    cfg["refining_facility_percent"] = utils.clamp(
        utils.num(s.get("facility_percent"), 50.0), 0.0, 100.0)
    cfg["refining_reprocessing_level"] = utils.clamp(
        utils.num(s.get("reprocessing"), 5), 0, 5)
    cfg["refining_efficiency_level"] = utils.clamp(
        utils.num(s.get("efficiency"), 5), 0, 5)
    cfg["refining_ore_level"] = utils.clamp(
        utils.num(s.get("ore_skill"), 5), 0, 5)
    cfg["refining_scrapmetal_level"] = utils.clamp(
        utils.num(s.get("scrapmetal"), 5), 0, 5)
    implant = str(s.get("implant") or "none")
    cfg["refining_implant"] = implant if implant in IMPLANT_MULTIPLIERS else "none"
    cfg["refining_use_npc_standing"] = bool(s.get("use_npc_standing"))
    cfg["refining_npc_standing"] = utils.clamp(
        utils.num(s.get("npc_standing"), 0.0), 0, 10)
    return cfg


class RefiningCalculator:
    def __init__(self, store, config: dict):
        self.store = store
        self.config = config or {}
        self._type_cache = {}
        self._materials_cache = {}

    # ------------------------------------------------------------------
    # 类型/技能
    # ------------------------------------------------------------------
    def type_info(self, type_id) -> dict:
        type_id = int(type_id)
        if type_id not in self._type_cache:
            self._type_cache[type_id] = self.store.types_by_ids([type_id]).get(type_id) or {}
        return self._type_cache[type_id]

    def materials_of(self, type_id):
        type_id = int(type_id)
        if type_id not in self._materials_cache:
            rows = self.store.q(
                "SELECT material_type_id, quantity FROM type_materials"
                " WHERE type_id=? ORDER BY material_type_id", (type_id,))
            self._materials_cache[type_id] = [
                {"material_type_id": r["material_type_id"],
                 "quantity": utils.as_int(r["quantity"])} for r in rows]
        return self._materials_cache[type_id]

    def specific_skill_for(self, type_id):
        """返回该物品精炼时使用的专精技能 ID；未知小行星返回 None（用兜底等级）。"""
        info = self.type_info(type_id)
        skill = ORE_GROUP_SKILLS.get(utils.as_int(info.get("group_id")))
        if skill:
            return skill
        if utils.as_int(info.get("category_id")) == 25:
            return None
        return SKILL_SCRAPMETAL

    @staticmethod
    def _skill_level(skill_levels, skill_id, fallback):
        if not skill_levels or skill_id is None:
            return fallback
        for key in (skill_id, str(skill_id)):
            if key in skill_levels:
                try:
                    return utils.clamp(float(skill_levels[key]), 0.0, 5.0)
                except Exception:
                    break
        return fallback

    def _normalize_settings(self, settings):
        if settings is None:
            return settings_from_config(self.config)
        base = settings_from_config(self.config)
        out = dict(base)
        for key in base:
            if key in settings and settings[key] is not None:
                out[key] = settings[key]
        out["facility_percent"] = utils.clamp(utils.num(out.get("facility_percent"), 50.0),
                                             0.0, 100.0)
        for key in ("reprocessing", "efficiency", "ore_skill", "scrapmetal"):
            out[key] = utils.clamp(utils.num(out.get(key), 5), 0.0, 5.0)
        out["npc_standing"] = utils.clamp(utils.num(out.get("npc_standing"), 0.0), 0.0, 10.0)
        out["use_npc_standing"] = bool(out.get("use_npc_standing"))
        implant = str(out.get("implant") or "none")
        out["implant"] = implant if implant in IMPLANT_MULTIPLIERS else "none"
        return out

    # ------------------------------------------------------------------
    # 产率
    # ------------------------------------------------------------------
    def yield_details(self, type_id, settings=None, skill_levels=None) -> dict:
        s = self._normalize_settings(settings)
        base_percent = utils.num(s.get("facility_percent"), 50.0)
        standing_factor = 1.0
        if s.get("use_npc_standing") and abs(base_percent - 50.0) < 0.01:
            standing = utils.num(s.get("npc_standing"), 0.0)
            standing_factor = 1.0 - max(0.0, 5.0 - standing * 0.75) / 100.0
            standing_factor = utils.clamp(standing_factor, 0.95, 1.0)
        specific_skill = self.specific_skill_for(type_id)
        reprocessing = self._skill_level(skill_levels, SKILL_REPROCESSING,
                                         s.get("reprocessing"))
        efficiency = self._skill_level(skill_levels, SKILL_REPROCESSING_EFFICIENCY,
                                       s.get("efficiency"))
        if specific_skill is not None:
            fallback = s.get("scrapmetal") if specific_skill == SKILL_SCRAPMETAL else s.get("ore_skill")
            specific = self._skill_level(skill_levels, specific_skill, fallback)
        else:
            specific = utils.clamp(utils.num(s.get("ore_skill"), 5), 0.0, 5.0)
        implant = IMPLANT_MULTIPLIERS.get(str(s.get("implant") or "none"), 1.0)
        factor = ((base_percent / 100.0) * standing_factor
                  * (1.0 + reprocessing * 0.03)
                  * (1.0 + efficiency * 0.02)
                  * (1.0 + specific * 0.02)
                  * implant)
        factor = utils.clamp(factor, 0.0, 1.0)
        return {
            "fraction": factor,
            "percent": factor * 100.0,
            "facility_percent": base_percent,
            "standing_factor": standing_factor,
            "reprocessing": reprocessing,
            "efficiency": efficiency,
            "specific": specific,
            "specific_skill_id": specific_skill,
            "implant": str(s.get("implant") or "none"),
            "implant_multiplier": implant,
        }

    def yield_fraction(self, type_id, settings=None, skill_levels=None) -> float:
        return self.yield_details(type_id, settings, skill_levels)["fraction"]

    # ------------------------------------------------------------------
    # 单物品 / 配矿产出
    # ------------------------------------------------------------------
    def reprocess_outputs(self, type_id, quantity, settings=None,
                          skill_levels=None) -> dict:
        type_id = int(type_id)
        quantity = max(0, int(quantity or 0))
        info = self.type_info(type_id)
        portion = utils.as_int(info.get("portion_size")) or 1
        batches = quantity // portion
        leftover = quantity - batches * portion
        details = self.yield_details(type_id, settings, skill_levels)
        y = details["fraction"]
        mats = self.materials_of(type_id)
        out = {}
        for row in mats:
            base = utils.as_int(row.get("quantity"))
            per_batch = int(math.floor(base * y + 1e-9))
            out[row["material_type_id"]] = {
                "quantity": per_batch * batches,
                "per_batch": per_batch,
                "base_per_batch": base,
            }
        return {
            "type_id": type_id,
            "quantity": quantity,
            "portion_size": portion,
            "batches": batches,
            "leftover": leftover,
            "yield": y,
            "yield_details": details,
            "materials": out,
        }

    def mix_outputs(self, mix, settings=None, skill_levels=None) -> dict:
        """mix: {type_id: 数量}。返回每个矿的明细和聚合材料。"""
        s = self._normalize_settings(settings)
        ores = []
        totals = {}
        unrefined = {}
        for type_id, quantity in (mix or {}).items():
            qty = max(0, int(quantity or 0))
            if qty <= 0:
                continue
            detail = self.reprocess_outputs(type_id, qty, s, skill_levels)
            ores.append(detail)
            if detail["leftover"]:
                unrefined[int(type_id)] = detail["leftover"]
            for mat_id, mat in detail["materials"].items():
                totals[mat_id] = totals.get(mat_id, 0) + utils.as_int(mat.get("quantity"))
        return {"ores": ores, "materials": totals, "unrefined": unrefined,
                "settings": s}

    @staticmethod
    def coverage(materials, demand) -> list:
        """把产出与需求对齐，返回每种材料的 produced/required/balance。"""
        produced = {int(k): utils.as_int(v) for k, v in (materials or {}).items()}
        required = {int(k): utils.as_int(v) for k, v in (demand or {}).items()}
        keys = sorted(set(produced) | set(required))
        return [{
            "type_id": key,
            "produced": produced.get(key, 0),
            "required": required.get(key, 0),
            "balance": produced.get(key, 0) - required.get(key, 0),
        } for key in keys]

    # ------------------------------------------------------------------
    # 可选类型
    # ------------------------------------------------------------------
    def refinable_types(self, mode: str = "ore", query: str = "") -> list:
        """精炼配矿可选的矿种。

        mode: ore=普通矿、ice=冰矿、moon=卫星矿、asteroids=所有小行星、
              all=任意有精炼配方的物品。
        """
        where = ["t.published=1"]
        params = []
        if mode != "all":
            where.append("t.category_id=25")
        if query:
            where.append("(t.name LIKE ? OR t.name_en LIKE ?)")
            like = "%%%s%%" % query.replace("%", "")
            params.extend([like, like])
        sql = (
            "SELECT DISTINCT t.type_id, t.name, t.name_en, t.group_id, t.category_id,"
            " t.portion_size, g.name AS group_name, g.name_en AS group_name_en,"
            " c.name AS category_name, c.name_en AS category_name_en"
            " FROM type_materials tm"
            " JOIN types t ON t.type_id=tm.type_id"
            " LEFT JOIN groups g ON g.group_id=t.group_id"
            " LEFT JOIN categories c ON c.category_id=t.category_id"
            " WHERE " + " AND ".join(where) +
            " ORDER BY COALESCE(g.name,''), t.name"
        )
        rows = [dict(r) for r in self.store.q(sql, params)]
        if mode in ("ore", "ice", "moon"):
            out = []
            for row in rows:
                gid = utils.as_int(row.get("group_id"))
                if mode == "ice" and gid not in ICE_GROUPS:
                    continue
                if mode == "moon" and gid not in MOON_GROUPS:
                    continue
                if mode == "ore" and (gid in ICE_GROUPS or gid in MOON_GROUPS):
                    continue
                out.append(row)
            rows = out
        return rows
