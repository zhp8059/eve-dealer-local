"""库存视图测试：默认「全部」范围必须真的聚合所有 scope。"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.inventory import IndustryData                       # noqa: E402
from app.store import Store                                 # noqa: E402


class InventoryViewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eve-inv-view-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "inv.db"))
        self.store.replace_assets("char:1", [
            {"item_id": 10, "type_id": 34, "quantity": 100},
            {"item_id": 11, "type_id": 35, "quantity": 50},
        ])
        self.store.replace_assets("char:2", [
            {"item_id": 20, "type_id": 34, "quantity": 25},
        ])
        self.store.replace_assets("corp:500", [
            {"item_id": 30, "type_id": 36, "quantity": 5},
        ])
        self.data = IndustryData(self.store, None, {})

    def test_all_scope_aggregates_every_scope(self):
        view = self.data.inventory_view("all", "", limit=500)
        by_type = {r["type_id"]: r["quantity"] for r in view["rows"]}
        self.assertEqual(by_type, {34: 125, 35: 50, 36: 5})
        self.assertEqual(view["meta"]["entries"], 4)
        self.assertEqual(self.store.assets_meta("all")["entries"], 4)

    def test_single_scope_is_still_filtered(self):
        view = self.data.inventory_view("char:1", "", limit=500)
        self.assertEqual({r["type_id"]: r["quantity"] for r in view["rows"]},
                         {34: 100, 35: 50})
        self.assertEqual(view["meta"]["entries"], 2)


if __name__ == "__main__":
    unittest.main()
