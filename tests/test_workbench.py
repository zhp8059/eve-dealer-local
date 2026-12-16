from pathlib import Path
import tempfile,time,unittest
from types import SimpleNamespace
from app.hub_sync import DEFAULT,MarketSnapshotService
from app.store import Store
from app.inventory import IndustryData


class Workbench(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db=Store(str(Path(tmp.name)/"data.db"))
        self.addCleanup(self.db.close)

    def test_moving_tail(self):
        def request(*args,params,**kwargs):
            page=params['page']
            return dict(headers={'X-Pages':2 if page==1 else 3},
                data=[dict(order_id=page,location_id=60003760,type_id=34,price=20+page,
                           volume_remain=2,is_buy_order=False)])
        service=MarketSnapshotService(SimpleNamespace(store=self.db,esi=SimpleNamespace(request=request)))
        service.refresh(DEFAULT[0],lambda:None,lambda *_:None)
        item=self.db.get_market_stats([34],DEFAULT[0])[34]
        self.assertEqual((item["sell"],item["sell_volume"]),(21,6))
        self.assertIsNone(item["buy"])
        self.assertNotIn(34,self.db.get_market_stats([34],DEFAULT[1]))

    def test_inventory_order_and_age(self):
        db=self.db
        db.xmany("INSERT INTO types(type_id,name,volume) VALUES(?,?,?)",[(i,str(i),i) for i in range(1,151)])
        rows=[dict(item_id=i,type_id=i,quantity=i,location_id=1) for i in range(1,151)]
        db.replace_assets("char:1",rows)
        data=IndustryData(db,None,{})
        second=data.inventory_view("char:1",limit=100,offset=100,local=True,sort_keys=[("total_volume",False)])
        self.assertEqual(second["rows"][0]["type_id"],101)
        db.x("UPDATE stock_age SET changed=1")
        rows[0]["quantity"]=8
        db.replace_assets("char:1",rows[:2])
        self.assertEqual(db.q1("SELECT COUNT(*) FROM stock_age")[0],2)
        self.assertEqual(db.q1("SELECT changed FROM stock_age WHERE type_id=2")[0],1)
        self.assertGreater(db.q1("SELECT changed FROM stock_age WHERE type_id=1")[0],1)


    def test_failure_and_cancellation_keep_old_data(self):
        from app.sde import SDE
        from app import config
        from unittest.mock import patch
        import io
        tmp=Path(self.db.path).parent
        archive=tmp/"sde-latest-jsonl.zip"
        archive.write_bytes(b"original")
        sde=SDE(self.db,config.load_config())
        for cancelled in (True,False):
            response=io.BytesIO(b"partial")
            response.headers={"Content-Length":"20"}
            sde._cancel=cancelled
            with patch.object(config,"SDE_DIR",str(tmp)),patch("urllib.request.urlopen",return_value=response):
                with self.assertRaises(OSError):
                    sde.download()
            self.assertEqual(archive.read_bytes(),b"original")

    def test_repeated_page_not_published(self):
        def request(*args,**kwargs):
            return dict(headers={'X-Pages':2},data=[dict(order_id=1,location_id=60003760,
                        type_id=34,price=2,volume_remain=2,is_buy_order=False)])
        service=MarketSnapshotService(SimpleNamespace(store=self.db,esi=SimpleNamespace(request=request)))
        with self.assertRaises(ValueError):
            service.refresh(DEFAULT[0],lambda:None,lambda *_:None)
        self.assertIsNone(self.db.q1("SELECT * FROM hub_sync"))
