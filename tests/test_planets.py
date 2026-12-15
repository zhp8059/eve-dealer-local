"""行星开发引擎测试（不联网）。"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import config as cfgmod                              # noqa: E402
from app.dealer.planets import (PlanetPlanner, ensure_planet_data)  # noqa: E402
from app.market import MarketData                             # noqa: E402
from app.store import Store                                   # noqa: E402


class FakeESI:
    def get_data(self, *args, **kwargs):
        return []


class PlanetBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eve-planet-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "planet.db"))
        self.market = MarketData(self.store, FakeESI(), {})
        self.config = dict(cfgmod.DEFAULT_CONFIG)
        self.config.update({
            "region_id": 10000002,
            "planet_input_price_mode": "buy",
            "planet_output_price_mode": "sell",
            "planet_sales_tax": 0.015,
            "planet_broker_fee": 0.01,
            "planet_import_tax": 0.05,
            "planet_export_tax": 0.10,
            "planet_cc_skill": 2,
            "planet_min_tier": 2,
            "planet_optimize": False,
        })

    def add_type(self, type_id, name, category_id=41):
        self.store.x(
            "INSERT OR REPLACE INTO types(type_id,name,name_en,group_id,category_id,"
            "volume,packaged_volume,portion_size,base_price,published)"
            " VALUES(?,?,?,?,?,?,?,?,?,1)",
            (type_id, name, name, 0, category_id, 0.01, 0.01, 1, 0.0))

    def add_schematic(self, schematic_id, output_id, output_qty, cycle_time,
                      inputs, name=None, pins=None):
        self.store.x(
            "INSERT OR REPLACE INTO planet_schematics(schematic_id,name,name_en,"
            "cycle_time,output_type_id,output_quantity,inputs,pins)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (schematic_id, name or ("配方%s" % schematic_id), name or ("Recipe %s" % schematic_id),
             cycle_time, output_id, output_qty,
             json.dumps([{"type_id": tid, "quantity": qty} for tid, qty in inputs]),
             json.dumps(pins or [])))

    def add_price(self, type_id, buy, sell, average=None, adjusted=None):
        self.store.put_prices([(type_id, adjusted if adjusted is not None else sell * 0.9,
                                average if average is not None else (buy + sell) / 2)])
        self.store.put_market_stats([(type_id, 10000002, buy, sell, 1000, 1000, "test")])

    def seed_chain(self):
        for tid, name in ((9000, "原始A"), (9001, "原始B"), (9002, "原始C"),
                          (9003, "原始D"), (1000, "P1A"), (1001, "P1B"),
                          (1002, "P1C"), (1003, "P1D"), (2000, "P2A"),
                          (2001, "P2B"), (3000, "P3")):
            self.add_type(tid, name)
        self.add_schematic(1, 1000, 20, 1800, [(9000, 3000)])
        self.add_schematic(2, 1001, 20, 1800, [(9001, 3000)])
        self.add_schematic(3, 1002, 20, 1800, [(9002, 3000)])
        self.add_schematic(4, 1003, 20, 1800, [(9003, 3000)])
        self.add_schematic(5, 2000, 5, 3600, [(1000, 40), (1001, 40)])
        self.add_schematic(6, 2001, 5, 3600, [(1002, 40), (1003, 40)])
        self.add_schematic(7, 3000, 3, 3600, [(2000, 10), (2001, 10)])
        for tid, buy, sell in (
            (1000, 10, 12), (1001, 20, 25), (1002, 30, 35), (1003, 40, 45),
            (2000, 900, 1000), (2001, 800, 900), (3000, 9000, 10000),
        ):
            self.add_price(tid, buy, sell)
        self.planner = PlanetPlanner(self.store, self.market, self.config)


class PlanetDataTests(PlanetBase):
    def test_ensure_planet_data_from_zip(self):
        path = os.path.join(self.tmp, "planet.zip")
        records = [
            {"_key": 1, "name": {"zh": "测试P1", "en": "Test P1"}, "cycleTime": 1800,
             "pins": [1], "types": [{"_key": 1000, "isInput": False, "quantity": 20},
                                    {"_key": 9000, "isInput": True, "quantity": 3000}]},
            {"_key": 2, "name": {"zh": "测试P2", "en": "Test P2"}, "cycleTime": 3600,
             "pins": [2], "types": [{"_key": 2000, "isInput": False, "quantity": 5},
                                    {"_key": 1000, "isInput": True, "quantity": 40}]},
        ]
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("planetSchematics.jsonl",
                        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n")
        result = ensure_planet_data(self.store, path)
        self.assertEqual(result["planet_schematics"], 2)
        self.assertEqual(ensure_planet_data(self.store, path)["cached"], True)
        rec = self.store.q1("SELECT * FROM planet_schematics WHERE schematic_id=1")
        self.assertEqual(rec["name"], "测试P1")
        self.assertEqual(rec["output_type_id"], 1000)
        self.assertEqual(rec["cycle_time"], 1800)
        self.assertEqual(json.loads(rec["inputs"]), [{"type_id": 9000, "quantity": 3000}])


class PlanetPlannerTests(PlanetBase):
    def setUp(self):
        super().setUp()
        self.seed_chain()

    def test_tiers_and_recipe_tree(self):
        self.assertEqual(self.planner._tier_of(1000), 1)
        self.assertEqual(self.planner._tier_of(2000), 2)
        self.assertEqual(self.planner._tier_of(3000), 3)
        self.assertEqual(len(self.planner.schematics()), 7)
        self.assertEqual(len(self.planner.schematics(tier_from=2)), 3)
        self.assertEqual(len(self.planner.schematics(query="P2A")), 1)
        self.assertEqual([r["output_type_id"] for r in self.planner.used_by_products(1000)],
                         [2000])
        tree = self.planner.recipe_tree(2000)
        self.assertEqual(tree["tier"], 2)
        self.assertEqual(tree["output_quantity"], 5)
        self.assertEqual([i["type_id"] for i in tree["inputs"]], [1000, 1001])
        self.assertEqual(tree["inputs"][0]["tier"], 1)

    def test_p2_plan_with_imported_p1(self):
        plan = self.planner.build_plan(2000)
        self.assertEqual(plan["target_tier"], 2)
        self.assertEqual(plan["output_per_hour"], 5.0)
        imports = {r["type_id"]: r for r in plan["imports"]}
        self.assertEqual(set(imports), {1000, 1001})
        self.assertAlmostEqual(imports[1000]["quantity"], 40.0)
        self.assertAlmostEqual(imports[1000]["quantity_period"], 1000.0)
        self.assertAlmostEqual(imports[1001]["quantity"], 40.0)
        # 买入价 + 1% 中介费，再加 5% 进口税
        self.assertAlmostEqual(imports[1000]["unit_price"], 10 * 1.01)
        self.assertAlmostEqual(imports[1000]["total_cost"], 40 * 10 * 1.01 * 1.05)
        # 卖出价扣 1.5% 销售税 + 1% 中介费，再扣 10% 出口税
        self.assertAlmostEqual(plan["output"]["unit_price"], 1000 * (1 - 0.025))
        self.assertAlmostEqual(plan["output"]["revenue"], 5 * 1000 * 0.975 * 0.9)
        self.assertAlmostEqual(plan["profit_hour"],
                               plan["output"]["revenue"] - plan["import_cost"])
        self.assertEqual(plan["hours"], 25)
        self.assertAlmostEqual(plan["output"]["quantity_period"], 125.0)
        by_kind = {f["kind"]: f["count"] for f in plan["facilities"]}
        self.assertEqual(by_kind["advanced"], 1)
        self.assertEqual(by_kind["launchpad"], 1)
        self.assertTrue(plan["fits"])
        self.assertEqual(plan["min_cc_skill"], 1)

    def test_p3_plan_and_capacity(self):
        plan = self.planner.build_plan(3000, cc_skill=0)
        imports = {r["type_id"]: r for r in plan["imports"]}
        self.assertEqual(set(imports), {1000, 1001, 1002, 1003})
        self.assertAlmostEqual(imports[1000]["quantity"], 80.0)
        self.assertAlmostEqual(imports[1002]["quantity"], 80.0)
        self.assertEqual(plan["target_factories"], 1)
        by_kind = {f["kind"]: f["count"] for f in plan["facilities"]}
        self.assertEqual(by_kind["advanced"], 5)
        self.assertEqual(by_kind["launchpad"], 1)
        self.assertAlmostEqual(plan["cpu_need"], 5 * 500 + 3600)
        self.assertAlmostEqual(plan["pg_need"], 5 * 700 + 700)
        self.assertFalse(plan["fits"])
        self.assertEqual(plan["min_cc_skill"], 1)
        self.assertIn("当前指挥中心技能 0 放不下", "；".join(plan["notes"]))

    def test_min_tier_and_p1_plan(self):
        plan = self.planner.build_plan(3000, min_tier=3)
        self.assertEqual({r["type_id"] for r in plan["imports"]}, {2000, 2001})
        by_kind = {f["kind"]: f["count"] for f in plan["facilities"]}
        self.assertEqual(by_kind["advanced"], 1)

        plan = self.planner.build_plan(1000, min_tier=2)
        self.assertEqual(plan["imports"], [])
        self.assertEqual(len(plan["raw_materials"]), 1)
        self.assertAlmostEqual(plan["raw_materials"][0]["quantity"], 6000.0)
        by_kind = {f["kind"]: f["count"] for f in plan["facilities"]}
        self.assertEqual(by_kind["basic"], 1)
        self.assertAlmostEqual(plan["output_per_hour"], 40.0)

    def test_optimize_stops_at_negative_intermediate(self):
        # 把 P2B 的价格压到低于其 P1 投入，优化时应改为外购 P2B
        self.add_price(2001, 90, 100)
        planner = PlanetPlanner(self.store, self.market, self.config)
        plan = planner.build_plan(3000, optimize=True)
        imports = {r["type_id"]: r for r in plan["imports"]}
        self.assertIn(2001, imports)
        self.assertAlmostEqual(imports[2001]["quantity"], 10.0)
        self.assertNotIn(1002, imports)
        by_kind = {f["kind"]: f["count"] for f in plan["facilities"]}
        self.assertEqual(by_kind["advanced"], 3)  # P2A x2 + P3 x1
        self.assertEqual(plan["choices"][2001], "import")

    def test_modes_without_market_fees(self):
        plan = self.planner.build_plan(
            2000, input_mode="sell", output_mode="buy",
            sales_tax=0.0, broker_fee=0.0, import_tax=0.0, export_tax=0.0)
        imports = {r["type_id"]: r for r in plan["imports"]}
        self.assertAlmostEqual(imports[1000]["unit_price"], 12.0)
        self.assertAlmostEqual(plan["output"]["unit_price"], 900.0)
        self.assertAlmostEqual(plan["profit_hour"], 5 * 900 - 40 * 12 - 40 * 25)


if __name__ == "__main__":
    unittest.main()
