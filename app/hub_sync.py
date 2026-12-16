"""Public trade data. Publish one complete hub in a single SQLite transaction."""
import math
from concurrent.futures import ThreadPoolExecutor
import threading
import time
from .config import REGIONS

HUBS = {v["id"]: v for v in REGIONS.values() if v.get("station_id")}
DEFAULT = (10000002, 10000043)


def pair(store):
    route = store.kv_get("hub_pair", [])
    if len(route) == 2 and all(x in HUBS for x in route) and route[0] != route[1]:
        return tuple(route)
    return DEFAULT


class PriceService:
    """Fresh station prices for local readers when no newer region summary exists."""
    @staticmethod
    def supplement(store,region,ids,quotes):
        if region not in HUBS or not ids:
            return
        status=store.q1("SELECT stamp FROM hub_sync WHERE region=?",(region,))
        if not status or time.time()-status[0]>900:
            return
        ids=[tid for tid in ids if (quotes.get(tid,{}).get("updated_at") or 0)<status[0]]
        for start in range(0,len(ids),800):
            part=ids[start:start+800]
            marks=",".join("?" for _ in part)
            for row in store.q(f"""SELECT type_id, max(CASE WHEN buy THEN price END) buy,
                min(CASE WHEN NOT buy THEN price END) sell,
                sum(CASE WHEN buy THEN qty ELSE 0 END) buy_volume,
                sum(CASE WHEN NOT buy THEN qty ELSE 0 END) sell_volume
                FROM hub_orders WHERE region=? AND type_id IN ({marks}) GROUP BY type_id""",[region]+part):
                quotes[row["type_id"]]=dict(row,region_id=region,source="ESI · "+HUBS[region]["name"],updated_at=status[0])


class MarketSnapshotService:
    def __init__(self, core):
        self.core = core

    def refresh(self, region, check, report, force=False):
        store = self.core.store
        hub = HUBS[region]
        old = store.q1("SELECT stamp FROM hub_sync WHERE region=?", (region,))
        now = int(time.time())
        if not force and old and 0 <= now-old[0] < 900:
            return
        pages, rows, seen = None, {}, set()
        def fetch(page):
            check()
            return self.core.esi.request("GET", f"/markets/{region}/orders/",
                params={"order_type":"all", "page":page}, cache=False, timeout=25, retries=2)
        def process(page,response):
            nonlocal pages
            headers = {k.lower():v for k,v in response["headers"].items()}
            count = int(headers.get("x-pages", 0))
            orders = response["data"]
            if count < page or not isinstance(orders,list) or not orders:
                raise ValueError(f"第 {page} 页不完整或总页数变化")
            # The regional page count moves as orders expire. Follow the newest
            # valid tail, but never accept a jump that discards a large range.
            if pages and abs(count-pages)>max(2,pages//50):
                raise ValueError("市场分页变化过大，请稍后重试")
            pages = count
            # A live order can straddle pages while the book changes. Never double count it.
            page_ids = {int(o["order_id"]) for o in orders}
            if not page_ids.difference(seen):
                raise ValueError(f"第 {page} 页完全重复")
            seen.update(page_ids)
            for o in orders:
                if int(o["location_id"]) != hub["station_id"]:
                    continue
                oid, tid = int(o["order_id"]), int(o["type_id"])
                qty, price = int(o["volume_remain"]), float(o["price"])
                if qty < 0 or price <= 0 or not math.isfinite(price):
                    raise ValueError(f"第 {page} 页订单价格或数量无效")
                if oid in rows:
                    previous = rows[oid]
                    if (tid,int(o["is_buy_order"])) != previous[1:3]:
                        raise ValueError("订单标识冲突")
                    qty=min(qty,previous[4])
                    price=(min if o["is_buy_order"] else max)(price,previous[3])
                if not qty:
                    rows.pop(oid,None)
                    continue
                rows[oid] = (region,tid,int(o["is_buy_order"]),price,qty,max(1,int(o.get("min_volume",1))),oid)
            report(hub["name"],page,pages)
        process(1,fetch(1))
        with ThreadPoolExecutor(max_workers=6,thread_name_prefix="market") as pool:
            start=2
            while start<=pages:
                check()
                group=range(start,min(start+24,pages+1))
                futures={i:pool.submit(fetch,i) for i in group}
                for page,future in futures.items():
                    check()
                    if page>pages:
                        break
                    process(page,future.result())
                    start=page+1
        if not rows:
            raise ValueError("目标站没有有效订单")
        check()
        with store.conn() as db:
            db.execute("DELETE FROM hub_orders WHERE region=?", (region,))
            db.executemany("INSERT INTO hub_orders VALUES(?,?,?,?,?,?,?)", rows.values())
            db.execute("INSERT OR REPLACE INTO hub_sync VALUES(?,?,?,?)",(region,now,pages,len(rows)))
            check()


class SyncCoordinator:
    def __init__(self, core):
        self.core = core
        self.stop = threading.Event()
        self.stage = ""
        self.progress = ("准备同步",0,None)
        self.errors = []

    def check(self):
        if self.stop.is_set():
            raise InterruptedError("同步已取消")

    def cancel(self):
        self.stop.set()
        if self.stage == "SDE":
            self.core.sde.cancel()

    def report(self, name, n=0, total=None):
        self.progress = (name,n,total)

    def step(self, name, fn):
        self.check()
        self.stage = name
        self.report(name)
        try:
            result = fn()
            if isinstance(result,dict) and not result.get("ok",True):
                raise ValueError(result.get("message","请求失败"))
            return result
        except Exception as exc:
            self.check()
            self.errors.append(f"{name} · {exc}")
        finally:
            self.stage = ""

    def run(self, startup=True, force=False, on_ready=None, character=None):
        core = self.core
        store = core.store
        a,b = pair(store)
        if startup:
            result=self.step("SDE",core.sde.update)
            if result and not result.get("up_to_date") and on_ready:
                on_ready("sde")
        self.step("基础价格",core.market.ensure_prices)
        self.step("工业指数",core.market.ensure_cost_indices)
        market = MarketSnapshotService(core)
        for region in (a,b):
            self.step(HUBS[region]["name"],lambda:market.refresh(region,self.check,self.report,force))
        self.check()
        if on_ready:
            on_ready("orders")
        if character:
            def refresh():
                report=core.data.refresh_all(character,include_corporation=True,include_assets=True,
                    progress=lambda n,total,label:self.report(label,n,total),cancel=self.check)
                for step in report["steps"]:
                    if not step["ok"]:
                        self.errors.append(step["name"]+" · "+step.get("error","请检查授权")[:120])
            self.step("角色及军团",refresh)
        from .dealer import trade
        # Prioritize executable opportunities under the user's real budget.
        # The enrichment pass must also consider items missing turnover data.
        settings=trade.preferences(store,core.config)
        settings.update(daily=0,days=0)
        self.report("核对候选商品")
        candidates,_=trade.scan(store,settings,route=(a,b))
        ids = [int(k.split("/")[1]) for k in store.kv_get("route_watch",{}) if k.startswith(f"{b}/")]
        ids = list(dict.fromkeys(ids+[r["type_id"] for r in candidates[:100]]))
        from .dealer.insights import record
        self.step("保存盘口样本",lambda:record(store,a,b,ids))
        # Fill destination history for potential listings even when instant bids are weak.
        listings = store.q("""WITH asks AS (SELECT type_id,min(price) p FROM hub_orders
            WHERE region=? AND buy=0 AND price<=? GROUP BY type_id)
            SELECT type_id FROM asks JOIN hub_orders USING(type_id)
            WHERE region=? AND buy=0 GROUP BY type_id HAVING min(price)>p
            ORDER BY count(*) DESC LIMIT 30""",(a,settings["cash"],b))
        ids=list(dict.fromkeys(ids+[r[0] for r in listings]))
        for i,tid in enumerate(ids,1):
            self.check()
            key = f"history/{b}/{tid}"
            if time.time()-store.kv_get(key,0) < 86400:
                continue
            def history():
                self.report("历史成交",i-1,len(ids))
                return core.market.ensure_history(tid,b)
            if self.step("历史成交",history):
                store.kv_set(key,int(time.time()))
                self.report("历史成交",i,len(ids))
            elif len(self.errors)>=5:
                break
        self.check()

