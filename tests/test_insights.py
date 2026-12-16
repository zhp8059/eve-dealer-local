from pathlib import Path
import unittest,tempfile,time
from app.store import Store
from app.dealer.insights import path,record,replay,schedule,competitors
from app.dealer.trade import preferences
from app.hub_sync import DEFAULT,MarketSnapshotService
from types import SimpleNamespace


class Insights(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db=Store(str(Path(tmp.name)/"db.sqlite"))
        self.addCleanup(self.db.close)

    def test_graph(self):
        self.db.x("INSERT INTO gates VALUES(30000142,2),(2,30002187),(2,30000142)")
        self.assertEqual(len(path(self.db,*DEFAULT)),3)

    def test_replay_and_competition(self):
        db=self.db
        db.x("INSERT INTO types(type_id,name) VALUES(34,'矿')")
        for rid,side,price in [(10000002,0,10),(10000043,1,30)]:
            db.x("INSERT INTO hub_sync VALUES(?,?,1,1)",(rid,int(time.time())))
            db.x("INSERT INTO hub_orders VALUES(?,34,?,?,5,1,1)",(rid,side,price))
        db.x("INSERT INTO character_orders(character_id,order_id,type_id,location_id,price,volume_remain) VALUES(4,7,34,60003760,20,5)")
        self.assertEqual(len(list(competitors(db))),1)
        record(db,*DEFAULT,[34])
        rows=replay(db,*DEFAULT,34,1,preferences(db,{}),7)
        self.assertTrue(rows[0][1]>0)

    def test_schedule(self):
        self.db.x("INSERT INTO blueprints(scope,item_id,type_id,runs,quantity) VALUES('char:1',5,90,3,-2)")
        plan={"jobs":[dict(depth=0,activity="manufacturing",blueprint_type_id=90,me=0,te=0,runs=2,product_name="测试",time_seconds=120)]}
        self.assertEqual(len(schedule(self.db,[plan],1)),1)
        with self.assertRaises(ValueError):
            schedule(self.db,[plan,plan],1)
        with self.assertRaises(ValueError):
            schedule(self.db,[dict(plan,instance=['char:1',5])],2)

    def test_partial_duplicate(self):
        def request(*args,params,**kwargs):
            i=params["page"]
            return dict(headers={"x-pages":2},data=[dict(order_id=oid,location_id=60003760,
                type_id=34,price=20,volume_remain=10-i,is_buy_order=True) for oid in (i,i+1)])
        MarketSnapshotService(SimpleNamespace(store=self.db,esi=SimpleNamespace(request=request))).refresh(
            DEFAULT[0],lambda:None,lambda *_:None)
        self.assertEqual(tuple(self.db.q1("SELECT count(*),sum(qty) FROM hub_orders")),(3,25))

