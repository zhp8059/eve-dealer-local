"""合同扫描与蓝图拷贝分析测试（不联网）。"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import config as cfgmod                                     # noqa: E402
from app import utils                                                # noqa: E402
from app.dealer.contracts import (ContractAnalyzer, ContractService,  # noqa: E402
                                  is_blueprint_title)
from app.market import MarketData                                    # noqa: E402
from app.store import Store                                          # noqa: E402


class FakeESI:
    def __init__(self, rows):
        self.rows = rows
        self.items = {}
        self.errors = set()
        self.paged_paths = []

    def get_paged(self, path, params=None, max_pages=200, **kwargs):
        self.paged_paths.append(path)
        return list(self.rows)

    def get_data(self, path, **kwargs):
        contract_id = int(str(path).strip("/").split("/")[-1])
        if contract_id in self.errors:
            raise RuntimeError("模拟 ESI 错误")
        return list(self.items.get(str(contract_id), []))

    def map_concurrent(self, fn, items, workers=None):
        return [fn(item) for item in items]


def future():
    # 足够远的日期，避免测试随当前时间失效
    return "2099-01-01T00:00:00Z"


class ContractServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eve-contract-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "contracts.db"))
        self.config = {"region_id": 10000002, "contract_scan_batch": 2,
                       "concurrency": 1}
        self.esi = FakeESI([])
        self.service = ContractService(self.store, self.esi, self.config)

    def contract(self, cid, title, price=1000000.0, issued="2026-12-01T00:00:00Z"):
        return {
            "contract_id": cid, "type": "item_exchange", "title": title,
            "price": price, "reward": 0, "collateral": 0, "volume": 0.01,
            "issuer_id": 1, "issuer_corporation_id": 2,
            "date_issued": issued, "date_expired": future(),
            "days_to_complete": 0, "start_location_id": 0, "end_location_id": 0,
            "for_corporation": False,
        }

    def test_title_filter(self):
        self.assertTrue(is_blueprint_title("Raven Blueprint Copy"))
        self.assertTrue(is_blueprint_title("10/20 BPC 5 runs"))
        self.assertTrue(is_blueprint_title("10流程蓝图复制"))
        self.assertFalse(is_blueprint_title("Some module contract"))
        self.assertFalse(is_blueprint_title(""))

    def test_refresh_caches_only_blueprint_titles(self):
        self.esi.rows = [
            self.contract(1, "Raven Blueprint Copy"),
            self.contract(2, "Some module bundle"),
            self.contract(3, "10/20 BPC 5 runs"),
        ]
        result = self.service.refresh_region(10000002)
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["candidates"], 2)
        self.assertEqual(result["listed"], 2)
        stats = self.service.stats(10000002)
        self.assertEqual(stats["candidates"], 2)
        self.assertEqual(stats["pending"], 2)
        rows = {r["contract_id"]: dict(r) for r in self.store.q(
            "SELECT * FROM public_contracts ORDER BY contract_id")}
        self.assertEqual(set(rows), {1, 3})
        self.assertEqual(rows[1]["title"], "Raven Blueprint Copy")
        self.assertEqual(rows[1]["listed"], 1)
        self.assertEqual(rows[1]["price"], 1000000.0)

    def test_scan_batch_and_scanned_items(self):
        self.esi.rows = [self.contract(1, "Raven Blueprint Copy"),
                         self.contract(3, "10/20 BPC 5 runs")]
        self.esi.items = {
            "1": [{"record_id": 11, "item_id": 101, "type_id": 1000, "quantity": 1,
                   "is_included": True, "is_blueprint_copy": True,
                   "material_efficiency": 10, "time_efficiency": 20, "runs": 10}],
            "3": [{"record_id": 12, "item_id": 102, "type_id": 2000, "quantity": 1,
                   "is_included": True, "is_blueprint_copy": True,
                   "material_efficiency": 0, "time_efficiency": 0, "runs": 1},
                  {"record_id": 13, "item_id": 103, "type_id": 34, "quantity": 500,
                   "is_included": True, "is_blueprint_copy": False}],
        }
        self.service.refresh_region(10000002)
        result = self.service.scan_pending(10000002, limit=1)
        self.assertEqual(result["scanned"], 1)
        self.assertEqual(result["pending_remaining"], 1)
        self.assertEqual(result["bpc_contracts"], 1)
        result = self.service.scan_pending(10000002, limit=5)
        self.assertEqual(result["scanned"], 1)
        self.assertEqual(result["pending_remaining"], 0)
        self.assertEqual(result["bpc_contracts"], 1)
        scanned = self.service.list_scanned(10000002)
        self.assertEqual(len(scanned), 2)
        by_id = {r["contract"]["contract_id"]: r for r in scanned}
        self.assertTrue(any(i["is_blueprint_copy"] for i in by_id[1]["items"]))
        self.assertEqual(len(by_id[3]["items"]), 2)
        stats = self.service.stats(10000002)
        self.assertEqual(stats["scanned"], 2)
        self.assertEqual(stats["bpc_contracts"], 2)
        self.assertEqual(stats["pending"], 0)

    def test_errors_can_be_retried(self):
        self.esi.rows = [self.contract(1, "Raven Blueprint Copy")]
        self.esi.errors.add(1)
        self.service.refresh_region(10000002)
        result = self.service.scan_pending(10000002, limit=5)
        self.assertEqual(result["errors"], 1)
        self.assertEqual(result["ok"], 0)
        self.assertEqual(self.service.stats(10000002)["failed"], 1)
        self.assertEqual(self.service.retry_failed(10000002), 1)
        self.esi.errors.clear()
        self.esi.items = {"1": [{"record_id": 1, "type_id": 1000, "quantity": 1,
                                 "is_included": True, "is_blueprint_copy": True}]}
        result = self.service.scan_pending(10000002, limit=5)
        self.assertEqual(result["errors"], 0)
        self.assertEqual(result["ok"], 1)
        self.assertEqual(self.service.stats(10000002)["failed"], 0)

    def test_unlisted_contracts_are_hidden_but_scanned_state_kept(self):
        self.esi.rows = [self.contract(1, "Raven Blueprint Copy"),
                         self.contract(3, "10/20 BPC 5 runs")]
        self.esi.items = {"1": [{"record_id": 1, "type_id": 1000, "quantity": 1,
                                 "is_included": True, "is_blueprint_copy": True}],
                          "3": [{"record_id": 2, "type_id": 2000, "quantity": 1,
                                 "is_included": True, "is_blueprint_copy": True}]}
        self.service.refresh_region(10000002)
        self.service.scan_pending(10000002, limit=5)
        before = dict(self.store.q1(
            "SELECT items_scanned_at,listed FROM public_contracts WHERE contract_id=1"))
        self.esi.rows = [self.contract(3, "10/20 BPC 5 runs")]
        self.service.refresh_region(10000002)
        after = dict(self.store.q1(
            "SELECT items_scanned_at,listed FROM public_contracts WHERE contract_id=1"))
        self.assertEqual(after["listed"], 0)
        self.assertEqual(after["items_scanned_at"], before["items_scanned_at"])
        self.assertEqual(self.service.stats(10000002)["candidates"], 1)


class ContractAnalyzerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eve-contract-analyzer-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "analyzer.db"))
        self.market = MarketData(self.store, FakeESI([]), {})
        self.config = dict(cfgmod.DEFAULT_CONFIG)
        self.config.update({
            "region_id": 10000002, "price_source": "jita_sell",
            "contract_scan_batch": 80, "concurrency": 1,
        })
        for type_id, name, name_en, group_id, category_id, meta, tech in (
            (1000, "测试蓝图", "Test Blueprint", 105, 9, None, None),
            (1100, "测试产品", "Test Product", 25, 6, 1, 1),
            (1200, "三钛合金", "Tritanium", 0, 4, None, None),
            (2000, "测试T2蓝图", "Test T2 Blueprint", 176, 9, 2, 2),
            (2100, "测试T2产品", "Test T2 Product", 25, 6, 2, 2),
            (2001, "测试T1蓝图", "Test T1 Blueprint", 105, 9, None, None),
            (1201, "数据核心", "Datacore", 0, 4, None, None),
            (34201, "加速装置解码器", "Accelerant Decryptor", 1304, 35, None, None),
        ):
            self.store.x(
                "INSERT INTO types(type_id,name,name_en,group_id,category_id,"
                "meta_group_id,tech_level,volume,packaged_volume,portion_size,"
                "base_price,published) VALUES(?,?,?,?,?,?,?,?,?,?,?,1)",
                (type_id, name, name_en, group_id, category_id, meta, tech,
                 0.01, 0.01, 1, 0.0))
        self.store.insert_blueprint_activities([
            (1000, "manufacturing", 3600, 10),
            (2000, "manufacturing", 3600, 10),
            (2001, "invention", 3600, 10),
        ])
        self.store.insert_activity_materials([
            (1000, "manufacturing", 1200, 10),
            (2000, "manufacturing", 1200, 5),
            (2001, "invention", 1201, 2),
        ])
        self.store.insert_activity_products([
            (1000, "manufacturing", 1100, 1, None),
            (2000, "manufacturing", 2100, 1, None),
            (2001, "invention", 2000, 10, 0.5),
        ])
        # 三钛：卖单 10、调整价 8、平均价 9；测试产物：卖单 100；
        # T2 产物：卖单 200；数据核心：卖单 1000；测试 BPO：卖单 100000。
        self.store.put_prices([
            (1200, 8, 9), (1100, 80, 90), (2100, 150, 160),
            (1201, 900, 950), (1000, 90000, 95000),
        ])
        self.store.put_market_stats([
            (1200, 10000002, 8, 10, 1000, 1000, "test"),
            (1100, 10000002, 80, 100, 1000, 1000, "test"),
            (2100, 10000002, 150, 200, 1000, 1000, "test"),
            (1201, 10000002, 900, 1000, 1000, 1000, "test"),
            (1000, 10000002, 80000, 100000, 10, 10, "test"),
            (34201, 10000002, 900, 1000, 100, 100, "test"),
        ])
        self.store.put_prices([(34201, 900, 950)])
        self.analyzer = ContractAnalyzer(
            self.store, self.market, self.config, cost_index=0.0)

    def test_categories(self):
        self.assertEqual(self.analyzer.category_for_product(
            {"tech_level": 1, "meta_group_id": 1}), "原本拷贝")
        self.assertEqual(self.analyzer.category_for_product(
            {"tech_level": 1, "meta_group_id": 4}), "挖坟任务")
        self.assertEqual(self.analyzer.category_for_product(
            {"tech_level": 2, "meta_group_id": 2}), "发明获得")
        self.assertEqual(self.analyzer.category_for_product(
            {"tech_level": 3, "meta_group_id": 14}), "发明获得")
        self.assertEqual(self.analyzer.category_for(1000), "原本拷贝")
        self.assertEqual(self.analyzer.category_for(2000), "发明获得")

    def test_original_copy_contract_analysis(self):
        contract = {"contract_id": 1, "title": "Test Blueprint Copy",
                    "price": 1000.0}
        items = [{"type_id": 1000, "quantity": 1, "is_blueprint_copy": True,
                  "material_efficiency": 10, "time_efficiency": 20, "runs": 10}]
        result = self.analyzer.analyze_contract(contract, items)
        self.assertIsNotNone(result)
        self.assertEqual(result["category"], "原本拷贝")
        self.assertEqual(result["blueprint_names"], "测试蓝图")
        self.assertEqual(result["me_te"], "10/20")
        self.assertEqual(result["runs"], 10)
        self.assertAlmostEqual(result["contract_price"], 1000.0)
        self.assertEqual(result["revenue"], 10 * 100.0)
        self.assertGreater(result["material_cost"], 0.0)
        self.assertAlmostEqual(result["total_cost"],
                               result["contract_price"] + result["material_cost"]
                               + result["job_cost"])
        self.assertAlmostEqual(result["profit"], result["revenue"] - result["total_cost"])
        self.assertGreater(result["bpo_price"], 0.0)
        self.assertIn("约原图价", result["comment"])
        self.assertEqual(result["other_item_count"], 0)

    def test_invented_contract_and_pack(self):
        contract = {"contract_id": 2, "title": "Test T2 BPC",
                    "price": 5000.0}
        items = [{"type_id": 2000, "quantity": 1, "is_blueprint_copy": True,
                  "material_efficiency": 0, "time_efficiency": 0, "runs": 10}]
        result = self.analyzer.analyze_contract(contract, items)
        self.assertIsNotNone(result)
        self.assertEqual(result["category"], "发明获得")
        self.assertIsNotNone(result["invention_cost"])
        self.assertGreater(result["invention_cost"], 0.0)
        self.assertIn("约发明成本", result["comment"])

        # 一张 BPC 加一堆普通物品：只分析 BPC，同时记录其它物品数量。
        pack_items = [
            {"type_id": 1000, "quantity": 1, "is_blueprint_copy": True,
             "material_efficiency": 10, "time_efficiency": 20, "runs": 10},
            {"type_id": 1100, "quantity": 5, "is_blueprint_copy": False},
        ]
        pack = self.analyzer.analyze_contract(
            {"contract_id": 3, "title": "BPC pack", "price": 2000.0}, pack_items)
        self.assertEqual(pack["other_item_count"], 1)
        self.assertEqual(pack["category"], "原本拷贝")

    def test_invention_decryptor_is_applied(self):
        base_cost = self.analyzer._invention_result(2001)["total_cost"]
        self.assertIsNotNone(self.analyzer.invention_cost(2000, 10))
        self.config["invention_decryptor_type_id"] = 34201
        analyzer = ContractAnalyzer(
            self.store, self.market, self.config, cost_index=0.0)
        cost = analyzer.invention_cost(2000, 10)
        # 加速装置：成功率 ×1.2（0.5→0.6）、流程 +1（10→11）、解码器成本 1000。
        expected = (base_cost + 1000.0) / 0.6 * (10.0 / 11.0)
        self.assertAlmostEqual(cost, expected, places=4)

    def test_mixed_pack_category(self):
        items = [
            {"type_id": 1000, "quantity": 1, "is_blueprint_copy": True,
             "material_efficiency": 10, "time_efficiency": 20, "runs": 10},
            {"type_id": 2000, "quantity": 1, "is_blueprint_copy": True,
             "material_efficiency": 0, "time_efficiency": 0, "runs": 10},
        ]
        result = self.analyzer.analyze_contract(
            {"contract_id": 4, "title": "Mixed BPC pack", "price": 10000.0}, items)
        self.assertEqual(result["category"], "混合")
        self.assertEqual(set(result["categories"]), {"原本拷贝", "发明获得"})
        self.assertEqual(len(result["blueprints"]), 2)
        self.assertIn("混合类别", result["comment"])


if __name__ == "__main__":
    unittest.main()
