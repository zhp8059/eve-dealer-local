"""军团总监：军团工业项目、建筑燃料与基础缓存概览。"""

from __future__ import annotations

from collections import Counter

from .. import config as cfgmod
from .. import industry, utils


def corporation_options(store) -> list:
    """从本地角色列表整理出有军团的角色与军团列表。"""
    by_corp = {}
    try:
        rows = store.public_characters()
    except Exception:
        rows = []
    for row in rows:
        cid = utils.as_int(row.get("corporation_id"))
        if not cid:
            continue
        entry = by_corp.setdefault(cid, {
            "corporation_id": cid,
            "name": row.get("corporation_name") or ("军团 %s" % cid),
            "characters": [],
        })
        entry["characters"].append({
            "character_id": int(row["character_id"]),
            "name": row.get("name") or str(row["character_id"]),
            "is_active": bool(row.get("is_active")),
            "scopes": list(row.get("scopes") or []),
        })
    out = []
    for entry in by_corp.values():
        entry["characters"].sort(key=lambda x: (not x["is_active"], x["name"]))
        out.append(entry)
    out.sort(key=lambda x: str(x["name"]))
    return out


def corp_overview(store, corporation_id: int) -> dict:
    corporation_id = int(corporation_id)
    scope = "corp:%d" % corporation_id
    structures = []
    try:
        structures = store.corp_structures(corporation_id) or []
    except Exception:
        pass
    return {
        "corporation_id": corporation_id,
        "scope": scope,
        "jobs": store.jobs_meta(scope),
        "blueprints": store.blueprints_meta(scope),
        "assets": store.assets_meta(scope),
        "structures": len(structures),
        "structures_fetched_at": max(
            (utils.as_int(s.get("fetched_at")) for s in structures), default=0),
    }


def facility_summary(jobs) -> list:
    """按设施聚合军团工业项目；jobs 通常是 IndustryData.jobs_view() 的输出。"""
    groups = {}
    for job in jobs or []:
        key = job.get("facility_id") or job.get("facility_name") or "unknown"
        entry = groups.setdefault(key, {
            "facility_id": job.get("facility_id"),
            "facility_name": job.get("facility_name") or "未知设施",
            "jobs": 0, "runs": 0,
            "activities": Counter(),
            "statuses": Counter(),
        })
        entry["jobs"] += 1
        entry["runs"] += utils.as_int(job.get("runs"))
        entry["activities"][job.get("activity_name") or "未知"] += 1
        entry["statuses"][job.get("status_label") or job.get("status") or "未知"] += 1
    out = []
    for entry in groups.values():
        out.append({
            "facility_id": entry["facility_id"],
            "facility_name": entry["facility_name"],
            "jobs": entry["jobs"],
            "runs": entry["runs"],
            "activities": "、".join(
                "%s×%s" % (name, count) for name, count in entry["activities"].most_common()),
            "statuses": "、".join(
                "%s×%s" % (name, count) for name, count in entry["statuses"].most_common()),
        })
    out.sort(key=lambda r: (-r["jobs"], -r["runs"], str(r["facility_name"])))
    return out


def structure_view(store, corporation_id: int, fuel_type_id=None,
                   price=None) -> dict:
    """读取军团建筑并计算每个建筑的在线服务与每日燃料。"""
    corporation_id = int(corporation_id)
    fuel_type_id = int(fuel_type_id or cfgmod.DEFAULT_FUEL_BLOCK_TYPE_ID)
    rows = store.corp_structures(corporation_id) or []
    out = []
    for item in rows:
        services = list(item.get("services") or [])
        online = []
        for service in services:
            state = str(service.get("state") or "").lower()
            if state == "online" and utils.as_int(service.get("module_type_id")):
                online.append(int(service["module_type_id"]))
        plan = {}
        error = None
        try:
            plan = industry.fuel_plan(
                store, structure_type_id=item.get("type_id"),
                service_type_ids=online, hours=24, price=price,
                fuel_type_id=fuel_type_id)
        except Exception as exc:
            error = str(exc)
        type_row = store.type_by_id(item.get("type_id")) or {}
        system = store.system_name(item.get("solar_system_id")) if item.get("solar_system_id") else None
        expires = utils.parse_esi_time(item.get("fuel_expires"))
        remaining = (expires - utils.now()) if expires else None
        service_names = store.type_names(
            [s.get("module_type_id") for s in services if s.get("module_type_id")])
        out.append({
            "structure_id": utils.as_int(item.get("structure_id")),
            "name": item.get("name") or ("建筑 %s" % item.get("structure_id")),
            "type_id": utils.as_int(item.get("type_id")),
            "type_name": type_row.get("name") or "",
            "system_name": (system or {}).get("name") or "",
            "state": item.get("state") or "",
            "fuel_expires": item.get("fuel_expires"),
            "remaining_seconds": remaining,
            "remaining_text": (utils.fmt_duration(remaining)
                               if remaining is not None and remaining > 0 else
                               ("已到期" if expires is not None else "-")),
            "services": [
                {"name": service.get("name") or service_names.get(utils.as_int(
                    service.get("module_type_id"))) or "",
                 "state": service.get("state") or "",
                 "module_type_id": service.get("module_type_id") or 0}
                for service in services
            ],
            "online_service_count": len(online),
            "service_count": len(services),
            "fuel_per_day": utils.num((plan or {}).get("fuel_per_day")),
            "cost_per_day": utils.num((plan or {}).get("cost_total"))
            if (plan or {}).get("cost_total") is not None
            else (utils.num((plan or {}).get("fuel_per_hour")) * 24.0
                  * utils.num((plan or {}).get("unit_price"))),
            "fuel_type_name": (plan or {}).get("fuel_type_name")
            or ("燃料块 %s" % fuel_type_id),
            "fuel_error": error,
        })
    out.sort(key=lambda r: (r["remaining_seconds"] is None,
                            r["remaining_seconds"] if r["remaining_seconds"] is not None else 0,
                            str(r["name"])))
    totals = {
        "structures": len(out),
        "fuel_per_day": sum(utils.num(r.get("fuel_per_day")) for r in out),
        "cost_per_day": sum(utils.num(r.get("cost_per_day")) for r in out),
        "fuel_type_name": (out[0].get("fuel_type_name") if out else "燃料块"),
        "fuel_type_id": fuel_type_id,
    }
    return {"rows": out, "totals": totals, "corporation_id": corporation_id,
            "fuel_type_id": fuel_type_id}
