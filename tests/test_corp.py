"""军团总监引擎测试（不联网）。"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import utils                                       # noqa: E402
from app import config as cfgmod                           # noqa: E402
from app.dealer import corp                                 # noqa: E402
from app.inventory import IndustryData                      # noqa: E402
from app.store import Store                                 # noqa: E402


class CorpDirectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eve-corp-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "corp.db"))
        self.store.upsert_character({
            "character_id": 1001, "name": "角色A", "corporation_id": 500,
            "corporation_name": "测试军团", "scopes": [],
            "added_at": 1, "last_used": 3, "link_state": "",
        })
        self.store.upsert_character({
            "character_id": 1002, "name": "角色B", "corporation_id": 500,
            "corporation_name": "测试军团", "scopes": [],
            "added_at": 1, "last_used": 1, "link_state": "",
        })
        self.store.upsert_character({
            "character_id": 1003, "name": "无军团", "corporation_id": None,
            "corporation_name": None, "scopes": [],
            "added_at": 1, "last_used": 2, "link_state": "",
        })
        self.store.set_active(1001)

    def test_corporation_options_groups_characters(self):
        options = corp.corporation_options(self.store)
        self.assertEqual(len(options), 1)
        self.assertEqual(options[0]["corporation_id"], 500)
        self.assertEqual(options[0]["name"], "测试军团")
        self.assertEqual([c["character_id"] for c in options[0]["characters"]],
                         [1001, 1002])
        self.assertTrue(options[0]["characters"][0]["is_active"])

    def test_facility_summary(self):
        jobs = [
            {"facility_id": 1, "facility_name": "吉他制造厂", "runs": 10,
             "activity_name": "制造", "status": "active", "status_label": "进行中"},
            {"facility_id": 1, "facility_name": "吉他制造厂", "runs": 3,
             "activity_name": "制造", "status": "paused", "status_label": "暂停"},
            {"facility_id": 2, "facility_name": "某实验室", "runs": 5,
             "activity_name": "研究", "status": "active", "status_label": "进行中"},
        ]
        rows = corp.facility_summary(jobs)
        self.assertEqual(len(rows), 2)
        first = rows[0]
        self.assertEqual(first["facility_name"], "吉他制造厂")
        self.assertEqual(first["jobs"], 2)
        self.assertEqual(first["runs"], 13)
        self.assertIn("制造×2", first["activities"])
        self.assertIn("进行中×1", first["statuses"])
        self.assertIn("暂停×1", first["statuses"])

    def test_overview_counts(self):
        scope = "corp:500"
        self.store.replace_jobs(scope, [{
            "job_id": 1, "status": "active", "activity": "manufacturing",
            "runs": 1, "end_date": "2026-01-01T00:00:00Z",
        }])
        self.store.replace_blueprints(scope, [{
            "item_id": 1, "type_id": 2, "material_efficiency": 10,
            "time_efficiency": 20, "runs": -1, "quantity": 1,
        }])
        self.store.replace_assets(scope, [{
            "item_id": 1, "type_id": 34, "quantity": 1000, "location_id": 1,
        }])
        self.store.put_corp_structures([(
            9001, 500, "测试建筑", 1, 2, "[]", None, "online", None, None,
        )])
        info = corp.corp_overview(self.store, 500)
        self.assertEqual(info["jobs"]["entries"], 1)
        self.assertEqual(info["blueprints"]["entries"], 1)
        self.assertEqual(info["assets"]["entries"], 1)
        self.assertEqual(info["structures"], 1)

    def test_structure_view_uses_online_services_and_fuel_plan(self):
        self.store.x(
            "INSERT INTO types(type_id,name,name_en,group_id,category_id,"
            "market_group_id,volume,packaged_volume,portion_size,base_price,published)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,1)",
            (5000, "测试建筑类型", "Test Structure", 1, 65, None, 0, 0, 1, 0))
        self.store.x(
            "INSERT INTO types(type_id,name,name_en,group_id,category_id,"
            "market_group_id,volume,packaged_volume,portion_size,base_price,published)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,1)",
            (6000, "测试服务", "Test Service", 1, 66, None, 0, 0, 1, 0))
        self.store.insert_solar_systems([(3000, "吉他", "Jita", 0.95, 1, 1)])
        expires = utils.iso_utc(utils.now() + 3600)
        services = [
            {"name": "制造厂", "state": "online", "module_type_id": 6000},
            {"name": "市场", "state": "offline", "module_type_id": 6000},
            {"name": "未知", "state": "online", "module_type_id": 0},
        ]
        self.store.put_corp_structures([(
            9001, 500, "测试建筑", 5000, 3000, utils.jdumps(services),
            expires, "online", None, None,
        )])
        plan = {"fuel_per_day": 240, "cost_total": 240000,
                "fuel_per_hour": 10, "unit_price": 1000,
                "fuel_type_name": "氮燃料块"}
        with mock.patch("app.dealer.corp.industry.fuel_plan",
                        return_value=plan) as fuel_plan:
            result = corp.structure_view(self.store, 500)
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual(row["name"], "测试建筑")
        self.assertEqual(row["type_name"], "测试建筑类型")
        self.assertEqual(row["system_name"], "吉他")
        self.assertEqual(row["online_service_count"], 1)
        self.assertEqual(row["service_count"], 3)
        self.assertEqual(row["fuel_per_day"], 240.0)
        self.assertEqual(row["cost_per_day"], 240000.0)
        self.assertEqual(result["totals"]["fuel_per_day"], 240.0)
        self.assertEqual(result["totals"]["cost_per_day"], 240000.0)
        args, kwargs = fuel_plan.call_args
        self.assertEqual(kwargs["service_type_ids"], [6000])
        self.assertEqual(kwargs["hours"], 24)

    def test_structure_view_no_online_services(self):
        self.store.x(
            "INSERT INTO types(type_id,name,name_en,group_id,category_id,"
            "market_group_id,volume,packaged_volume,portion_size,base_price,published)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,1)",
            (5000, "测试建筑类型", "Test Structure", 1, 65, None, 0, 0, 1, 0))
        self.store.put_corp_structures([(
            9001, 500, "测试建筑", 5000, 0, "[]", None, "online", None, None,
        )])
        result = corp.structure_view(self.store, 500)
        row = result["rows"][0]
        self.assertEqual(row["fuel_per_day"], 0.0)
        self.assertEqual(row["cost_per_day"], 0.0)

    def test_extended_scope_tier_is_optional(self):
        extended = cfgmod.scopes_for_tier("corporation_extended")
        self.assertIn("esi-industry.read_corporation_mining.v1", extended)
        self.assertIn("esi-wallet.read_corporation_wallets.v1", extended)
        self.assertNotIn("esi-industry.read_corporation_mining.v1",
                         cfgmod.ALL_SCOPES)
        self.assertNotIn("esi-wallet.read_corporation_wallets.v1",
                         cfgmod.ALL_SCOPES)

    def test_fetch_corporation_mining_and_wallet(self):
        class FakeESI:
            def __init__(self):
                self.calls = []

            def get_paged(self, path, params=None, **kwargs):
                self.calls.append(("paged", path, kwargs.get("character_id")))
                if path.endswith("/mining/extractions/"):
                    return [{"structure_id": 9001, "moon_id": 40000001,
                             "chunk_arrival_time": "2026-12-17T00:00:00Z"}]
                if path.endswith("/mining/observers/"):
                    return [{"observer_id": 7001, "structure_id": 9001},
                            {"observer_id": 7002, "structure_id": 9001}]
                if path.endswith("/mining/observers/7001/"):
                    return [{"character_id": 1001, "type_id": 34, "quantity": 500}]
                if path.endswith("/mining/observers/7002/"):
                    raise RuntimeError("forbidden")
                if "/wallets/3/journal/" in path:
                    return [{"id": 11, "amount": -100}]
                if "/wallets/3/transactions/" in path:
                    return [{"transaction_id": 12, "type_id": 34}]
                raise AssertionError(path)

            def get_data(self, path, **kwargs):
                self.calls.append(("data", path, kwargs.get("character_id")))
                if path.endswith("/wallets/"):
                    return [{"division": 3, "balance": 12345}]
                raise AssertionError(path)

        esi = FakeESI()
        data = IndustryData(self.store, esi, {})
        mining = data.fetch_corporation_mining(500, 1001)
        self.assertEqual(mining["extractions"], 1)
        self.assertEqual(mining["observers"], 2)
        self.assertEqual(mining["errors"], 1)
        stored = data.corporation_mining(500)
        self.assertEqual(stored["ledger"]["7001"][0]["quantity"], 500)
        self.assertIn("7002", stored["errors"])
        wallet = data.fetch_corporation_wallet(500, 1001, division=3)
        self.assertEqual(wallet["balances"], 1)
        self.assertEqual(wallet["journal"], 1)
        self.assertEqual(wallet["transactions"], 1)
        self.assertEqual(data.corporation_wallet_balances(500)[0]["balance"], 12345)
        self.assertEqual(data.corporation_wallet(500, 3)["journal"][0]["id"], 11)
        self.assertIn(("data", "/corporations/500/wallets/", 1001), esi.calls)


if __name__ == "__main__":
    unittest.main()
