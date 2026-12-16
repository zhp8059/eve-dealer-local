import unittest
from app.dealer.trade import DEFAULTS,match,manifest,scan
from app.store import Store
import tempfile,time
from pathlib import Path

P=dict(DEFAULTS,slip=0,tax=0,broker=1)

class Trade(unittest.TestCase):
    def test_depth(self):
        row=match([(100,100,1),(120,900,1)],[(150,50,1),(110,950,1)],1,P)
        self.assertEqual((row["qty"],row["net"]),(100,3000))

    def test_minimum(self):
        self.assertIsNone(match([(1,19,1)],[(2,100,20)],1,P))
        row=match([(1,10,1),(2,15,1)],[(3,100,20)],1,P)
        self.assertEqual(row["qty"],25)

    def test_fees(self):
        row=match([(10,100,1)],[(20,100,1)],1,dict(P,cash=60,freight=2,tax=10),True)
        self.assertAlmostEqual(row["net"],29)
        self.assertEqual(row["qty"],5)

    def test_scan_and_packing(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Store(str(Path(tmp)/"data.db"))
            try:
                for region,price,buy in [(10000002,1,0),(10000043,3,1)]:
                    db.x("INSERT INTO hub_sync VALUES(?,?,1,2)",(region,int(time.time())))
                    for tid in (34,35):
                        db.x("INSERT OR IGNORE INTO types(type_id,name,volume) VALUES(?,?,1)",(tid,str(tid)))
                        db.x("INSERT INTO hub_orders VALUES(?,?,?,?,8,1,?)",(region,tid,buy,price,tid))
                self.assertFalse(scan(db,P,True)[0])
                rows,_=scan(db,P)
                self.assertEqual(len(rows),2)
                items=manifest(rows,dict(P,cargo=10),"利润优先")
                self.assertEqual([r["qty"] for r in items],[8,2])
                db.x("UPDATE hub_sync SET stamp=0")
                self.assertFalse(scan(db,P)[0])
            finally:
                db.close()

