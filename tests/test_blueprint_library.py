"""我的蓝图库数据层测试。"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.store import Store                                 # noqa: E402
from app import planner                                     # noqa: E402


class BlueprintLibraryStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eve-bp-library-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "library.db"))

    def test_upsert_list_and_delete(self):
        row = self.store.upsert_my_blueprint(
            1000, 10, 20, -1, "manual", "我的 BPO")
        self.assertEqual(row["material_efficiency"], 10)
        self.assertEqual(row["time_efficiency"], 20)
        self.assertEqual(row["runs"], -1)
        self.assertEqual(row["note"], "我的 BPO")
        self.assertEqual(len(self.store.my_blueprints()), 1)

        self.store.upsert_my_blueprint(1000, 8, 16, 100, "manual", "更新")
        updated = self.store.my_blueprint(1000)
        self.assertEqual(updated["material_efficiency"], 8)
        self.assertEqual(updated["runs"], 100)
        self.assertEqual(updated["note"], "更新")

        self.assertTrue(self.store.delete_my_blueprint(1000))
        self.assertFalse(self.store.delete_my_blueprint(1000))
        self.assertIsNone(self.store.my_blueprint(1000))

    def test_import_from_esi_best_efficiency(self):
        self.store.replace_blueprints("char:1", [
            {"item_id": 1, "type_id": 1000, "material_efficiency": 8,
             "time_efficiency": 12, "runs": 10},
            {"item_id": 2, "type_id": 1000, "material_efficiency": 10,
             "time_efficiency": 5, "runs": 1},
            {"item_id": 3, "type_id": 2000, "material_efficiency": 2,
             "time_efficiency": 3, "runs": -1},
        ])
        result = self.store.import_my_blueprints_from_esi()
        self.assertEqual(result["imported"], 2)
        self.assertEqual(result["types"], 2)
        best = self.store.my_blueprint(1000)
        self.assertEqual(best["material_efficiency"], 10)
        self.assertEqual(best["time_efficiency"], 5)
        self.assertEqual(best["source"], "ESI")
        self.assertEqual(best["runs"], 1)

    def test_import_skips_existing_unless_overwrite(self):
        self.store.upsert_my_blueprint(1000, 4, 6, -1, "manual", "手动")
        self.store.replace_blueprints("char:1", [
            {"item_id": 1, "type_id": 1000, "material_efficiency": 10,
             "time_efficiency": 20, "runs": -1},
        ])
        result = self.store.import_my_blueprints_from_esi(overwrite=False)
        self.assertEqual(result["imported"], 0)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(self.store.my_blueprint(1000)["source"], "manual")
        self.store.import_my_blueprints_from_esi(overwrite=True)
        self.assertEqual(self.store.my_blueprint(1000)["source"], "ESI")
        self.assertEqual(
            self.store.my_blueprint(1000)["material_efficiency"], 10)

    def test_planner_uses_blueprint_library_override(self):
        for tid, name, category in ((4000, "测试产品", 6),
                                    (4100, "测试产品蓝图", 9),
                                    (4001, "测试材料", 4)):
            self.store.x(
                "INSERT INTO types(type_id,name,name_en,group_id,category_id,"
                "market_group_id,volume,packaged_volume,portion_size,base_price,published)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,1)",
                (tid, name, name, 0, category, 0 if category != 9 else None,
                 0.01, 0.01, 1, 0))
        self.store.insert_blueprint_activities([(4100, "manufacturing", 3600, 1)])
        self.store.insert_activity_materials([(4100, "manufacturing", 4001, 100)])
        self.store.insert_activity_products([(4100, "manufacturing", 4000, 1, None)])
        base = planner.multi_level(
            self.store, root_blueprint_type_id=4100, runs=1, me=10, te=20,
            max_depth=1, config={}, prices={}, blueprint_levels=None)
        override = planner.multi_level(
            self.store, root_blueprint_type_id=4100, runs=1, me=10, te=20,
            max_depth=1, config={}, prices={},
            blueprint_levels={4100: (0, 0)})
        self.assertEqual(base["jobs"][0]["me"], 10.0)
        self.assertEqual(override["jobs"][0]["me"], 0.0)
        self.assertEqual(override["jobs"][0]["te"], 0.0)
        self.assertEqual(base["jobs"][0]["materials"][0]["quantity"], 90)
        self.assertEqual(override["jobs"][0]["materials"][0]["quantity"], 100)


if __name__ == "__main__":
    unittest.main()
