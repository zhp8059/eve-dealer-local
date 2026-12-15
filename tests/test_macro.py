"""宏观经济引擎测试（不联网）。"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import config as cfgmod                          # noqa: E402
from app.dealer import macro                              # noqa: E402
from app.market import MarketData                         # noqa: E402
from app.store import Store                               # noqa: E402


class FakeESI:
    def get_data(self, *args, **kwargs):
        return []


class MacroTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eve-macro-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "macro.db"))
        self.config = dict(cfgmod.DEFAULT_CONFIG)
        self.config.update({"region_id": 10000002, "price_source": "jita_sell"})
        self.market = MarketData(self.store, FakeESI(), self.config)

    def add_type(self, type_id, name, category_id=4, group_id=0,
                 market_group_id=None, meta_group_id=1, tech_level=1, base_price=0.0):
        self.store.x(
            "INSERT OR REPLACE INTO types(type_id,name,name_en,group_id,category_id,"
            "market_group_id,meta_group_id,tech_level,volume,packaged_volume,"
            "portion_size,base_price,published) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1)",
            (int(type_id), name, name, group_id, category_id, market_group_id,
             meta_group_id, tech_level, 0.01, 0.01, 1, base_price))

    def add_history(self, type_id, region_id, volume):
        today = datetime.now(timezone.utc).date()
        rows = [{"date": str(today - timedelta(days=days)), "highest": 100,
                 "lowest": 90, "average": 95, "volume": volume, "order_count": 10}
                for days in (1, 2)]
        self.store.put_market_history(int(type_id), int(region_id), rows)

    def test_price_index_weighted_and_previous_delta(self):
        self.add_type(34, "三钛合金", base_price=2.0)
        self.add_type(35, "类晶体胶矿", base_price=8.0)
        self.store.put_market_stats([
            (34, 10000002, 3, 5, 1000, 1000, "test"),
            (35, 10000002, 9, 11, 1000, 1000, "test"),
        ])
        self.add_history(34, 10000002, 1000)
        self.add_history(35, 10000002, 2000)
        self.store.kv_set("macro_price_index_history", {
            "minerals": [{"date": "2000-01-01", "value": 100.0}],
        })
        result = macro.price_indices(self.store, self.market, record=True)
        by_key = {g["key"]: g for g in result["groups"]}
        minerals = by_key["minerals"]
        # 34: mid=4, index=200, weight value=4000
        # 35: mid=10, index=125, weight value=20000
        self.assertAlmostEqual(minerals["index"], (4000 * 200 + 20000 * 125) / 24000)
        self.assertAlmostEqual(minerals["change_pct"], 37.5)
        samples = {s["type_id"]: s for s in minerals["samples"]}
        self.assertAlmostEqual(samples[34]["sample_index"], 200.0)
        self.assertAlmostEqual(samples[35]["sample_index"], 125.0)
        self.assertAlmostEqual(samples[34]["weight"], 4000 / 24000 * 100)
        hist = self.store.kv_get("macro_price_index_history")["minerals"]
        self.assertEqual(hist[-1]["value"], round(minerals["index"], 4))

    def test_manufacturing_environment_metrics(self):
        self.store.x(
            "INSERT OR REPLACE INTO categories(category_id,name,name_en,published)"
            " VALUES(6,'舰船','Ship',1)")
        self.add_type(3000, "测试产品", category_id=6, market_group_id=1,
                      meta_group_id=1, tech_level=1)
        self.add_type(3100, "测试产品蓝图", category_id=9, market_group_id=None)
        self.add_type(3200, "测试材料", category_id=4, market_group_id=2)
        self.store.insert_blueprint_activities([(3100, "manufacturing", 3600, 1)])
        self.store.insert_activity_materials([(3100, "manufacturing", 3200, 10)])
        self.store.insert_activity_products([(3100, "manufacturing", 3000, 1, None)])
        self.store.put_prices([
            (3000, 900, 950), (3200, 8, 9),
        ])
        self.store.put_market_stats([
            (3000, 10000002, 900, 1000, 500, 500, "test"),
            (3200, 10000002, 8, 10, 5000, 5000, "test"),
        ])
        self.add_history(3000, 10000002, 500)
        result = macro.manufacturing_environment(self.store, self.market, self.config)
        self.assertEqual(result["computed_count"], 1)
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual(row["type_id"], 3000)
        self.assertAlmostEqual(row["unit_price"], 1000.0)
        self.assertAlmostEqual(row["profit"], 1000 * 0.94 - row["unit_cost"])
        self.assertAlmostEqual(row["daily_volume"], 500.0)
        self.assertGreater(row["time_seconds"], 0)
        self.assertAlmostEqual(row["daily_output"], 86400.0 / row["time_seconds"])
        self.assertAlmostEqual(row["daily_profit_per_line"],
                               row["profit"] * row["daily_output"])
        metrics = result["metrics"]
        self.assertEqual(metrics["products"], 1)
        self.assertEqual(metrics["profitable"], 1)
        self.assertAlmostEqual(metrics["prosperity"], 1.0)
        self.assertAlmostEqual(metrics["profit_space"], row["profit"] * 500)
        self.assertAlmostEqual(metrics["line_demand"], 500 / row["daily_output"])
        self.assertAlmostEqual(metrics["average_profit"], row["profit"] * row["daily_output"])
        self.assertEqual(len(result["by_category"]), 1)
        self.assertEqual(result["by_category"][0]["name"], "舰船")
        self.assertEqual(result["by_tech"][0]["name"], "T1")
        self.assertTrue(any("未递归拆解组件" in note for note in result["notes"]))

    def test_faction_products_are_excluded(self):
        self.add_type(3000, "非势力产品", category_id=6, market_group_id=1,
                      meta_group_id=1)
        self.add_type(3010, "势力产品", category_id=6, market_group_id=1,
                      meta_group_id=4)
        for tid in (3000, 3010):
            bp = tid + 100
            self.add_type(bp, "蓝图%s" % tid, category_id=9, market_group_id=None)
            self.store.insert_blueprint_activities([(bp, "manufacturing", 3600, 1)])
            self.store.insert_activity_products([(bp, "manufacturing", tid, 1, None)])
        candidates, total = macro._candidate_products(self.store, 100)
        self.assertEqual(total, 1)
        self.assertEqual([c["type_id"] for c in candidates], [3000])

    def test_sample_type_ids(self):
        ids = macro.all_sample_type_ids()
        for tid in (34, 35, 2870, 16670, 4051, 9848):
            self.assertIn(tid, ids)

    def test_index_history_from_market_history(self):
        self.add_type(34, "三钛合金", base_price=2.0)
        self.add_type(35, "类晶体胶矿", base_price=8.0)
        self.add_history(34, 10000002, 1000)
        self.add_history(35, 10000002, 2000)
        series = macro.index_history(self.store, "minerals", days=30)
        self.assertEqual(len(series), 2)
        # 历史用每日成交均价 95；权重按成交量×均价。
        expected = ((1000 * 95 * (95 * 100 / 2)) +
                    (2000 * 95 * (95 * 100 / 8))) / (1000 * 95 + 2000 * 95)
        self.assertAlmostEqual(series[-1]["index"], expected)
        self.assertEqual(series[-1]["samples"], 2)


if __name__ == "__main__":
    unittest.main()
