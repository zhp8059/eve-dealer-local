"""资产财富 / 市场订单模块的本地单元测试（不联网）。"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import utils                         # noqa: E402
from app.dealer.orders import OrdersData      # noqa: E402
from app.dealer.wealth import WealthData      # noqa: E402
from app.market import MarketData             # noqa: E402
from app.store import Store                   # noqa: E402


class FakeESI:
    def __init__(self, orders=None, history=None):
        self.orders = orders or []
        self.history = history or []

    def get_data(self, path, **kwargs):
        if "history" in path:
            return list(self.history)
        if "/orders/" in path:
            return list(self.orders)
        return []


def order(order_id, type_id=34, price=4.0, total=100, remain=50,
          buy=False, issued=None, state="active", duration=30):
    return {
        "order_id": order_id,
        "type_id": type_id,
        "region_id": 10000002,
        "location_id": 60003760,
        "is_buy_order": buy,
        "is_corporation": False,
        "price": price,
        "volume_total": total,
        "volume_remain": remain,
        "min_volume": 1,
        "issued": issued or utils.iso_utc(time.time() - 3600),
        "duration": duration,
        "state": state,
    }


class BaseWealthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eve-wealth-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "wealth.db"))

    def add_type(self, type_id, name, name_en="", base_price=0.0):
        self.store.x(
            "INSERT OR REPLACE INTO types(type_id,name,name_en,group_id,category_id,"
            "base_price,published) VALUES(?,?,?,?,?,?,1)",
            (int(type_id), name, name_en, 18, 4, float(base_price)))

    def seed_world(self):
        self.add_type(34, "三钛合金", "Tritanium")
        self.add_type(35, "类晶体胶矿", "Pyerite")
        self.add_type(44992, "伊甸币", "PLEX")
        self.add_type(999, "测试蓝图", "Test Blueprint", 10.0)
        self.add_type(1000, "无市场价测试物品", "No Price", 7.0)
        self.store.x(
            "INSERT INTO blueprint_activities(blueprint_type_id,activity,time,"
            "max_production_limit) VALUES(999,'manufacturing',0,1)")
        self.store.put_prices([
            (34, 1.0, 3.0), (35, 2.0, 5.0),
            (44992, 1000.0, 1200.0), (999, 90.0, 100.0),
        ])
        self.store.put_market_stats([
            (34, 10000002, 2.5, 3.5, 100, 200, "test"),
        ])
        self.store.replace_assets("char:1", [
            {"item_id": 1, "type_id": 34, "quantity": 1000, "location_id": 60003760},
            {"item_id": 2, "type_id": 35, "quantity": 500, "location_id": 60003760},
            {"item_id": 3, "type_id": 35, "quantity": 100, "location_id": 60000001},
            {"item_id": 4, "type_id": 44992, "quantity": 2, "location_id": 60003760},
            {"item_id": 5, "type_id": 999, "quantity": 1, "location_id": 60003760},
            {"item_id": 6, "type_id": 1000, "quantity": 3, "location_id": 60003760},
        ])
        self.store.replace_jobs("char:1", [{
            "job_id": 1, "status": "active", "activity": "manufacturing",
            "activity_id": 1, "facility_id": 60000001,
            "blueprint_location_id": 60000001,
            "blueprint_type_id": 999, "product_type_id": 34,
            "runs": 1, "duration": 3600,
            "start_date": "2026-12-01T00:00:00Z",
            "end_date": "2026-12-10T00:00:00Z",
        }])
        self.store.replace_character_orders(1, [
            order(1001, type_id=34, price=4.0, total=100, remain=50),
            order(1002, type_id=35, price=4.5, total=200, remain=200, buy=True),
        ])
        self.store.set_wallet_balance("char:1", 1000.0, "manual")


class OrderTests(BaseWealthTest):
    def test_fetch_orders_and_history(self):
        now = time.time()
        esi = FakeESI(
            orders=[order(1, type_id=34, price=4, total=100, remain=50),
                    order(2, type_id=35, price=5, total=100, remain=100, buy=True)],
            history=[order(3, type_id=34, price=4, total=100, remain=0,
                           issued=utils.iso_utc(now - 2 * 86400), state="completed"),
                     order(4, type_id=35, price=5, total=100, remain=40,
                           issued=utils.iso_utc(now - 5 * 86400), state="expired")],
        )
        data = OrdersData(self.store, esi, {})
        self.assertEqual(data.fetch_character_orders(1)["count"], 2)
        self.assertEqual(data.fetch_order_history(1)["count"], 2)
        self.assertEqual(self.store.orders_meta(1)["entries"], 2)
        self.assertEqual(self.store.order_history_meta(1)["entries"], 2)
        active = data.list_orders(1)
        self.assertTrue(all(r["name"] for r in active))
        self.assertIsNotNone(active[0]["expires_ts"])
        summary = data.summary(1)
        self.assertEqual(summary["count"], 2)
        self.assertEqual(summary["sell_count"], 1)
        self.assertEqual(summary["buy_count"], 1)
        self.assertAlmostEqual(summary["sell_value"], 200.0)
        self.assertAlmostEqual(summary["buy_value"], 500.0)

    def test_order_cost_survives_refresh(self):
        esi = FakeESI(orders=[order(9, price=4, total=10, remain=10)])
        data = OrdersData(self.store, esi, {})
        data.fetch_character_orders(1)
        self.store.set_order_cost(9, 2.5)
        self.assertAlmostEqual(data.list_orders(1)[0]["cost"], 2.5)
        data.fetch_character_orders(1)
        self.assertAlmostEqual(data.list_orders(1)[0]["cost"], 2.5)
        self.store.set_order_cost(9, None)
        self.assertIsNone(data.list_orders(1)[0]["cost"])

    def test_sales_summary_estimates_sell_fills(self):
        now = time.time()
        esi = FakeESI(history=[
            order(1, type_id=34, price=4, total=100, remain=0,
                  issued=utils.iso_utc(now - 2 * 86400), state="completed"),
            order(2, type_id=34, price=4, total=100, remain=30,
                  issued=utils.iso_utc(now - 3 * 86400), state="expired"),
            order(3, type_id=35, price=5, total=100, remain=100,
                  issued=utils.iso_utc(now - 2 * 86400), state="cancelled"),
            order(4, type_id=34, price=4, total=100, remain=0,
                  issued=utils.iso_utc(now - 40 * 86400), state="completed"),
            order(5, type_id=34, price=9, total=100, remain=0,
                  issued=utils.iso_utc(now - 1 * 86400), state="completed", buy=True),
        ])
        data = OrdersData(self.store, esi, {})
        data.fetch_order_history(1)
        self.add_type(34, "三钛合金", "Tritanium")
        self.add_type(35, "类晶体胶矿", "Pyerite")
        result = data.sales_summary(1, days=7)
        row = result["rows"][0]
        self.assertEqual(row["type_id"], 34)
        self.assertEqual(row["quantity"], 170)
        self.assertAlmostEqual(row["revenue"], 680.0)
        self.assertFalse(row["cost_known"])
        # 40 天前的订单不在 7 天窗口内，买单也不算销售。
        self.assertEqual(len(result["rows"]), 1)
        self.assertEqual(data.sales_summary(1, days=None)["rows"][0]["quantity"], 270)

    def test_order_history_does_not_replace_active_orders(self):
        esi = FakeESI(
            orders=[order(1, total=10, remain=10)],
            history=[order(2, total=10, remain=0, state="completed")])
        data = OrdersData(self.store, esi, {})
        data.fetch_character_orders(1)
        data.fetch_order_history(1)
        self.assertEqual([r["order_id"] for r in self.store.character_orders(1)], [1])
        self.assertEqual([r["order_id"] for r in self.store.character_order_history(1)], [2])


class WealthTests(BaseWealthTest):
    def setUp(self):
        super().setUp()
        self.seed_world()
        self.market = MarketData(self.store, FakeESI(), {})
        self.wealth = WealthData(self.store, self.market, {"region_id": 10000002})

    def test_asset_buckets_and_valuation(self):
        val = self.wealth.valuation("char:1", "average", 1.0)
        s = val["summary"]
        # 库存：Tritanium 1000×3 + Pyerite 500×5 + 无价物品 3×base(7)
        self.assertAlmostEqual(s["inventory_value"], 3000 + 2500 + 21)
        self.assertAlmostEqual(s["production_value"], 500)      # Pyerite 100×5
        self.assertAlmostEqual(s["plex_value"], 2400)           # 2×1200
        self.assertAlmostEqual(s["blueprint_value"], 100)       # 1×100
        self.assertAlmostEqual(s["orders_value"], 200)          # 卖单剩余 50×4
        self.assertAlmostEqual(s["cash"], 1000)
        self.assertAlmostEqual(s["total_value"], 3000 + 2500 + 21 + 500 + 2400 + 100 + 200 + 1000)
        buckets = {(r["type_id"], r["bucket"]) for r in val["rows"]}
        self.assertIn((44992, "plex"), buckets)
        self.assertIn((999, "blueprint"), buckets)
        self.assertIn((35, "production"), buckets)
        self.assertIn((35, "inventory"), buckets)
        self.assertIn((1000, "inventory"), buckets)

    def test_price_modes_and_discount(self):
        sell = self.wealth.valuation("char:1", "sell", 1.0)["rows"]
        trit = next(r for r in sell if r["type_id"] == 34 and r["bucket"] == "inventory")
        self.assertAlmostEqual(trit["unit_price"], 3.5)          # 盘口卖单
        py = next(r for r in sell if r["type_id"] == 35 and r["bucket"] == "inventory")
        self.assertAlmostEqual(py["unit_price"], 5.0)            # 无盘口时回退均价
        discount = self.wealth.valuation("char:1", "average", 0.5)
        s = discount["summary"]
        self.assertAlmostEqual(s["inventory_value"], (3000 + 2500 + 21) / 2)
        self.assertAlmostEqual(s["production_value"], 250)
        self.assertAlmostEqual(s["cash"], 1000)                  # 现金不参与折扣
        self.assertAlmostEqual(s["orders_value"], 200)           # 订单不参与折扣

    def test_snapshot_history_and_cash(self):
        val = self.wealth.valuation("char:1", "average", 1.0)
        self.wealth.save_snapshot("char:1", "2026-12-16", valuation=val)
        rows = self.wealth.history("char:1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["snapshot_date"], "2026-12-16")
        self.assertAlmostEqual(rows[0]["total_value"], val["summary"]["total_value"])
        self.wealth.set_cash("char:1", 42)
        self.assertEqual(self.wealth.cash("char:1")["cash"], 42)
        self.store.delete_asset_snapshot("char:1", "2026-12-16")
        self.assertEqual(self.wealth.history("char:1"), [])

    def test_orders_value_only_counts_sell_orders(self):
        self.store.replace_character_orders(1, [
            order(1, type_id=34, price=10, total=10, remain=10),
            order(2, type_id=34, price=99, total=10, remain=10, buy=True),
        ])
        val = self.wealth.valuation("char:1", "average", 1.0)
        self.assertAlmostEqual(val["summary"]["orders_value"], 100.0)


if __name__ == "__main__":
    unittest.main()
