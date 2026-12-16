from datetime import datetime,timezone
from app.dealer.wealth import WealthData
from app.dealer.profiles import effective_skills

def hours(value,now):
    try:
        dt=datetime.fromisoformat(value.replace("Z","+00:00"))
        return (dt.astimezone(timezone.utc)-now).total_seconds()/3600
    except (TypeError,ValueError,AttributeError):
        return None

def overview(core):
    db=core.store
    wealth=WealthData(db,core.market,core.config)
    owners={}
    skills={}
    for x in db.q("SELECT character_id,name,corporation_id,corporation_name FROM characters"):
        cid=x["character_id"]
        key=f"char:{cid}"
        owners[key]=x["name"] or key
        if x["corporation_id"]:
            corp="corp:%s"%x["corporation_id"]
            owners[corp]=x["corporation_name"] or corp
        skills[key]=effective_skills(db.character_profile(cid),(db.kv_get(f"skills:{cid}") or {}).get("levels"))
    for row in db.q("SELECT scope FROM assets UNION SELECT scope FROM blueprints UNION SELECT scope FROM wallet_balances UNION SELECT scope FROM industry_jobs"):
        if row[0] and row[0].startswith(("char:","corp:")):owners.setdefault(row[0],row[0])
    now=datetime.now(timezone.utc)
    notices=[]
    running={}
    for x in db.q("SELECT scope,job_id,status,end_date,activity FROM industry_jobs WHERE status IN ('active','ready','paused')"):
        key=x["scope"]
        h=hours(x["end_date"],now)
        if x["status"]=="ready" or (x["status"]=="active" and h is not None and h<=0):
            notices.append((owners.get(key,key),"待核对交付",str(x["activity"] or "工业")+" #"+str(x["job_id"]),x["end_date"] or "—"))
        elif x["status"]=="active":
            running[key]=running.get(key,0)+1
    for x in db.q("SELECT corporation_id,name,structure_id,fuel_expires FROM corp_structures"):
        key="corp:%s"%x["corporation_id"]
        owners.setdefault(key,key)
        h=hours(x["fuel_expires"],now)
        if h is not None and h<=72:
            notices.append((owners[key],"燃料到期" if h<=0 else f"燃料剩余 {h:.1f} 小时",x["name"] or str(x["structure_id"]),x["fuel_expires"]))
    counts={r["scope"]:r["n"] for r in db.q("""SELECT b.scope,COUNT(*) n FROM blueprints b WHERE NOT EXISTS
       (SELECT 1 FROM industry_jobs j WHERE j.scope=b.scope AND j.blueprint_id=b.item_id AND j.status IN ('active','paused','ready'))
       GROUP BY b.scope""")}
    rows=[]
    for key,name in owners.items():
        summary=wealth.valuation(key)["summary"]
        wallet=db.wallet_balance(key)
        rows.append(dict(summary,scope=key,name=name,known_cash=bool(wallet),running=running.get(key,0),
                         free=counts.get(key,0),skills=skills.get(key,{})))
    return rows,notices

