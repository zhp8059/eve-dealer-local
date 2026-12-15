"""人物档案、技能覆盖与中介费测试。"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import server                                   # noqa: E402
from app.dealer import profiles                          # noqa: E402
from app.store import Store                              # noqa: E402


class FakeSkillData:
    def __init__(self, levels=None):
        self.levels = levels or {}
        self.calls = 0

    def character_skills(self, character_id):
        self.calls += 1
        return {"ok": True, "levels": dict(self.levels), "total_sp": 0}


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eve-profile-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "profile.db"))

    def test_store_profile_defaults_and_roundtrip(self):
        default = self.store.character_profile(123)
        self.assertEqual(default["auto_skills"], True)
        self.assertEqual(default["skills"], {})
        self.assertEqual(default["standings"], {})
        self.assertEqual(default["implants"], {})
        self.store.put_character_profile(123, {
            "auto_skills": False,
            "skills": {3380: 5, "3388": 3},
            "standings": {"caldari_state": 4.5, "caldari_navy": 2.25},
            "implants": {"science": "RR-605", "manufacturing": "MY-705",
                         "utility": "RX-804"},
        })
        row = self.store.character_profile(123)
        self.assertEqual(row["auto_skills"], False)
        self.assertEqual(row["skills"], {"3380": 5, "3388": 3})
        self.assertAlmostEqual(row["standings"]["caldari_state"], 4.5)
        self.assertEqual(row["implants"]["utility"], "RX-804")
        self.assertGreater(row["updated_at"], 0)
        self.store.upsert_character({
            "character_id": 123, "name": "测试角色", "scopes": [],
            "added_at": 1, "last_used": 1, "link_state": "",
        })
        self.store.delete_character(123)
        self.assertEqual(self.store.character_profile(123)["skills"], {})

    def test_effective_skills_and_manual_mode(self):
        profile = {
            "auto_skills": True,
            "skills": {3380: 5, "3388": 9},
        }
        out = profiles.effective_skills(profile, {3380: 3, 3388: 2, 45746: 4})
        self.assertEqual(out[3380], 5.0)
        self.assertEqual(out[3388], 5.0)  # 手动覆盖被限制到 5
        self.assertEqual(out[45746], 4.0)
        out = profiles.effective_skills(
            {"auto_skills": False, "skills": {3380: 4}},
            {3380: 3, 3388: 2})
        self.assertEqual(out, {3380: 4.0})

    def test_broker_fee_formula(self):
        self.assertAlmostEqual(
            profiles.broker_fee_percent({3446: 5},
                                        {"caldari_state": 10, "caldari_navy": 10}),
            1.0)
        self.assertAlmostEqual(profiles.broker_fee_percent({}, {}), 3.0)
        # 技能键也可能是字符串
        self.assertAlmostEqual(
            profiles.broker_fee_percent({"3446": "4"},
                                        {"caldari_state": 5, "caldari_navy": 0}),
            3.0 - 1.2 - 0.15)

    def test_skill_rows_and_group_progress(self):
        self.store.x("INSERT INTO categories(category_id,name,name_en,published)"
                     " VALUES(16,'技能','Skill',1)")
        self.store.x("INSERT INTO groups(group_id,name,name_en,category_id,published)"
                     " VALUES(274,'贸易学','Trade',16,1)")
        for tid, name, name_en in ((3443, "贸易学", "Trade"),
                                   (3446, "经纪人关系学", "Broker Relations")):
            self.store.x(
                "INSERT INTO types(type_id,name,name_en,group_id,category_id,"
                "market_group_id,volume,packaged_volume,portion_size,base_price,published)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,1)",
                (tid, name, name_en, 274, 16, None, 0, 0, 1, 0))
        rows = profiles.skill_rows(self.store, query="经纪")
        self.assertEqual([r["type_id"] for r in rows], [3446])
        rows = profiles.skill_table(
            self.store, {"auto_skills": True, "skills": {3443: 4}},
            {3446: 5})
        by_id = {r["type_id"]: r for r in rows}
        self.assertEqual(by_id[3443]["effective"], 4.0)
        self.assertEqual(by_id[3446]["esi"], 5.0)
        self.assertIsNone(by_id[3446]["manual"])
        progress = profiles.group_progress(
            self.store, {"auto_skills": True, "skills": {3443: 4}}, {3446: 5})
        self.assertEqual(len(progress), 1)
        self.assertEqual(progress[0]["name"], "贸易学")
        self.assertAlmostEqual(progress[0]["avg_level"], 4.5)

    def test_apply_to_config(self):
        profile = {
            "auto_skills": False,
            "skills": {3380: 4, 3388: 3, 45746: 2, 3385: 5, 3389: 4,
                       12196: 3, 2505: 5, 3446: 5, 12195: 5},
            "implants": {"science": "RR-605", "manufacturing": "MY-705",
                         "utility": "RX-804"},
            "standings": {"caldari_state": 10, "caldari_navy": 10},
        }
        updates = profiles.apply_to_config(profile, {})
        self.assertEqual(updates["industry_skill_level"], 4.0)
        self.assertEqual(updates["advanced_industry_level"], 3.0)
        self.assertEqual(updates["reaction_skill_level"], 2.0)
        self.assertEqual(updates["refining_reprocessing_level"], 5.0)
        self.assertEqual(updates["refining_efficiency_level"], 4.0)
        self.assertEqual(updates["refining_scrapmetal_level"], 3.0)
        self.assertEqual(updates["refining_ore_level"], 5.0)
        self.assertEqual(updates["refining_implant"], "RX-804")
        self.assertEqual(updates["planet_cc_skill"], 5)
        self.assertAlmostEqual(updates["market_broker_fee"], 0.01)
        self.assertAlmostEqual(updates["lp_broker_fee"], 0.01)
        self.assertAlmostEqual(updates["planet_broker_fee"], 0.01)
        self.assertEqual(updates["refining_npc_standing"], 10.0)

    def test_server_skill_levels_merges_profile(self):
        fake = FakeSkillData({3380: 3, 3388: 2})
        app = server.App.__new__(server.App)
        app.store = self.store
        app.data = fake
        self.store.put_character_profile(100, {
            "auto_skills": True, "skills": {}, "standings": {}, "implants": {},
        })
        self.assertEqual(app.skill_levels({}, character_id=100),
                         {3380: 3, 3388: 2})
        self.store.put_character_profile(100, {
            "auto_skills": True, "skills": {3380: 5}, "standings": {}, "implants": {},
        })
        self.assertEqual(app.skill_levels({}, character_id=100),
                         {3380: 5, 3388: 2})
        calls = fake.calls
        self.store.put_character_profile(100, {
            "auto_skills": False, "skills": {3388: 4}, "standings": {}, "implants": {},
        })
        self.assertEqual(app.skill_levels({}, character_id=100), {3388: 4})
        self.assertEqual(fake.calls, calls)

    def test_main_character_selection_syncs_active(self):
        from desktop.main import IndustrialApp

        class FakeVar:
            def __init__(self, value=""):
                self.value = value

            def get(self):
                return self.value

            def set(self, value):
                self.value = value

        class FakeBox:
            def __init__(self):
                self.values = []

            def configure(self, **kwargs):
                if "values" in kwargs:
                    self.values = list(kwargs["values"])

        self.store.upsert_character({
            "character_id": 1001, "name": "角色A", "scopes": [],
            "added_at": 1, "last_used": 1, "link_state": "",
        })
        self.store.upsert_character({
            "character_id": 1002, "name": "角色B", "scopes": [],
            "added_at": 1, "last_used": 2, "link_state": "",
        })
        self.store.set_active(1002)
        app = IndustrialApp.__new__(IndustrialApp)
        app.store = self.store
        app.char_var = FakeVar("（未登录）")
        app.char_box = FakeBox()
        app._chars = []
        loaded = []
        app.load_data_views = lambda: loaded.append(True)
        app.load_characters()
        self.assertEqual(app.char_var.get(), "角色B")
        app.char_var.set("角色A")
        app._on_character_selected()
        self.assertEqual(self.store.active_character()["name"], "角色A")
        self.assertTrue(loaded)


if __name__ == "__main__":
    unittest.main()
