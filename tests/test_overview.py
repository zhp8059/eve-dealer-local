import unittest,tempfile
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime,timezone,timedelta
from app.dealer.overview import overview
from app.store import Store
from app.market import MarketData

class OverviewTests(unittest.TestCase):
    def test_ownership(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=Store(str(Path(tmp)/"a.db"))
            try:
                core=SimpleNamespace(store=s,market=MarketData(s,None,{}),config={})
                self.assertEqual(overview(core),([],[]))
                s.x("INSERT INTO characters(character_id,name,corporation_id,corporation_name) VALUES (1,'A',42,'shared'),(2,'B',42,'shared')")
                s.set_wallet_balance('char:1',123)
                s.x("INSERT INTO corp_structures(structure_id,corporation_id,fuel_expires) VALUES(10,42,?)",((datetime.now(timezone.utc)+timedelta(hours=12)).isoformat(),))
                s.x("INSERT INTO industry_jobs(scope,job_id,status) VALUES('char:1',2,'ready'),('char:2',3,'active')")
                rows,alerts=overview(core)
                self.assertEqual(len(rows),3)
                self.assertEqual(len(alerts),2)
                self.assertEqual(sum(r["running"] for r in rows),1)
                self.assertEqual(sum(r["cash"] for r in rows),123)
            finally:s.close()
