"""商品分析引擎测试（不联网）。"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import config as cfgmod                                # noqa: E402
from app.dealer.analysis import ProductAnalyzer                 # noqa: E402
from app.market import MarketData                               # noqa: E402
from app.store import Store                                     # noqa: E402


class FakeESI:
    def get_data(self, *args, **kwargs):
        return []


class AnalysisBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eve-analysis-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "analysis.db"))
        self.config = dict(cfgmod.DEFAULT_CONFIG)
        self.config.update({
            "region_id": 10000002,
            "price_source": "jita_sell",
            "market_sales_tax": 0.015,
            "market_broker_fee": 0.01,
            "analysis_limit": 300,
            "analysis_scan_limit": 200,
            "analysis_source_region_key": "the_forge",
            "analysis_dest_region_key": "domain",
            "analysis_me": 10,
            "analysis_te": 20,
            "analysis_exclude_blueprints": True,
            "analysis_material_price_mode": "buy",
            "refining_facility_percent": 50.0,
            "refining_reprocessing_level": 5,
            "refining_efficiency_level": 5,
            "refining_ore_level": 5,
            "refining_scrapmetal_level": 5,
            "refining_implant": "none",
        })
        self.market = MarketData(self.store, FakeESI(), self.config)
        self.analyzer = ProductAnalyzer(self.store, self.market, self.config)

    def add_group(self, group_id, name, category_id):
        self.store.x("INSERT OR REPLACE INTO groups(group_id,name,name_en,"
                     "category_id,published) VALUES(?,?,?,?,1)",
                     (int(group_id), name, name, int(category_id)))

    def add_category(self, category_id, name):
        self.store.x("INSERT OR REPLACE INTO categories(category_id,name,name_en,"
                     "published) VALUES(?,?,?,1)", (int(category_id), name, name))

    def add_type(self, type_id, name, group_id=0, category_id=4,
                 market_group_id=None, portion_size=1, published=1):
        self.store.x(
            "INSERT OR REPLACE INTO types(type_id,name,name_en,group_id,category_id,"
            "market_group_id,volume,packaged_volume,portion_size,base_price,published)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (int(type_id), name, name, int(group_id), int(category_id),
             market_group_id, 0.01, 0.01, int(portion_size), 0.0, int(published)))

    def add_price(self, type_id, buy, sell, adjusted=None, average=None):
        self.store.put_prices([(
            int(type_id),
            adjusted if adjusted is not None else sell * 0.9,
            average if average is not None else (buy + sell) / 2)])
        self.store.put_market_stats([(
            int(type_id), 10000002, buy, sell, 1000, 1000, "test")])

    def add_stats(self, type_id, region_id, buy, sell, buy_volume=1000,
                  sell_volume=1000):
        self.store.put_market_stats([(
            int(type_id), int(region_id), buy, sell, buy_volume, sell_volume, "test")])

    def add_history(self, type_id, region_id, volume):
        today = datetime.now(timezone.utc).date()
        rows = []
        for offset in (1, 2):
            rows.append({"date": str(today - timedelta(days=offset)),
                         "highest": 100, "lowest": 90, "average": 95,
                         "volume": volume, "order_count": 10})
        self.store.put_market_history(int(type_id), int(region_id), rows)


class AnalysisModeTests(AnalysisBase):
    def setUp(self):
        super().setUp()
        self.add_category(4, "材料")
        self.add_category(6, "舰船")
        self.add_category(25, "小行星")
        self.add_category(9, "蓝图")
        self.add_group(100, "测试物品", 4)
        self.add_group(462, "Veldspar", 25)
        self.add_group(25, "舰船组", 6)
        self.add_group(2, "材料组", 4)

        # 价格/倒卖/跑商候选
        self.add_type(1001, "测试商品A", 100, 4, 10)
        self.add_type(1002, "测试商品B", 100, 4, 10)
        self.add_type(1003, "测试蓝图", 100, 9, 10)
        self.add_type(1010, "测试跑商品", 100, 4, 20)
        # 再生：一个矿石和其精炼产物
        self.add_type(2000, "测试矿石", 462, 25, 30, portion_size=100)
        self.add_type(34, "测试精炼产物", 0, 4, 2)
        self.store.insert_type_materials([(2000, 34, 400)])
        # 制造：蓝本、成品、材料
        self.add_type(3000, "测试制造蓝图", 100, 9, 40)
        self.add_type(3001, "测试制造产品", 25, 6, 50)
        self.add_type(3002, "测试制造材料", 2, 4, 2)
        self.store.insert_blueprint_activities([(3000, "manufacturing", 3600, 10)])
        self.store.insert_activity_materials([(3000, "manufacturing", 3002, 10)])
        self.store.insert_activity_products([(3000, "manufacturing", 3001, 1, None)])

        # 价格：1001 买 100 / 卖 120；1002 买 200 / 卖 150（倒卖亏损）
        for tid, buy, sell in (
            (1001, 100, 120), (1002, 200, 150), (1003, 100, 120),
            (1010, 100, 110), (34, 10, 12), (2000, 15, 20),
            (3001, 900, 1000), (3002, 8, 10),
        ):
            self.add_price(tid, buy, sell)
        # 跑商的目标星域：1010 在 Domain 买 130 / 卖 150
        self.add_stats(1010, 10000043, 130, 150, 1000, 1000)
        self.add_history(1001, 10000002, 1000)
        self.add_history(1010, 10000002, 1000)
        self.add_history(1010, 10000043, 2000)
        self.add_history(2000, 10000002, 1000)
        self.add_history(34, 10000002, 1000)
        self.add_history(3001, 10000002, 500)

    def test_price_mode_and_filters(self):
        result = self.analyzer.analyze(
            mode="price", query="测试商品A", limit=20)
        self.assertEqual(result["mode_label"], "价格")
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual(row["type_id"], 1001)
        self.assertEqual(row["name"], "测试商品A")
        self.assertEqual(row["sell"], 120.0)
        self.assertEqual(row["buy"], 100.0)
        self.assertAlmostEqual(row["volume"], 1000.0)
        self.assertEqual(row["volume_source"], "30日历史")
        self.assertEqual(row["active_days"], 2)
        self.assertAlmostEqual(row["spread"], 20.0)
        # 默认排除蓝图和技能
        names = [r["name"] for r in self.analyzer.analyze(mode="price", limit=50)["rows"]]
        self.assertNotIn("测试蓝图", names)

    def test_trade_mode_ideal_profit_and_positive_filter(self):
        result = self.analyzer.analyze(
            mode="trade", query="测试商品A", positive_only=False, limit=20)
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertAlmostEqual(row["buy_cost"], 100 * 1.01)
        self.assertAlmostEqual(row["sell_revenue"], 120 * (1 - 0.015 - 0.01))
        self.assertAlmostEqual(row["profit"], 120 * 0.975 - 101)
        self.assertAlmostEqual(row["margin"], row["profit"] / 101)
        self.assertAlmostEqual(row["ideal_profit"], row["profit"] * 1000 * 0.5)
        # 负利润测试商品 B 在 positive_only 下被隐藏
        self.assertEqual(
            self.analyzer.analyze(mode="trade", query="测试商品B",
                                  positive_only=True)["rows"], [])
        self.assertEqual(
            len(self.analyzer.analyze(mode="trade", query="测试商品B",
                                      positive_only=False)["rows"]), 1)

    def test_haul_mode_chooses_better_method(self):
        result = self.analyzer.analyze(
            mode="haul", query="测试跑商品", region_id=10000002,
            dest_region_id=10000043, limit=20)
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        # 现买挂卖：110 买入，目标 150 卖出，利润更高
        self.assertEqual(row["method"], "现买挂卖")
        self.assertAlmostEqual(row["profit"], 150 * 0.975 - 110)
        self.assertAlmostEqual(row["volume"], 1000.0)
        self.assertAlmostEqual(row["ideal_profit"], row["profit"] * 1000 * 0.5)
        self.assertEqual(row["source_region"], "The Forge（吉他 Jita）")
        self.assertEqual(row["dest_region"], "Domain（艾玛 Amarr）")

    def test_reprocess_mode_continuous_value(self):
        result = self.analyzer.analyze(
            mode="reprocess", query="测试矿石", limit=20,
            material_price_mode="buy")
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        # 50% 设施 * 提炼学5(1.15) * 提炼效率5(1.10) * 矿石专精兜底5(1.10)
        factor = 0.5 * 1.15 * 1.10 * 1.10
        gross = 400 * 10 * factor / 100
        self.assertAlmostEqual(row["reprocess_value"], gross)
        self.assertAlmostEqual(row["reprocess_net_value"], gross * 0.985)
        self.assertAlmostEqual(row["direct_buy_cost"], 20)
        self.assertAlmostEqual(row["direct_profit"], gross * 0.985 - 20)
        self.assertAlmostEqual(row["buy_order_cost"], 15 * 1.01)
        self.assertAlmostEqual(row["buy_order_profit"], gross * 0.985 - 15.15)
        self.assertAlmostEqual(row["ideal_profit"], row["buy_order_profit"] * 1000)
        self.assertEqual(row["volume_source"], "30日历史")

    def test_manufacture_mode_applies_sales_fees(self):
        result = self.analyzer.analyze(
            mode="manufacture", query="测试制造产品", limit=20,
            min_volume=0, min_price=0, max_price=0)
        self.assertGreaterEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual(row["type_id"], 3001)
        self.assertAlmostEqual(row["net_price"], 1000 * 0.975)
        self.assertAlmostEqual(row["profit"], 975 - row["unit_cost"])
        self.assertAlmostEqual(row["volume"], 500.0)
        self.assertEqual(row["volume_source"], "30日历史")

    def test_category_options_and_history(self):
        options = self.analyzer.category_options()
        names = {o["name"] for o in options}
        self.assertIn("材料", names)
        history = self.analyzer.history(1001, 10000002, days=30)
        self.assertEqual(len(history), 2)
        stats = self.analyzer.history_stats(1001, 10000002)
        self.assertAlmostEqual(stats["avg_volume"], 1000.0)
        self.assertEqual(stats["active_days"], 2)


if __name__ == "__main__":
    unittest.main()
