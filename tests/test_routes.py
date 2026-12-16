import sqlite3,unittest,time
from app.dealer.routes import opportunities,history

class RouteTest(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript("""
        CREATE TABLE types(type_id,name,name_en,packaged_volume,volume);
        CREATE TABLE market_stats(type_id,region_id,buy,sell,buy_volume,sell_volume,updated_at,source);
        CREATE TABLE market_history(type_id,region_id,date,average,volume);
        INSERT INTO types VALUES(34,'三钛','Tritanium',2,3);
        INSERT INTO market_stats VALUES(34,1,8,10,100,200,1,'cache'),(34,2,20,22,40,100,1,'cache');
        INSERT INTO market_history VALUES(34,2,date('now'),18,600);
        """)
    def q(self,sql,args):
        return self.db.execute(sql,args)
    def test_cost(self):
        r=opportunities(self,1,2,120,100,1,0,.1,{"34":15})[0]
        self.assertEqual((r["qty"],r["net"],r["daily"]),(10,60,20))
        self.assertIn("已达目标",r["note"])
        self.assertEqual(len(history(self,34,2,7)),1)
    def test_bounds(self):
        self.assertEqual(opportunities(self,1,2,1,1,1,0,0),[])
        self.assertEqual(opportunities(self,1,2,1000,6,0,0,0)[0]["qty"],3)
        with self.assertRaises(ValueError):opportunities(self,1,1,100,100,0,0,0)
        self.db.execute("UPDATE market_stats SET buy=NULL")
        self.assertFalse(opportunities(self,1,2,100,100,0,0,0))
