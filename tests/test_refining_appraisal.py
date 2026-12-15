"""精炼与物资估价模块的本地单元测试（不联网）。"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.dealer.appraisal import Appraiser, TypeIndex, parse_item_lines  # noqa: E402
from app.dealer.refining import (RefiningCalculator, settings_from_config,  # noqa: E402
                                 settings_to_config)
from app.market import MarketData                                       # noqa: E402
from app.store import Store                                            # noqa: E402


class FakeESI:
    def get_data(self, *args, **kwargs):
        return []


class RefiningBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eve-refining-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "refining.db"))
        self.market = MarketData(self.store, FakeESI(), {})
        self.calc = RefiningCalculator(self.store, {})

    def add_type(self, type_id, name, name_en="", group_id=0, category_id=0,
                 portion=1, volume=0.1, base_price=0.0, published=1):
        self.store.x(
            "INSERT OR REPLACE INTO types(type_id,name,name_en,group_id,category_id,"
            "portion_size,volume,base_price,published) VALUES(?,?,?,?,?,?,?,?,?)",
            (int(type_id), name, name_en, int(group_id), int(category_id),
             int(portion), float(volume), float(base_price), int(published)))

    def add_group(self, group_id, name, category_id):
        self.store.x("INSERT OR REPLACE INTO groups(group_id,name,name_en,category_id,"
                     "published) VALUES(?,?,?,?,1)",
                     (int(group_id), name, name, int(category_id)))
        self.store.x("INSERT OR REPLACE INTO categories(category_id,name,name_en,"
                     "published) VALUES(?,?,?,1)",
                     (int(category_id), "类别%s" % category_id, "Category"))

    def add_materials(self, type_id, materials):
        self.store.xmany(
            "INSERT OR REPLACE INTO type_materials(type_id,material_type_id,quantity)"
            " VALUES(?,?,?)",
            [(int(type_id), int(mid), int(qty)) for mid, qty in materials])

    def seed_ores(self):
        for gid, name, cid in (
            (462, "Veldspar", 25), (460, "Scordite", 25),
            (465, "Ice", 25), (1884, "Ubiquitous Moon Asteroids", 25),
        ):
            self.add_group(gid, name, cid)
        self.add_type(1230, "凡晶石", "Veldspar", 462, 25, 100, 0.1)
        self.add_type(1228, "灼烧岩", "Scordite", 460, 25, 100, 0.1)
        self.add_type(16262, "冰晶矿", "Blue Ice", 465, 25, 1, 1.0)
        self.add_type(45490, "富柯石英", "Bitumens", 1884, 25, 1, 1.0)
        for mid, name, name_en in ((34, "三钛合金", "Tritanium"),
                                   (35, "类晶体胶矿", "Pyerite")):
            self.add_type(mid, name, name_en, 0, 4, 1, 0.01)
        self.add_materials(1230, [(34, 400)])
        self.add_materials(1228, [(34, 150), (35, 110)])
        self.add_materials(16262, [(35, 300)])
        self.add_materials(45490, [(34, 50)])

    def add_prices(self, rows):
        self.store.put_prices(rows)

    def settings(self, **kw):
        s = settings_from_config({"refining_facility_percent": 50,
                                  "refining_reprocessing_level": 5,
                                  "refining_efficiency_level": 5,
                                  "refining_ore_level": 5,
                                  "refining_scrapmetal_level": 5,
                                  "refining_implant": "none"})
        s.update(kw)
        return s


class RefiningFormulaTests(RefiningBase):
    def test_standard_ore_yield_formula(self):
        self.seed_ores()
        d = self.calc.yield_details(1230, self.settings())
        self.assertEqual(d["specific_skill_id"], 12195)
        self.assertAlmostEqual(d["fraction"], 0.5 * 1.15 * 1.10 * 1.10, places=9)
        self.assertAlmostEqual(d["percent"], d["fraction"] * 100, places=6)
        self.assertAlmostEqual(self.calc.yield_fraction(1230, self.settings()),
                               d["fraction"], places=9)

    def test_implant_npc_standing_and_skill_override(self):
        self.seed_ores()
        s = self.settings(implant="RX-804")
        d = self.calc.yield_details(1230, s)
        base = 0.5 * 1.15 * 1.10 * 1.10
        self.assertAlmostEqual(d["fraction"], base * 1.04, places=9)

        s = self.settings(use_npc_standing=True, npc_standing=0)
        d = self.calc.yield_details(1230, s)
        self.assertAlmostEqual(d["standing_factor"], 0.95, places=9)
        self.assertAlmostEqual(d["fraction"], base * 0.95, places=9)

        s = self.settings(use_npc_standing=True, npc_standing=6.67)
        d = self.calc.yield_details(1230, s)
        self.assertAlmostEqual(d["standing_factor"], 1.0, places=9)

        # 用外部技能表覆盖：矿石处理技能等级 0，结果应只少 2% 的乘数。
        s = self.settings()
        d2 = self.calc.yield_details(1230, s, skill_levels={12195: 0})
        self.assertAlmostEqual(d2["fraction"], 0.5 * 1.15 * 1.10, places=9)

    def test_specific_skill_for_ice_moon_and_non_ore(self):
        self.seed_ores()
        self.add_type(999, "测试组件", "Test Module", 74, 7, 1, 0.1)
        self.add_materials(999, [(34, 5)])
        self.assertEqual(self.calc.specific_skill_for(1230), 12195)
        self.assertEqual(self.calc.specific_skill_for(16262), 18025)
        self.assertEqual(self.calc.specific_skill_for(45490), 46152)
        self.assertEqual(self.calc.specific_skill_for(999), 12196)

    def test_reprocess_outputs_rounds_each_batch_down(self):
        self.seed_ores()
        result = self.calc.reprocess_outputs(1230, 250, self.settings())
        self.assertEqual(result["batches"], 2)
        self.assertEqual(result["leftover"], 50)
        perf = int(400 * 0.5 * 1.15 * 1.10 * 1.10)
        self.assertEqual(result["materials"][34]["per_batch"], perf)
        self.assertEqual(result["materials"][34]["quantity"], perf * 2)
        # 不足一份的不产生精炼产出，但会记为 leftover
        empty = self.calc.reprocess_outputs(1230, 50, self.settings())
        self.assertEqual(empty["batches"], 0)
        self.assertEqual(empty["leftover"], 50)
        self.assertEqual(empty["materials"][34]["quantity"], 0)

    def test_mix_outputs_and_coverage(self):
        self.seed_ores()
        res = self.calc.mix_outputs({1230: 1000, 1228: 100}, self.settings())
        perf_trit = (int(400 * 0.5 * 1.15 * 1.10 * 1.10) * 10
                     + int(150 * 0.5 * 1.15 * 1.10 * 1.10))
        perf_py = int(110 * 0.5 * 1.15 * 1.10 * 1.10)
        self.assertEqual(res["materials"][34], perf_trit)
        self.assertEqual(res["materials"][35], perf_py)
        cov = self.calc.coverage(res["materials"], {34: perf_trit - 1, 35: perf_py})
        by_id = {r["type_id"]: r for r in cov}
        self.assertEqual(by_id[34]["balance"], 1)
        self.assertEqual(by_id[35]["balance"], 0)

    def test_refinable_type_modes(self):
        self.seed_ores()
        ore_ids = {r["type_id"] for r in self.calc.refinable_types("ore")}
        ice_ids = {r["type_id"] for r in self.calc.refinable_types("ice")}
        moon_ids = {r["type_id"] for r in self.calc.refinable_types("moon")}
        self.assertIn(1230, ore_ids)
        self.assertIn(1228, ore_ids)
        self.assertNotIn(16262, ore_ids)
        self.assertEqual(ice_ids, {16262})
        self.assertEqual(moon_ids, {45490})
        self.assertEqual(self.calc.refinable_types("ore", "Veldspar")[0]["type_id"], 1230)

    def test_settings_roundtrip(self):
        s = self.settings(facility_percent=60.48, implant="RX-802",
                          use_npc_standing=True, npc_standing=5.5)
        cfg = settings_to_config({}, s)
        self.assertEqual(cfg["refining_facility_percent"], 60.48)
        self.assertEqual(cfg["refining_implant"], "RX-802")
        self.assertTrue(cfg["refining_use_npc_standing"])
        self.assertAlmostEqual(settings_from_config(cfg)["npc_standing"], 5.5)


class AppraisalTests(RefiningBase):
    def setUp(self):
        super().setUp()
        self.seed_ores()
        self.add_type(999, "测试组件", "Test Module", 74, 7, 1, 0.1)
        self.add_type(500, "测试蓝图", "Test Blueprint", 105, 9, 1, 0.01)
        self.add_materials(999, [(34, 5)])
        self.add_prices([
            (1230, 9.0, 10.0), (34, 5.0, 6.0), (35, 2.0, 3.0),
            (999, 80.0, 100.0), (500, 10.0, 20.0),
        ])
        self.store.put_market_stats([
            (1230, 10000002, 8.0, 12.0, 1000, 1000, "test"),
            (34, 10000002, 4.0, 6.0, 1000, 1000, "test"),
            (35, 10000002, 1.5, 2.5, 1000, 1000, "test"),
            (999, 10000002, 90.0, 110.0, 10, 10, "test"),
        ])
        self.appraiser = Appraiser(self.store, self.market, {})

    def test_parse_clipboard_formats(self):
        text = "\ufeff凡晶石*\t1,000\t材料\t0\t0.10\n灼烧岩\t250\n无效查询\t50\n\n"
        items = parse_item_lines(text)
        self.assertEqual(items[0], {"name": "凡晶石", "quantity": 1000})
        self.assertEqual(items[1], {"name": "灼烧岩", "quantity": 250})
        # 解析阶段不判断物品是否存在；无法解析的名称会在 Appraiser 里报告。
        self.assertEqual(items[2], {"name": "无效查询", "quantity": 50})
        self.assertEqual(len(items), 3)
        # 无 Tab 的简单文本也支持
        self.assertEqual(parse_item_lines("Test Module 3"),
                         [{"name": "Test Module", "quantity": 3}])

    def test_type_index_resolve(self):
        self.assertEqual(self.appraiser.index.resolve("凡晶石"), 1230)
        self.assertEqual(self.appraiser.index.resolve("Veldspar"), 1230)
        self.assertEqual(self.appraiser.index.resolve("凡晶石*"), 1230)
        self.assertIsNone(self.appraiser.index.resolve("不存在的物品"))

    def test_refining_appraisal(self):
        res = self.appraiser.appraise(
            items=[{"name": "Veldspar", "quantity": 1000}],
            settings=self.settings(),
            options={"refine_ores": True, "discount": 1.0})
        row = res["rows"][0]
        perf = int(400 * 0.5 * 1.15 * 1.10 * 1.10) * 10
        self.assertEqual(row["refined_sell"], perf * 6.0)
        self.assertEqual(row["refined_buy"], perf * 4.0)
        self.assertEqual(row["raw_sell"], 1000 * 12.0)
        self.assertEqual(res["totals"]["refined_sell"], perf * 6.0)
        self.assertTrue(res["rows"][0]["is_ore"])
        self.assertIn("精炼", res["rows"][0]["method"])

    def test_original_values_when_refine_off(self):
        res = self.appraiser.appraise(
            items=[{"name": "Veldspar", "quantity": 1000}],
            settings=self.settings(),
            options={"refine_ores": False, "discount": 1.0})
        row = res["rows"][0]
        self.assertIsNone(row["refined_sell"])
        self.assertEqual(row["chosen_sell"], 1000 * 12.0)
        self.assertEqual(res["totals"]["refined_sell"], 1000 * 12.0)

    def test_non_ore_refine_and_discount_freight(self):
        res = self.appraiser.appraise(
            items=[{"name": "Test Module", "quantity": 10}],
            settings=self.settings(),
            options={"refine_ores": True, "refine_other": True,
                     "discount": 0.5, "freight": 100})
        row = res["rows"][0]
        perf = int(5 * 0.5 * 1.15 * 1.10 * 1.10)
        self.assertEqual(row["refined_sell"], perf * 10 * 6.0)
        self.assertAlmostEqual(res["totals"]["discounted_sell"],
                               row["refined_sell"] * 0.5)
        self.assertAlmostEqual(res["totals"]["net_sell"],
                               row["refined_sell"] * 0.5 - 100)

    def test_unresolved_items_are_reported(self):
        res = self.appraiser.appraise(text="Veldspar\t100\n不存在的东西\t5\n",
                                      settings=self.settings(),
                                      options={"refine_ores": False})
        self.assertEqual(len(res["rows"]), 1)
        self.assertEqual(len(res["unresolved"]), 1)
        self.assertEqual(res["unresolved"][0]["name"], "不存在的东西")


if __name__ == "__main__":
    unittest.main()
