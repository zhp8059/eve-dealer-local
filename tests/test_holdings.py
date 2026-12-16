import unittest
import tempfile
from pathlib import Path
from app.holdings import check_plan,holdings
from app.store import Store

class PhysicalPlans(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.s=Store(str(Path(folder.name)/"db"))
        self.db=self.s.conn()
        self.addCleanup(self.db.close)
        self.db.execute("insert into stations(station_id,name) values(18,'测试站')")
        self.db.execute("insert into assets(scope,item_id,type_id,location_id,location_flag) values('char:1',91,200,18,'Hangar')")
        self.db.execute("insert into assets(scope,item_id,type_id,location_id,location_flag) values('char:1',92,201,91,'Cargo')")
        for scope,qty,runs in [('char:1',-2,3),('corp:2',-1,-1)]:
            self.s.replace_blueprints(scope,[dict(item_id=42,type_id=100,material_efficiency=7,time_efficiency=12,quantity=qty,runs=runs,location_id=92)])

    def test_location(self):
        a,b=sorted(holdings(self.s),key=lambda r:r["scope"])
        self.assertEqual(a["kind"],"拷贝 BPC")
        self.assertEqual(b["kind"],"原图 BPO")
        self.assertIn("测试站",a["place"])
        self.assertIn("#91",a["place"])
        self.assertNotIn("测试站",b["place"])
        self.assertIn("92",b["place"])
        self.assertEqual(len(holdings(self.s,False)),2)

    def test_limits(self):
        key=("char:1",42)
        self.assertEqual(check_plan(self.s,key,100,3),(7,12))
        with self.assertRaises(ValueError):check_plan(self.s,key,100,4)
        self.assertEqual(check_plan(self.s,("corp:2",42),100,1000),(7,12))
        self.db.execute("insert into industry_jobs(scope,job_id,blueprint_id,status) values('char:1',1,42,'active')")
        with self.assertRaises(ValueError):check_plan(self.s,key,100,1)
        self.s.replace_blueprints("char:1",[])
        with self.assertRaises(ValueError):check_plan(self.s,key,100,1)

