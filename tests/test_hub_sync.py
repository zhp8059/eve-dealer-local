import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from app.store import Store
from app.hub_sync import MarketSnapshotService, DEFAULT, pair


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(str(Path(tmp.name)/"test.db"))
        self.addCleanup(self.store.close)
        self.service = MarketSnapshotService(SimpleNamespace(store=self.store,esi=self))
        self.total = 2
        self.calls = 0

    def request(self,*args,params,**kwargs):
        self.calls += 1
        i = params['page']
        return dict(headers={'x-pages':self.total},data=[dict(location_id=60003760,
            order_id=i,type_id=34,volume_remain=23,price=5,is_buy_order=False)])

    def run_sync(self,force=False,check=lambda:None):
        self.service.refresh(DEFAULT[0],check,lambda *_:None,force)

    def test_all_pages_and_ttl(self):
        self.total=205
        self.run_sync()
        self.run_sync()
        self.assertEqual(self.calls,205)
        self.assertEqual(self.store.q1('select count(*) from hub_orders')[0],205)

    def test_interrupted_replace(self):
        self.run_sync()
        self.total=3
        def check():
            if self.store.q1("select count(*) from hub_orders")[0]==3:
                raise InterruptedError()
        with self.assertRaises(InterruptedError):
            self.run_sync(True,check)
        self.assertEqual(self.store.q1('select orders from hub_sync')[0],2)
        self.assertEqual(self.store.q1('select count(*) from hub_orders')[0],2)

    def test_invalid_pages(self):
        self.run_sync()
        self.total=0
        with self.assertRaises(ValueError):
            self.run_sync(True)
        self.assertEqual(self.store.q1('select orders from hub_sync')[0],2)

    def test_remember(self):
        self.assertEqual(pair(self.store),DEFAULT)
        self.store.kv_set("hub_pair",list(reversed(DEFAULT)))
        self.assertEqual(pair(self.store),DEFAULT[::-1])

