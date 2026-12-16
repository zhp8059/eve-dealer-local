import unittest
from app.batch import batch_totals

class BatchTest(unittest.TestCase):
    def test_shared(self):
        p=dict(ok=True,jobs=[dict(depth=0,product_type_id=1,quantity_produced=2)],base_materials=[dict(type_id=2,quantity=5)],totals=dict(job_cost=3,total_job_time_seconds=1800))
        r=batch_totals([p,p],{2:7},{(2,"material"):10,(1,"product"):40},0.1,4)
        self.assertEqual(r["rows"],[(2,10,7,3,10)])
        self.assertEqual(r["cash"],40)
        self.assertEqual(r["cost"],110)
        self.assertEqual(r["hourly"],34)
        self.assertIsNone(batch_totals([p],{},{} )["profit"])

