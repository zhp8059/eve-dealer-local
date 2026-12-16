"""Station-only execution model. Never mix regional summaries with executable orders."""
from collections import Counter, defaultdict
import math
import time
from app.hub_sync import HUBS, pair

DEFAULTS=dict(cash=1e8,cargo=10000,freight=0,slip=1,profit=0,roi=0,density=0,daily=0,orders=0,days=0)


def preferences(db,cfg):
    return {**DEFAULTS,"tax":float(cfg.get("market_sales_tax",.015))*100,
            "broker":float(cfg.get("market_broker_fee",.01))*100,**db.kv_get("trade_settings",{})}


def validate(p):
    if any(not math.isfinite(v) or v<0 for v in p.values()) or p["tax"]+p["broker"]>=100 or p["slip"]>=100:
        raise ValueError("请检查参数，金额和体积不能为负，费率或滑点须小于 100%")


def match(asks,bids,size,p,listing=False):
    """Match price ordered (price, remaining, minimum) tuples, conserving order depth."""
    slip=p["slip"]/100
    fees=(p["tax"]+(p["broker"] if listing else 0))/100
    cash=p["cash"]
    room=math.floor(p["cargo"]/size)
    i=0
    remaining=asks[0][1]
    fills=[]
    for bid,need,minimum in bids:
        start=(i,remaining,cash,room,len(fills))
        target=min(need,minimum)
        while need and room and i<len(asks):
            ask,_,amin=asks[i]
            cost=ask*(1+slip)+size*p["freight"]
            margin=bid*(1-slip)*(1-fees)-cost
            n=min(remaining,need,room,math.floor(cash/cost))
            if n<min(remaining,amin) or margin<=0:
                break
            cash-=n*cost
            room-=n
            remaining-=n
            need-=n
            fills.append((n,cost,margin,ask,bid))
            if not remaining:
                i+=1
                if i<len(asks):
                    remaining=asks[i][1]
        if sum(f[0] for f in fills[start[-1]:])<target:
            i,remaining,cash,room,pos=start
            del fills[pos:]
        if not room or i>=len(asks):
            break
    if not fills:
        return None
    qty=sum(f[0] for f in fills)
    cost,net,buy,sell=[sum(f[0]*f[j] for f in fills) for j in range(1,5)]
    return dict(qty=qty,ask=buy/qty,bid=sell/qty,cost=cost,net=net,roi=100*net/cost,
                density=net/(qty*size),space=qty*size,fills=fills)


def scan(db,p,listing=False,query="",flags=(),route=None):
    validate(p)
    a,b=route or pair(db)
    if a==b or a not in HUBS or b not in HUBS:
        raise ValueError("请选择不同的贸易中心")
    stamps=dict(db.q("SELECT region,stamp FROM hub_sync"))
    if a not in stamps or b not in stamps:
        return [],"缺少完整空间站订单，请点击「同步整条路线」"
    stamp=min(stamps[a],stamps[b])
    stale=time.time()-stamp>900
    if stale and "旧报价" not in flags:
        return [],"报价超过 15 分钟，请同步路线或勾选旧报价查看"
    books=[defaultdict(list),defaultdict(list)]
    for book,(region,side) in zip(books,[(a,0),(b,int(not listing))]):
        direction="DESC" if side else "ASC"
        for tid,price,qty,minimum in db.q(f"""SELECT type_id,price,qty,minimum FROM hub_orders
                WHERE region=? AND buy=? ORDER BY type_id,price {direction},minimum""",(region,side)):
            book[tid].append((price,qty,minimum))
    hist={tid:(daily,avg) for tid,daily,avg in db.q("""SELECT type_id,SUM(volume)/30.0,
        SUM(volume*average)/NULLIF(SUM(volume),0) FROM market_history WHERE region_id=?
        AND date BETWEEN date('now','-29 days') AND date('now') GROUP BY type_id""",(b,))}
    watch=db.kv_get("route_watch",{})
    stock={r[0] for r in db.q("SELECT DISTINCT type_id FROM assets WHERE quantity>0")} if "有库存" in flags else set()
    fav=set(db.kv_get("favorite_ids",[]))
    rows=[]
    stats=Counter()
    for tid,name,en,size,group in db.q("""SELECT t.type_id,t.name,t.name_en,
        COALESCE(NULLIF(t.packaged_volume,0),t.volume),g.name FROM types t
        LEFT JOIN groups g ON t.group_id=g.group_id WHERE t.type_id IN
        (SELECT type_id FROM hub_orders WHERE region IN (?,?))""",(a,b)):
        if query.casefold() not in f"{tid} {name} {en} {group}".casefold():
            continue
        asks=books[0].get(tid)
        bids=books[1].get(tid)
        if not asks or not bids:
            stats["缺起点卖单" if not asks else "缺目的报价"]+=1
            continue
        if not size or size<=0:
            stats["缺体积"]+=1
            continue
        daily,avg=hist.get(tid,(None,None))
        count=len(bids)
        if listing:
            if not daily or daily<1:
                stats["缺日均成交"]+=1
                continue
            bids=[(bids[0][0],int(daily*min(30,p["days"] or 30)),1)]
        result=match(asks,bids,size,p,listing)
        if not result:
            stats["价差不足" if asks[0][0]>=bids[0][0] else "费用或数量限制"]+=1
            continue
        days=result["qty"]/daily if daily else None
        target=watch.get(f"{b}/{tid}")
        abnormal=bool(avg and not .5<=result["bid"]/avg<=2)
        if (result["net"]<p["profit"] or result["roi"]<p["roi"] or result["density"]<p["density"]
                or (daily or 0)<p["daily"] or count<p["orders"] or p["days"] and (not days or days>p["days"])
                or "有库存" in flags and tid not in stock or "仅收藏" in flags and tid not in fav and target is None
                or abnormal and "异常价" not in flags):
            stats["筛选排除"]+=1
            continue
        notes=[]
        if listing: notes.append("挂单估算")
        if stale: notes.append("过期")
        if abnormal: notes.append("异常价")
        if not daily: notes.append("缺历史")
        if not listing and target and bids[0][0]>=target: notes.append("已达目标")
        rows.append(dict(result,type_id=tid,name=name or en or str(tid),size=size,stamp=stamp,
            daily=daily,days=days,note=" · ".join(notes),orders=count,asks=asks,bids=bids,listing=listing))
    return sorted(rows,key=lambda r:-r["net"])," · ".join(f"{k} {v:,}" for k,v in stats.items())


def manifest(rows,p,strategy):
    """Re-quote each item with remaining funds and space. Each book is used once."""
    priority={"利润优先":"net","货舱优先":"density","稳健优先":"daily"}[strategy]
    left=dict(p)
    out=[]
    for r in sorted(rows,key=lambda r:r[priority] or 0,reverse=True):
        if time.time()-r["stamp"]>900 or "异常价" in r["note"]:
            continue
        if strategy=="稳健优先" and (not r["daily"] or r["orders"]<2):
            continue
        take=match(r["asks"],r["bids"],r["size"],left,r["listing"])
        if take and take["net"]>=p["profit"] and take["roi"]>=p["roi"] and take["density"]>=p["density"]:
            left["cash"]-=take["cost"]
            left["cargo"]-=take["space"]
            out.append(dict(take,name=r["name"],type_id=r["type_id"]))
    return out

