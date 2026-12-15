"""LP 商店缓存与估值测试（不联网）。"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import config as cfgmod                                      # noqa: E402
from app.dealer.lp import (LPEvaluator, LPStoreService, ensure_npc_data)  # noqa: E402
from app.market import MarketData                                     # noqa: E402
from app.store import Store                                          # noqa: E402


class FakeESI:
    def __init__(self):
        self.offers = {}
        self.paths = []
        self.forces = []

    def get_data(self, path, **kwargs):
        self.paths.append(path)
        self.forces.append(kwargs.get("force"))
        cid = int(str(path).strip("/").split("/")[-2])
        return list(self.offers.get(cid, []))


class LPBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eve-lp-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "lp.db"))
        self.market = MarketData(self.store, FakeESI(), {})
        self.config = dict(cfgmod.DEFAULT_CONFIG)
        self.config.update({
            "region_id": 10000002,
            "lp_sales_tax": 0.015,
            "lp_broker_fee": 0.01,
            "lp_output_price_mode": "sell",
            "lp_required_price_mode": "buy",
        })

    def write_npc_zip(self):
        path = os.path.join(self.tmp, "npc.zip")
        factions = [
            {"_key": 500001, "name": {"zh": "加达里合众国", "en": "Caldari State"},
             "corporationID": 1000035, "militiaCorporationID": 1000180},
            {"_key": 500010, "name": {"zh": "古斯塔斯海盗", "en": "Guristas Pirates"},
             "corporationID": 1000127},
        ]
        corps = [
            {"_key": 1000035, "name": {"zh": "加达里海军", "en": "Caldari Navy"},
             "factionID": 500001, "tickerName": "CN", "lpOfferTables": [1, 2],
             "deleted": False},
            {"_key": 1000009, "name": {"zh": "加达里后勤部", "en": "Caldari Provisions"},
             "factionID": 500001, "tickerName": "CP", "lpOfferTables": [],
             "deleted": False},
            {"_key": 1000127, "name": {"zh": "古斯塔斯集团", "en": "Guristas"},
             "factionID": 500010, "tickerName": "G", "lpOfferTables": [3],
             "deleted": False},
            {"_key": 1000999, "name": {"zh": "已删除军团", "en": "Deleted Corp"},
             "factionID": 500001, "tickerName": "DEL", "lpOfferTables": [4],
             "deleted": True},
        ]
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("factions.jsonl",
                        "\n".join(json.dumps(r, ensure_ascii=False) for r in factions) + "\n")
            zf.writestr("npcCorporations.jsonl",
                        "\n".join(json.dumps(r, ensure_ascii=False) for r in corps) + "\n")
        return path

    def add_type(self, type_id, name, name_en, category_id, group_id=0,
                 tech_level=None, meta_group_id=None, volume=0.01):
        self.store.x(
            "INSERT OR REPLACE INTO types(type_id,name,name_en,group_id,category_id,"
            "meta_group_id,tech_level,volume,packaged_volume,portion_size,base_price,published)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,1)",
            (type_id, name, name_en, group_id, category_id, meta_group_id, tech_level,
             volume, volume, 1, 0.0))

    def add_price(self, type_id, buy, sell, average=0, adjusted=0):
        self.store.put_prices([(type_id, adjusted or sell * 0.9, average or (buy + sell) / 2)])
        self.store.put_market_stats([(type_id, 10000002, buy, sell, 1000, 1000, "test")])


class NPCDataTests(LPBase):
    def test_ensure_npc_data_from_zip_and_filters(self):
        path = self.write_npc_zip()
        result = ensure_npc_data(self.store, path, ("zh", "en"))
        self.assertEqual(result["npc_corporations"], 4)
        self.assertEqual(result["npc_factions"], 2)
        self.assertEqual(ensure_npc_data(self.store, path)["cached"], True)
        service = LPStoreService(self.store, FakeESI(), self.config)
        all_corps = service.corporations()
        self.assertEqual({r["corporation_id"] for r in all_corps}, {1000035, 1000127})
        self.assertEqual({r["name"] for r in all_corps}, {"加达里海军", "古斯塔斯集团"})
        self.assertEqual(service.corporations(faction_id=500001)[0]["name"], "加达里海军")
        self.assertEqual(service.corporations(query="Caldari")[0]["corporation_id"], 1000035)
        self.assertEqual(service.corporations(query="加达里")[0]["corporation_id"], 1000035)
        self.assertEqual(service.corp_by_id(1000127)["faction_name"], "古斯塔斯海盗")

    def test_refresh_offers_and_cache(self):
        path = self.write_npc_zip()
        ensure_npc_data(self.store, path)
        esi = FakeESI()
        esi.offers[1000035] = [
            {"offer_id": 1, "type_id": 1000, "quantity": 10, "lp_cost": 1000,
             "isk_cost": 5000, "ak_cost": 0,
             "required_items": [{"type_id": 1001, "quantity": 2}]},
            {"offer_id": 2, "type_id": 2000, "quantity": 5, "lp_cost": 300,
             "isk_cost": 0, "ak_cost": 0, "required_items": []},
        ]
        service = LPStoreService(self.store, esi, self.config)
        count = service.refresh_offers(1000035)
        self.assertEqual(count, 2)
        self.assertEqual(esi.paths, ["/loyalty/stores/1000035/offers/"])
        self.assertEqual(esi.forces, [True])
        offers = service.load_offers(1000035)
        self.assertEqual(len(offers), 2)
        by_id = {o["offer_id"]: o for o in offers}
        self.assertEqual(by_id[1]["required_items"],
                         [{"type_id": 1001, "quantity": 2}])
        self.assertEqual(by_id[1]["quantity"], 10)
        state = service.cached_state(1000035)
        self.assertEqual(state["offer_count"], 2)
        self.assertGreater(state["fetched_at"], 0)
        self.assertIsNone(state["error"])
        # 再次调用 force=False 时保留旧报价；没有 offers 的军团也能记录 0 条缓存
        service.refresh_offers(1000035, force=False)
        self.assertEqual(esi.forces[-1], False)
        service.refresh_offers(1000127)
        self.assertEqual(service.load_offers(1000127), [])
        self.assertEqual(service.cached_state(1000127)["offer_count"], 0)


class LPEvaluatorTests(LPBase):
    def setUp(self):
        super().setUp()
        self.add_type(1000, "测试物品", "Test Item", 4)
        self.add_type(1001, "测试需求物品", "Test Required", 4)
        self.add_type(2000, "测试蓝图", "Test Blueprint", 9, group_id=105)
        self.add_type(2001, "测试产品", "Test Product", 6)
        self.add_type(2002, "测试材料", "Test Material", 4)
        self.store.insert_blueprint_activities([(2000, "manufacturing", 3600, 10)])
        self.store.insert_activity_materials([(2000, "manufacturing", 2002, 10)])
        self.store.insert_activity_products([(2000, "manufacturing", 2001, 1, None)])
        self.add_price(1000, 90, 100)
        self.add_price(1001, 10, 12)
        self.add_price(2001, 900, 1000)
        self.add_price(2002, 10, 12)
        self.evaluator = LPEvaluator(self.store, self.market, self.config)

    def test_normal_offer_with_requirement_and_fees(self):
        offers = [{
            "corporation_id": 1000035, "offer_id": 1, "type_id": 1000,
            "quantity": 10, "lp_cost": 1000, "isk_cost": 5000, "ak_cost": 0,
            "required_items": [{"type_id": 1001, "quantity": 2}],
        }]
        rows = self.evaluator.evaluate(offers)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["kind"], "物品")
        self.assertEqual(row["quantity_label"], "10 件")
        self.assertAlmostEqual(row["income"], 10 * 100 * (1 - 0.025))
        self.assertAlmostEqual(row["required_cost"], 2 * 10 * 1.01)
        self.assertAlmostEqual(row["profit"], row["income"] - row["required_cost"] - 5000)
        self.assertAlmostEqual(row["profit_per_lp"], row["profit"] / 1000)
        self.assertEqual(row["required_items"][0]["name"], "测试需求物品")
        self.assertEqual(row["missing_prices"], [])

    def test_blueprint_offer_uses_product_value_and_material_cost(self):
        offers = [{
            "corporation_id": 1000035, "offer_id": 2, "type_id": 2000,
            "quantity": 5, "lp_cost": 1000, "isk_cost": 0, "ak_cost": 0,
            "required_items": [],
        }]
        rows = self.evaluator.evaluate(offers)
        row = rows[0]
        self.assertEqual(row["kind"], "蓝图")
        self.assertEqual(row["quantity_label"], "5 流程")
        self.assertAlmostEqual(row["income"], 5 * 1000 * (1 - 0.025))
        self.assertAlmostEqual(row["manufacturing_cost"], 5 * 10 * 10 * 1.01)
        self.assertAlmostEqual(row["profit"], row["income"] - row["manufacturing_cost"])
        self.assertAlmostEqual(row["profit_per_lp"], row["profit"] / 1000)
        self.assertEqual(row["bp_products"][0]["quantity"], 5)
        self.assertEqual(row["bp_materials"][0]["quantity"], 50)
        self.assertEqual(row["required_items"], [])

    def test_mode_switch_and_no_lp_or_ak(self):
        offers = [
            {"corporation_id": 1, "offer_id": 1, "type_id": 1000, "quantity": 1,
             "lp_cost": 0, "isk_cost": 0, "ak_cost": 0, "required_items": []},
            {"corporation_id": 1, "offer_id": 2, "type_id": 1000, "quantity": 1,
             "lp_cost": 100, "isk_cost": 0, "ak_cost": 5, "required_items": []},
            {"corporation_id": 1, "offer_id": 3, "type_id": 1000, "quantity": 1,
             "lp_cost": 100, "isk_cost": 0, "ak_cost": 0, "required_items": []},
        ]
        rows = self.evaluator.evaluate(offers, output_mode="buy", required_mode="sell")
        by_id = {r["offer_id"]: r for r in rows}
        self.assertAlmostEqual(by_id[1]["income"], 90.0)  # 买单价格，无卖出税费
        self.assertIsNone(by_id[1]["profit_per_lp"])
        self.assertIsNone(by_id[2]["profit_per_lp"])
        self.assertAlmostEqual(by_id[3]["profit_per_lp"], by_id[3]["profit"] / 100)
        # 有有效 ISK/LP 的报价排在前面
        self.assertEqual(rows[0]["offer_id"], 3)

    def test_blueprint_without_recipe_falls_back_to_blueprint_market_price(self):
        self.add_type(3000, "无配方蓝图", "No Recipe Blueprint", 9)
        self.add_price(3000, 500, 600)
        offers = [{"corporation_id": 1, "offer_id": 4, "type_id": 3000,
                   "quantity": 2, "lp_cost": 100, "isk_cost": 0, "ak_cost": 0,
                   "required_items": []}]
        row = self.evaluator.evaluate(offers)[0]
        self.assertEqual(row["kind"], "蓝图(无配方)")
        self.assertAlmostEqual(row["income"], 2 * 600 * (1 - 0.025))
        self.assertIn("没有制造配方", row["valuation_note"])

    def test_sorting_puts_valid_isk_per_lp_first(self):
        offers = [
            {"corporation_id": 1, "offer_id": 1, "type_id": 1000, "quantity": 1,
             "lp_cost": 100, "isk_cost": 1000000, "ak_cost": 0, "required_items": []},
            {"corporation_id": 1, "offer_id": 2, "type_id": 1000, "quantity": 10,
             "lp_cost": 100, "isk_cost": 0, "ak_cost": 0, "required_items": []},
        ]
        rows = self.evaluator.evaluate(offers)
        self.assertEqual(rows[0]["offer_id"], 2)
        self.assertGreater(rows[0]["profit_per_lp"], rows[1]["profit_per_lp"])


if __name__ == "__main__":
    unittest.main()
