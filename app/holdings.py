"""Local ESI instance data. Never infer physical ownership from manual recipes."""
def kind(row):
    qty = row.get("quantity")
    if qty == -2 or (row.get("runs") is not None and row["runs"] >= 0):
        return "拷贝 BPC"
    return "原图 BPO" if qty == -1 or (qty or 0)>0 else "未知"

def check_plan(store, key, type_id, runs):
    row = store.q1("SELECT * FROM blueprints WHERE scope=? AND item_id=?", key)
    if not row or row["type_id"] != type_id:
        raise ValueError("蓝图已变更，请重新选择")
    row = dict(row)
    if store.q1("SELECT 1 FROM industry_jobs WHERE scope=? AND blueprint_id=? AND status IN ('active','paused','ready')", key):
        raise ValueError("这张蓝图有未交付项目，请先刷新工业项目")
    if kind(row) == "拷贝 BPC" and (row["runs"] is None or runs > row["runs"]):
        raise ValueError("拷贝剩余流程不足或未知，请调整流程数")
    if kind(row) == "未知":
        raise ValueError("蓝图类型未知，请刷新")
    return row["material_efficiency"],row["time_efficiency"]

def holdings(store, blueprints=True):
    owners={}
    for r in store.q("SELECT character_id,name,corporation_id,corporation_name FROM characters"):
        owners["char:%s"%r["character_id"]]=r["name"]
        if r["corporation_name"]:
            owners["corp:%s"%r["corporation_id"]]="军团 · "+r["corporation_name"]
    assets={(r["scope"],r["item_id"]):dict(r) for r in store.q("SELECT * FROM assets")}
    rows=[dict(r) for r in store.q("SELECT * FROM blueprints")] if blueprints else list(assets.values())
    if not rows:return []
    jobs={(r["scope"],r["blueprint_id"]):r["activity"] or r["status"] for r in store.q(
        "SELECT scope,blueprint_id,activity,status FROM industry_jobs WHERE status IN ('active','paused','ready')")}
    names=store.type_names(list({r["type_id"] for r in rows+list(assets.values()) if r["type_id"]}))
    roots=set()
    for r in rows:
        scope=r["scope"]
        lid=r["location_id"]
        chain=[]
        seen=set()
        while (scope,lid) in assets and lid not in seen:
            seen.add(lid)
            parent=assets[scope,lid]
            chain.append("%s #%s · %s"%(names.get(parent["type_id"]) or "容器",lid,parent["location_flag"] or "—"))
            lid=parent["location_id"]
        if lid: roots.add(lid)
        r.update(root=lid,chain=chain,owner=owners.get(scope) or scope,name=names.get(r["type_id"]) or str(r["type_id"]),
                 kind=kind(r) if blueprints else "资产",job=jobs.get((scope,r["item_id"])) or "无已知占用")
    places=store.location_names(list(roots))
    systems={}
    for table,col in (("stations","station_id"),("structures","structure_id"),("corp_structures","structure_id")):
        for r in store.q(f"SELECT a.{col} id,s.name FROM {table} a JOIN solar_systems s ON s.system_id=a.solar_system_id"):
            if r["id"] in roots:systems[r["id"]]=r["name"]
    for r in rows:
        lid=r["root"]
        place=places.get(lid) or ("未缓存地点或容器 #%s"%lid if lid else "ESI 未提供地点")
        r["place"]=" / ".join(filter(None,[systems.get(lid),place,*reversed(r["chain"]),r["location_flag"]]))
    return rows
