"""Historical samples, public stargate graph and industrial capacity estimates."""
from collections import defaultdict,deque,Counter
import json
import time
import statistics
import zlib
from .trade import match
from ..hub_sync import HUBS
from .profiles import effective_skills

SYSTEMS={60003760:30000142,60008494:30002187,60011866:30002659,60004588:30002510,60005686:30002053}


def record(db,a,b,ids):
    stamps=dict(db.q("SELECT region,stamp FROM hub_sync"))
    stamp=min(stamps.get(a,0),stamps.get(b,0))
    if time.time()-stamp>900:
        return
    samples=[]
    for tid in ids:
        books=[]
        for region,side in [(a,0),(b,1)]:
            book=[tuple(r) for r in db.q("""SELECT price,qty,minimum FROM hub_orders WHERE
                region=? AND type_id=? AND buy=? ORDER BY price """+("DESC" if side else "ASC")+",minimum",(region,tid,side))]
            books.append(book)
        samples.append((a,b,tid,stamp,zlib.compress(json.dumps(books).encode())))
    with db.conn() as c:
        c.execute("DELETE FROM route_samples WHERE stamp<?",(int(time.time())-90*86400,))
        c.executemany("INSERT OR IGNORE INTO route_samples VALUES(?,?,?,?,?)",samples)


def replay(db,a,b,tid,size,p,days):
    rows=[]
    for stamp,data in db.q("""SELECT stamp,depth FROM route_samples WHERE origin=? AND dest=?
            AND type_id=? AND stamp>=? ORDER BY stamp""",(a,b,tid,time.time()-days*86400)):
        asks,bids=json.loads(zlib.decompress(data))
        result=match(asks,bids,size,p) if asks and bids else None
        rows.append((stamp,result["net"] if result else 0))
    return rows


def volatility(values):
    changes=[b/a-1 for a,b in zip(values,values[1:]) if a>0]
    return f"{statistics.pstdev(changes):.2%}" if len(changes)>1 else "样本不足"


def path(db,a,b):
    graph=defaultdict(list)
    for x,y in db.q("SELECT origin,dest FROM gates"):
        graph[x].append(y)
    start,end=[SYSTEMS[HUBS[k]["station_id"]] for k in (a,b)]
    systems={i:(name,ss) for i,name,ss in db.q("SELECT system_id,name,security_status FROM solar_systems")}
    queue=deque([start])
    prev={start:None}
    while queue:
        x=queue.popleft()
        if x==end:
            result=[]
            while x is not None:
                result.append(systems.get(x,(str(x),None)))
                x=prev[x]
            return result[::-1]
        for y in graph[x]:
            if y not in prev:
                prev[y]=x
                queue.append(y)
    return []


def competitors(db):
    for rid,hub in HUBS.items():
        for name,own,other,buy,cid,stamp in db.q("""SELECT t.name,o.price,
                CASE WHEN o.is_buy_order THEN MAX(h.price) ELSE MIN(h.price) END,
                o.is_buy_order,o.character_id,s.stamp FROM character_orders o JOIN types t USING(type_id)
                JOIN hub_orders h ON h.region=? AND h.type_id=o.type_id AND h.buy=o.is_buy_order
                JOIN hub_sync s ON s.region=h.region
                WHERE o.location_id=? AND o.state='active' AND o.volume_remain>0
                GROUP BY o.character_id,o.order_id""",(rid,hub["station_id"])):
            if own and (other>own if buy else other<own) and time.time()-stamp<=900:
                yield (str(cid),"买价落后" if buy else "卖价偏高",name,f"{own:,.2f} → {other:,.2f}")


def schedule(db,plans,cid):
    skills=effective_skills(db.character_profile(cid),(db.kv_get(f"skills:{cid}") or {}).get("levels"))
    busy=db.q1("""SELECT count(DISTINCT job_id) FROM industry_jobs WHERE installer_id=?
        AND status IN ('active','paused') AND activity_id=1""",(cid,))[0]
    slots=1+int(skills.get(3387,0)+skills.get(24625,0))-busy
    if slots<=0:
        raise ValueError("当前角色没有空闲制造槽")
    free=[0]*slots
    used=Counter()
    bp_ready=defaultdict(int)
    result=[]
    for plan in plans:
        deps=0
        for job in sorted(plan["jobs"],key=lambda j:-j["depth"]):
            bp=job["blueprint_type_id"]
            if job["activity"]!="manufacturing":
                raise ValueError("当前排程仅支持制造工单")
            for skill,level in db.q("SELECT skill_type_id,level FROM activity_skills WHERE blueprint_type_id=? AND activity='manufacturing'",(bp,)):
                if skills.get(skill,0)<level:
                    raise ValueError(f"技能 {skill} 未满足 {level} 级，或尚未同步")
            key=plan.get("instance") if job["depth"]==0 else None
            choices=db.q("""SELECT scope,item_id,runs,quantity FROM blueprints b WHERE type_id=?
                AND NOT EXISTS(SELECT 1 FROM industry_jobs j WHERE j.scope=b.scope AND j.blueprint_id=b.item_id
                AND j.status IN ('active','ready','paused')) AND material_efficiency>=? AND time_efficiency>=?
                ORDER BY runs,item_id""",(bp,job["me"],job["te"]))
            available=[(s,i) for s,i,r,q in choices if ((s,i)==tuple(key[:2]) and
                       (s==f"char:{cid}" or s.startswith("corp:") and db.q1(
                        "SELECT 1 FROM characters WHERE character_id=? AND corporation_id=?",(cid,int(s[5:]))))
                       if key else s==f"char:{cid}")
                       and ((q!=-2 and r==-1) or (r is not None and r>=used[s,i]+job["runs"]))]
            if not available:
                raise ValueError(f"{job['product_name']} 缺少可用蓝图或流程不足")
            instance=min(available,key=bp_ready.__getitem__)
            used[instance]+=job["runs"]
            slot=min(range(slots),key=free.__getitem__)
            start=max(free[slot],deps,bp_ready[instance])
            end=start+job["time_seconds"]
            free[slot]=bp_ready[instance]=end
            deps=end
            result.append(f"槽 {slot+1} · {start/3600:.2f}–{end/3600:.2f} 小时 · {job['product_name']} × {job['runs']} · 蓝图 {instance[1]}")
    return result

