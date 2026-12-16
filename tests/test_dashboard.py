import unittest
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from pathlib import Path
from datetime import date
from app.store import Store
from app.market import MarketData
from app.dealer.dashboard import summary,net_sale

class DashboardTest(unittest.TestCase):
    def test_net_sale(self):
        r={"product":{"type_id":34},"units":10,"total_cost":22,"estimated_item_value":10000,
           "materials":[{"quantity":10,"unit_price":2}]}
        ctx={"prices":{},"market":{34:{"sell":5}},"history":{}}
        cfg={"market_sales_tax":0.03,"market_broker_fee":0.01}
        self.assertEqual(net_sale(r,ctx,cfg),48)
        self.assertIsNone(net_sale(dict(r,materials=[{"quantity":1}]),ctx,cfg))
        self.assertIsNone(net_sale(r,dict(ctx,market={}),cfg))

    def test_complete_personal_snapshots_only(self):
        with TemporaryDirectory() as tmp:
            db=Store(str(Path(tmp)/"home.db"))
            try:
                core=SimpleNamespace(store=db,market=MarketData(db,None,{}),config={})
                self.assertIsNone(summary(core)["total"])
                for key,cash in [("char:1",10),("char:2",20),("corp:3",900)]:
                    db.set_wallet_balance(key,cash)
                day=date.today().isoformat()
                db.save_asset_snapshot("char:1",day,{"total_value":10})
                self.assertEqual(summary(core)["series"],[])
                db.save_asset_snapshot("char:2",day,{"total_value":20})
                data=summary(core)
                self.assertEqual(data["series"],[(day,30)])
                self.assertEqual(data["cash"],30)
                self.assertEqual(data["total"],30)
            finally:db.close()

