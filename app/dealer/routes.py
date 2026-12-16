"""Region-level, instant buy and sell estimates from cached ESI order summaries."""
import math
import time


def opportunities(store, origin, dest, cash, cargo, freight, slip, tax, watch=None, query=""):
    if origin == dest:
        raise ValueError("请选择两个不同的星域")
    if not all(math.isfinite(v) and v >= 0 for v in (cash,cargo,freight,slip,tax)) or slip>=1 or tax>=1:
        raise ValueError("请输入有效的非负参数，税率和滑点须小于 100%")
    source="market_stats"
    if hasattr(store,'q1') and store.q1("SELECT COUNT(*) FROM hub_sync WHERE region IN (?,?)",(origin,dest))[0]==2:
        source="""(SELECT region region_id,type_id,MAX(CASE WHEN buy THEN price END) buy,
                  MIN(CASE WHEN NOT buy THEN price END) sell,
                  SUM(CASE WHEN buy THEN qty END) buy_volume,SUM(CASE WHEN NOT buy THEN qty END) sell_volume,
                  stamp updated_at,'空间站' source FROM hub_orders JOIN hub_sync USING(region)
                  GROUP BY region,type_id)"""
    rows=store.q(f"""
        WITH history AS (
          SELECT type_id, SUM(volume)/30.0 daily,
                 SUM(average*volume)/NULLIF(SUM(volume),0) avg_price
          FROM market_history WHERE region_id=? AND date BETWEEN date('now','-29 days') AND date('now')
          GROUP BY type_id)
        SELECT t.type_id,t.name,t.name_en,COALESCE(NULLIF(t.packaged_volume,0),t.volume) size,
               a.sell ask,b.buy bid,a.sell_volume supply,b.buy_volume demand,
               MIN(a.updated_at,b.updated_at) stamp,a.source src,b.source dst,h.daily,h.avg_price
        FROM {source} a JOIN {source} b ON a.type_id=b.type_id JOIN types t ON t.type_id=a.type_id
        LEFT JOIN history h ON h.type_id=t.type_id
        WHERE a.region_id=? AND b.region_id=? AND a.sell>0 AND b.buy>0
          AND a.sell_volume>0 AND b.buy_volume>0""",(dest,origin,dest))
    out=[]
    for row in rows:
        r=dict(row)
        if query.casefold() not in f"{r['name']} {r['name_en']} {r['type_id']}".casefold():continue
        size=r["size"]
        if not size or size<=0:continue
        cost=r["ask"]*(1+slip)+freight*size
        margin=r["bid"]*(1-slip)*(1-tax)-cost
        n=min(r["supply"],r["demand"],math.floor(cargo/size),math.floor(cash/cost))
        if n<1:continue
        notes=[]
        if time.time()-(r["stamp"] or 0)>3600:notes.append("过期")
        if not r["daily"]:notes.append("缺历史")
        elif n>r["daily"]:notes.append("超日均")
        if r["avg_price"] and not 0.5<=r["bid"]/r["avg_price"]<=2:notes.append("异常价")
        if (watch or {}).get(str(r["type_id"]),math.inf)<=r["bid"]:notes.append("已达目标")
        out.append(dict(r,qty=n,net=n*margin,roi=100*margin/cost,density=margin/size,
                        days=n/r["daily"] if r["daily"] else None,note=" · ".join(notes)))
    return sorted(out,key=lambda r:-r["net"])


def history(store,tid,region,days):
    return [dict(r) for r in store.q("""SELECT date,average,volume FROM market_history
        WHERE region_id=? AND type_id=? AND date BETWEEN date('now',?) AND date('now')
        AND average>0 ORDER BY date""",(region,tid,f"-{int(days)-1} days"))]
