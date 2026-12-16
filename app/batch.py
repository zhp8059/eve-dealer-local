"""Batch procurement from gross plans. Deduct stock once after merging."""
from collections import Counter
from . import industry
from .holdings import check_plan


def batch_totals(plans, stock, prices, fees=0, freight=0):
    if not 0 <= fees < 1 or not 0 <= freight < float("inf"):
        raise ValueError("运费和费率必须有效")
    needed, products = Counter(), Counter()
    job_cost = seconds = 0
    for plan in plans:
        if not plan.get("ok") or not plan["jobs"]:
            raise ValueError("计划无可用工单")
        for row in plan["base_materials"]:
            needed[row["type_id"]] += row["quantity"]
        for job in plan["jobs"]:
            if job["depth"] == 0:
                products[job["product_type_id"]] += job["quantity_produced"]
        job_cost += plan["totals"]["job_cost"]
        seconds += plan["totals"]["total_job_time_seconds"]
    missing = set()
    def value(tid,role):
        p = prices.get((tid,role),0)
        if not p or p<=0:
            missing.add(tid)
            return 0
        return p
    rows = []
    cash = full = job_cost + freight
    for tid,n in needed.items():
        used = min(max(stock.get(tid,0),0),n)
        unit = value(tid,"material")
        cash += (n-used)*unit
        full += n*unit
        rows.append((tid,n,used,n-used,unit))
    sales = sum(q*value(t,"product") for t,q in products.items())
    profit = sales*(1-fees)-full
    return dict(rows=rows,missing=missing,seconds=seconds,job=job_cost,
        cash=None if missing else cash,cost=None if missing else full,
        profit=None if missing else profit, tax=None if missing else sales*fees,
        hourly=profit*3600/seconds if seconds and not missing else None,
        roi=profit/full if full and not missing else None,
        breakeven=full/(1-fees) if not missing else None)


def quote(core, plans, scope, location, freight):
    db=core.store
    cfg=core.config
    allocated=Counter()
    ids=set()
    for p in plans:
        if p.get("instance"):
            key=tuple(p["instance"][:2])
            allocated[key]+=p["runs"]
            check_plan(db,key,p["root_blueprint_type_id"],allocated[key])
        ids.add(p["root_type_id"])
        ids.update(r["type_id"] for r in p["base_materials"])
    names=db.type_names(list(ids))
    stock={}
    if scope:
        sql="SELECT type_id, SUM(quantity) qty FROM assets WHERE scope=?"
        args=[scope]
        if location:
            sql+=" AND location_id=?"
            args.append(int(location))
        stock={r["type_id"]:r["qty"] for r in db.q(sql+" GROUP BY type_id",args)}
    region=int(cfg.get("region_id") or 10000002)
    market=db.get_market_stats(list(ids),region)
    prices=core.market.price_rows(list(ids))
    hist=core.market.history_prices(list(ids),region,7) if ids else {}
    values,sources={},{}
    for t in ids:
        for role in ("material","product"):
            values[t,role],sources[t,role]=industry.resolve_price(prices.get(t),market.get(t),cfg,t,hist.get(t),role)
    fees=float(cfg.get("market_sales_tax",0))+float(cfg.get("market_broker_fee",0))
    result=batch_totals(plans,stock,values,fees,freight)
    result.update(names=names,sources=sources,region=region)
    return result

def compare(core,plans,p):
    """Cost per manufactured unit, followed by immediate sales for the combined output."""
    from .hub_sync import pair,HUBS
    import time
    db=core.store
    a,b=pair(db)
    lines=["按当前材料价源核算各层单价，含工单费。中间件按实际产量分摊。"]
    jobs=[j for plan in plans for j in plan["jobs"]]
    ids={j["product_type_id"] for j in jobs}
    ids.update(m["type_id"] for j in jobs for m in j["materials"])
    ids=list(ids)
    prices=core.market.price_rows(ids)
    market=db.get_market_stats(ids,int(core.config.get("region_id") or a))
    history=core.market.history_prices(ids,int(core.config.get("region_id") or a),7)
    buy={i:industry.resolve_price(prices.get(i),market.get(i),core.config,i,history.get(i),"material")[0] for i in ids}
    products=Counter()
    total=Counter()
    for plan in plans:
        made={}
        for j in sorted(plan["jobs"],key=lambda r:-r["depth"]):
            tid=j["product_type_id"]
            materials=[(made.get(m["type_id"],buy.get(m["type_id"])),m["quantity"]) for m in j["materials"]]
            cost=None
            if all(v and v>0 for v,q in materials):
                cost=(sum(v*q for v,q in materials)+j["job_cost"])/j["quantity_produced"]
            made[tid]=cost
            fmt=lambda v:f"{v:,.2f}" if v else "缺价"
            lines.append(f"第 {j['depth']+1} 层 · {j['product_name']}    自产 {fmt(cost)}    采购 {fmt(buy.get(tid))}")
            if j["depth"]==0:
                products[tid]+=j["quantity_produced"]
                if cost is None:total[tid]=None
                elif total[tid] is not None:total[tid]+=cost*j["quantity_produced"]
    lines.append("即时出售净利 · 逐档买单，含税与滑点，异地扣除单程运费")
    for tid,n in products.items():
        info=db.type_by_id(tid) or {}
        size=info.get("packaged_volume") or info.get("volume")
        for rid in (a,b):
            label=f"{info.get('name',tid)} × {n} · {HUBS[rid]['name']}"
            stamp=db.q1("SELECT stamp FROM hub_sync WHERE region=?",(rid,))
            if not stamp or time.time()-stamp[0]>900 or total[tid] is None or (rid==b and not size):
                lines.append(label+" · 成本、体积或有效报价不足")
                continue
            remaining=n
            revenue=0
            for price,qty,minimum in db.q("SELECT price,qty,minimum FROM hub_orders WHERE region=? AND type_id=? AND buy=1 ORDER BY price DESC",(rid,tid)):
                if remaining<min(qty,minimum):continue
                take=min(qty,remaining)
                revenue+=take*price
                remaining-=take
                if remaining==0:break
            net=revenue*(1-p["tax"]/100)*(1-p["slip"]/100)-total[tid]-(n*size*p["freight"] if rid==b else 0)
            lines.append(label+(" · 买单深度不足" if remaining else f" · {net:,.2f} ISK"))
    return lines
