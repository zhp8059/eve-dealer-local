"""Read-only summaries for the desktop home screen."""
from datetime import date, timedelta
from .overview import overview
from .routes import opportunities
from app.industry import resolve_price


def net_sale(result,ctx,cfg):
    """Net sales from the primary product, never job EIV."""
    tid=(result.get("product") or {}).get("type_id")
    units=result.get("units") or 0
    if not tid or units<=0 or not result.get("total_cost"):
        return None
    if any(not m.get("unit_price") for m in result.get("materials",[]) if m.get("quantity")):
        return None
    price,_=resolve_price(ctx["prices"].get(tid),ctx["market"].get(tid),cfg,tid,
                          ctx["history"].get(tid),role="product")
    fee=float(cfg.get("market_sales_tax",0))+float(cfg.get("market_broker_fee",0))
    if price>0 and 0<=fee<1:
        return units*price*(1-fee)


def summary(core):
    db=core.store
    rows,notes=overview(core)
    personal=[r for r in rows if r["scope"].startswith("char:")]
    wallets=[r["cash"] for r in personal if r["known_cash"]]
    series=[]
    if personal:
        scopes=[r["scope"] for r in personal]
        sql="SELECT snapshot_date, SUM(total_value) FROM asset_snapshots WHERE scope IN ("+",".join("?" for _ in scopes)+") AND snapshot_date>=? GROUP BY snapshot_date HAVING COUNT(total_value)=? ORDER BY snapshot_date"
        series=[tuple(r) for r in db.q(sql,scopes+[(date.today()-timedelta(days=89)).isoformat(),len(scopes)])]
    build=db.sde_build() or {}
    if not db.sde_ready():notes.insert(0,("数据中心","请先导入 SDE","设置",""))
    if not personal:notes.append(("角色","登录后刷新角色数据","可先使用离线工具",""))
    from .insights import competitors
    notes.extend(competitors(db))
    watch=db.kv_get("route_watch",{}) or {}
    for key,target in watch.items():
        if "/" not in key:continue
        region,tid=key.split("/",1)
        row=db.q1("""SELECT t.name,max(h.price) buy,s.stamp updated_at FROM hub_orders h
            JOIN types t USING(type_id) JOIN hub_sync s USING(region)
            WHERE h.region=? AND h.type_id=? AND h.buy=1 AND h.price>=?
            AND s.stamp>=strftime('%s','now')-900 GROUP BY h.type_id""",(region,tid,target))
        if row:
            import time
            when=time.strftime("%m-%d %H:%M",time.localtime(row["updated_at"] or 0))
            notes.append((region,"缓存买单达标",row["name"],when))
    from . import trade
    p=trade.preferences(db,core.config)
    picks,why=trade.scan(db,p)
    a,b=trade.pair(db)
    route=f"{trade.HUBS[a]['name']} → {trade.HUBS[b]['name']} · {p['cash']:,.0f} ISK / {p['cargo']:,.0f} m³ · 运费 {p['freight']:g}/m³ · 滑点 {p['slip']:g}%"
    return dict(total=sum(r["total_value"] for r in personal) if personal else None,
                cash=sum(wallets) if wallets else None,personal=len(personal),wallets=len(wallets),
                running=sum(r["running"] for r in personal),notes=notes,series=series,
                build=build.get("build_number"),rank=db.kv_get("last_industry_scan",{}) or {},
                market=picks[:5],route=route,why=why,
                favorites=db.kv_get("favorite_ids",[]) or [],recent=db.kv_get("recent_types",[]) or [])

