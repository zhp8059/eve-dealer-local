"""人物档案：技能覆盖、商业植入体、站声望与中介费估算。

档案按角色保存在 character_profiles 表。计算行业/研究时间等接口时，
server.skill_levels() 会把 ESI 技能和这里的覆盖等级合并。
"""

from __future__ import annotations

from .. import utils
from .refining import ORE_GROUP_SKILLS

# 只展示与商业计算相关的技能组，避免界面塞入数百个战斗技能。
# 顺序就是界面中的分组顺序。
COMMERCIAL_SKILL_GROUPS = [274, 268, 270, 1218, 1241, 266, 278]

SKILL_INDUSTRY = 3380
SKILL_ADVANCED_INDUSTRY = 3388
SKILL_REACTIONS = 45746
SKILL_RESEARCH = 3403
SKILL_METALLURGY = 3409
SKILL_REPROCESSING = 3385
SKILL_REPROCESSING_EFFICIENCY = 3389
SKILL_SCRAPMETAL = 12196
SKILL_BROKER_RELATIONS = 3446
SKILL_ACCOUNTING = 16622
SKILL_COMMAND_CENTER = 2505

# 原版人物设置里的三个植入体槽位。
IMPLANT_OPTIONS = {
    "science": ("", "RR-601", "RR-603", "RR-605"),
    "manufacturing": ("", "MY-701", "MY-703", "MY-705"),
    # 槽位 8 在原版中可以是科学/工业/精炼植入体；当前计算只直接使用 RX 系列。
    "utility": ("", "SC-801", "SC-803", "SC-805",
                "BX-801", "BX-802", "BX-804",
                "RX-801", "RX-802", "RX-804"),
}
IMPLANT_LABELS = {
    "": "无植入体",
    "RR-601": "RR-601（研究时间 +1%）",
    "RR-603": "RR-603（研究时间 +3%）",
    "RR-605": "RR-605（研究时间 +5%）",
    "MY-701": "MY-701（材料研究 +1%）",
    "MY-703": "MY-703（材料研究 +3%）",
    "MY-705": "MY-705（材料研究 +5%）",
    "SC-801": "SC-801（科学 +1%）",
    "SC-803": "SC-803（科学 +3%）",
    "SC-805": "SC-805（科学 +5%）",
    "BX-801": "BX-801（工业 +1%）",
    "BX-802": "BX-802（工业 +2%）",
    "BX-804": "BX-804（工业 +4%）",
    "RX-801": "RX-801（精炼 +1%）",
    "RX-802": "RX-802（精炼 +2%）",
    "RX-804": "RX-804（精炼 +4%）",
}

_IMPLANT_SLOT_KEYS = ("science", "manufacturing", "utility")
_STANDING_KEYS = ("caldari_state", "caldari_navy")
_ORE_SKILL_IDS = set(ORE_GROUP_SKILLS.values())


def default_profile(character_id=None):
    return {
        "character_id": int(character_id) if character_id else None,
        "auto_skills": True, "skills": {}, "standings": {}, "implants": {},
        "updated_at": 0,
    }


def normalize_profile(profile) -> dict:
    profile = profile or {}
    skills = {}
    for key, value in (profile.get("skills") or {}).items():
        try:
            skill_id = int(key)
        except (TypeError, ValueError):
            continue
        skills[skill_id] = utils.clamp(utils.num(value), 0.0, 5.0)
    standings = {}
    for key in _STANDING_KEYS:
        standings[key] = utils.clamp(utils.num((profile.get("standings") or {}).get(key)),
                                     -10.0, 10.0)
    implants = {}
    for key in _IMPLANT_SLOT_KEYS:
        value = str((profile.get("implants") or {}).get(key) or "")
        implants[key] = value if value in IMPLANT_OPTIONS[key] else ""
    return {
        "character_id": profile.get("character_id"),
        "auto_skills": bool(profile.get("auto_skills", True)),
        "skills": skills, "standings": standings, "implants": implants,
        "updated_at": utils.as_int(profile.get("updated_at")),
    }


def effective_skills(profile, esi_levels=None) -> dict:
    """返回 {skill_id: level}；手动覆盖优先于 ESI，关闭自动时只用覆盖。"""
    p = normalize_profile(profile)
    out = {}
    if p["auto_skills"]:
        for key, value in (esi_levels or {}).items():
            try:
                out[int(key)] = utils.clamp(utils.num(value), 0.0, 5.0)
            except (TypeError, ValueError):
                continue
    out.update(p["skills"])
    return out


def merge_profile_skills(profile, base_levels=None) -> dict:
    """给 server.skill_levels() 用：在 ESI 结果上覆盖人物档案等级。"""
    return effective_skills(profile, base_levels)


def broker_fee_percent(skills, standings) -> float:
    """按原版公式估算 Jita NPC 空间站挂单中介费（百分比）。

    基础 3%，经纪人关系学每级 -0.3 个百分点；加达里合众国声望每点 -0.03，
    加达里海军声望每点 -0.02。声望按游戏内“关系学加成之前”的值填写。
    """
    skills = skills or {}
    standings = standings or {}
    try:
        level = utils.clamp(utils.num(skills.get(SKILL_BROKER_RELATIONS)
                                      if SKILL_BROKER_RELATIONS in skills
                                      else skills.get(str(SKILL_BROKER_RELATIONS))),
                            0.0, 5.0)
    except Exception:
        level = 0.0
    state = utils.num(standings.get("caldari_state"))
    navy = utils.num(standings.get("caldari_navy"))
    fee = 3.0 - level * 0.3 - state * 0.03 - navy * 0.02
    return utils.clamp(fee, 0.0, 3.0)


def skill_rows(store, group_ids=None, query: str = ""):
    """读取商业相关技能（含技能组名）。"""
    groups = list(group_ids or COMMERCIAL_SKILL_GROUPS)
    if not groups:
        return []
    marks = ",".join("?" for _ in groups)
    where = ["t.category_id=16", "t.published=1", "t.group_id IN (%s)" % marks]
    params = list(groups)
    query = (query or "").strip()
    if query:
        where.append("(t.name LIKE ? OR t.name_en LIKE ?)")
        like = "%%%s%%" % query.replace("%", "")
        params.extend([like, like])
    sql = ("SELECT t.type_id, t.name, t.name_en, t.group_id, g.name AS group_name,"
           " g.name_en AS group_name_en FROM types t"
           " LEFT JOIN groups g ON g.group_id=t.group_id"
           " WHERE " + " AND ".join(where) +
           " ORDER BY t.name")
    rows = [dict(r) for r in store.q(sql, params)]
    order = {gid: i for i, gid in enumerate(groups)}
    rows.sort(key=lambda r: (order.get(utils.as_int(r.get("group_id")), 99),
                             str(r.get("group_name") or ""),
                             str(r.get("name") or "")))
    return rows


def skill_table(store, profile, esi_levels=None, query="", only_trained=False):
    """带 ESI/手动/生效三列的技能表行。"""
    p = normalize_profile(profile)
    esi = {}
    for key, value in (esi_levels or {}).items():
        try:
            esi[int(key)] = utils.clamp(utils.num(value), 0.0, 5.0)
        except (TypeError, ValueError):
            continue
    effective = effective_skills(p, esi)
    manual = p["skills"]
    rows = []
    for row in skill_rows(store, query=query):
        tid = int(row["type_id"])
        esi_level = esi.get(tid)
        manual_level = manual.get(tid)
        eff = effective.get(tid, 0.0)
        if only_trained and not (esi_level or manual_level is not None or eff > 0):
            continue
        row = dict(row)
        row.update({
            "esi": esi_level, "manual": manual_level, "effective": eff,
            "has_esi": esi_level is not None,
        })
        rows.append(row)
    return rows


def group_progress(store, profile, esi_levels=None):
    """每个商业技能组的平均等级（0-5）和百分比，用于成长进度提示。"""
    p = normalize_profile(profile)
    effective = effective_skills(p, esi_levels)
    groups = {}
    for row in skill_rows(store):
        gid = utils.as_int(row.get("group_id"))
        entry = groups.setdefault(gid, {
            "group_id": gid, "name": row.get("group_name") or str(gid),
            "count": 0, "total": 0.0,
        })
        entry["count"] += 1
        entry["total"] += utils.num(effective.get(int(row["type_id"])))
    out = []
    for entry in groups.values():
        avg = (entry["total"] / entry["count"]) if entry["count"] else 0.0
        out.append({
            "group_id": entry["group_id"], "name": entry["name"],
            "count": entry["count"], "avg_level": avg,
            "percent": avg / 5.0 * 100.0,
        })
    return out


def _skill_level(skills, skill_id):
    if skill_id in skills:
        return utils.clamp(utils.num(skills.get(skill_id)), 0.0, 5.0)
    return utils.clamp(utils.num(skills.get(str(skill_id))), 0.0, 5.0)


def apply_to_config(profile, esi_levels=None) -> dict:
    """返回应写入 config 的更新项（由界面负责保存）。"""
    p = normalize_profile(profile)
    skills = effective_skills(p, esi_levels)
    updates = {
        "industry_skill_level": _skill_level(skills, SKILL_INDUSTRY),
        "advanced_industry_level": _skill_level(skills, SKILL_ADVANCED_INDUSTRY),
        "reaction_skill_level": _skill_level(skills, SKILL_REACTIONS),
        "refining_reprocessing_level": _skill_level(skills, SKILL_REPROCESSING),
        "refining_efficiency_level": _skill_level(skills, SKILL_REPROCESSING_EFFICIENCY),
        "refining_scrapmetal_level": _skill_level(skills, SKILL_SCRAPMETAL),
        "planet_cc_skill": int(round(_skill_level(skills, SKILL_COMMAND_CENTER))),
        "refining_npc_standing": utils.clamp(
            utils.num(p["standings"].get("caldari_navy")), 0.0, 10.0),
    }
    # 原版只用一个“矿石专精”等级；这里取已训练处理技术中的最高等级。
    ore_levels = [utils.num(skills.get(sid)) for sid in _ORE_SKILL_IDS]
    updates["refining_ore_level"] = max(ore_levels) if ore_levels else 0.0
    utility = p["implants"].get("utility") or ""
    updates["refining_implant"] = utility if utility in ("RX-801", "RX-802", "RX-804") else "none"
    fee = broker_fee_percent(skills, p["standings"]) / 100.0
    updates["market_broker_fee"] = fee
    updates["lp_broker_fee"] = fee
    updates["planet_broker_fee"] = fee
    return updates


def implant_type_id(code: str):
    """把研究植入体简称映射到 SDE typeID（供研究模拟使用）。"""
    mapping = {
        "RR-601": 27180, "RR-603": 27177, "RR-605": 27179,
        "MY-701": 27182, "MY-703": 27176, "MY-705": 27181,
    }
    return mapping.get(str(code or ""))
