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
            if count < 1 or count != (pages or count) or not isinstance(orders,list) or not orders:
                raise ValueError(f"第 {page} 页不完整或总页数变化")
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
            for start in range(2,pages+1,24):
                check()
                group=range(start,min(start+24,pages+1))
                for page,response in zip(group,pool.map(fetch,group)):
                    check()
                    process(page,response)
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

    def run(self, startup=True, force=False):
        core = self.core
        store = core.store
        a,b = pair(store)
        if startup:
            self.step("SDE",core.sde.update)
        self.step("基础价格",core.market.ensure_prices)
        self.step("工业指数",core.market.ensure_cost_indices)
        market = MarketSnapshotService(core)
        for region in (a,b):
            self.step(HUBS[region]["name"],lambda:market.refresh(region,self.check,self.report,force))
        self.check()
        candidates = store.q("""WITH asks AS (SELECT type_id,min(price) p FROM hub_orders
            WHERE region=? AND buy=0 GROUP BY type_id)
            SELECT type_id FROM asks JOIN hub_orders USING(type_id)
            WHERE region=? AND buy=1 GROUP BY type_id HAVING max(price)>p
            ORDER BY max(price)-p DESC LIMIT 30""",(a,b))
        ids = [int(k.split("/")[1]) for k in store.kv_get("route_watch",{}) if k.startswith(f"{b}/")]
        ids = list(dict.fromkeys(ids+[r[0] for r in candidates]))
        from .dealer.insights import record
        self.step("保存盘口样本",lambda:record(store,a,b,ids))
        for i,tid in enumerate(ids,1):
            self.check()
            key = f"history/{b}/{tid}"
            if time.time()-store.kv_get(key,0) < 86400:
                continue
            if self.step(f"历史成交 {i}/{len(ids)}",lambda:core.market.ensure_history(tid,b)):
                store.kv_set(key,int(time.time()))
            elif len(self.errors)>=5:
                break
        self.check()

