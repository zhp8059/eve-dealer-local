"""人物档案窗口：技能、植入体、声望与中介费估算。"""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk, messagebox

from app import config as cfgmod
from app import utils
from app.dealer import profiles as profile_service

from .base import DealerWindow


class CharacterProfileWindow(DealerWindow):
    SLOT_LABELS = {
        "science": "科学植入体（槽 6，RR 研究时间）",
        "manufacturing": "制造植入体（槽 7，MY 材料研究）",
        "utility": "槽位 8（SC 科学 / BX 工业 / RX 精炼）",
    }

    def __init__(self, parent, core, config: dict, initial_character_id=None):
        super().__init__(parent, core, config, "人物档案 · EVE终极商人助手",
                         initial_character_id=initial_character_id, geometry="1280x840")
        self._characters = []
        self._char_by_label = {}
        self._char_by_id = {}
        self._character_id = None
        self._profile = profile_service.normalize_profile(profile_service.default_profile())
        self._esi_levels = {}
        self._esi_loaded = False
        self._esi_source = ""
        self._esi_attempted = set()
        self._loading = True
        self._busy_buttons = []
        self._after_id = None
        self._implants = {}
        self._build_ui()
        self._after_id = self.after(150, self._initial_load)

    # ------------------------------------------------------------------
    # 界面
    # ------------------------------------------------------------------
    def _build_ui(self):
        self.add_status_bar(self)
        top = ttk.Frame(self, padding=(8, 6, 8, 2))
        top.pack(fill="x")
        ttk.Label(top, text="角色").pack(side="left")
        self.character_var = tk.StringVar()
        self.character_box = ttk.Combobox(
            top, textvariable=self.character_var, state="readonly", width=32)
        self.character_box.pack(side="left", padx=(4, 10))
        self.character_box.bind("<<ComboboxSelected>>", self._on_character_selected)
        self.char_info_var = tk.StringVar(value="")
        ttk.Label(top, textvariable=self.char_info_var, foreground="#555"
                  ).pack(side="left", padx=(0, 10))
        self.esi_state_var = tk.StringVar(value="ESI 技能：未读取")
        ttk.Label(top, textvariable=self.esi_state_var, foreground="#555"
                  ).pack(side="left")

        actions = ttk.Frame(self, padding=(8, 0, 8, 2))
        actions.pack(fill="x")
        self.refresh_esi_btn = ttk.Button(
            actions, text="刷新 ESI 技能", command=self._refresh_esi_clicked)
        self.refresh_esi_btn.pack(side="left")
        self.save_btn = ttk.Button(actions, text="保存档案", command=self._manual_save)
        self.save_btn.pack(side="left", padx=(4, 0))
        self.apply_btn = ttk.Button(
            actions, text="应用到当前设置", command=self._apply_to_settings)
        self.apply_btn.pack(side="left", padx=(4, 0))
        ttk.Label(actions, text="技能覆盖会影响行业/研究时间；应用会把技能、精炼、"
                                "行星指挥中心和 Jita 中介费写入 config.json。",
                  foreground="#777").pack(side="left", padx=(12, 0))
        self._busy_buttons = [self.refresh_esi_btn, self.save_btn, self.apply_btn]

        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        self._build_skills_tab()
        self._build_meta_tab()

    def _build_skills_tab(self):
        tab = ttk.Frame(self.notebook)
        self.skills_tab = tab
        self.notebook.add(tab, text="技能")

        row1 = ttk.Frame(tab, padding=(4, 4, 4, 2))
        row1.pack(fill="x")
        self.auto_skills_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row1, text="使用 ESI 技能（未手动覆盖的技能取 ESI 等级；关闭后只用手动等级）",
            variable=self.auto_skills_var, command=self._on_auto_toggled
        ).pack(side="left")
        ttk.Label(row1, text="搜索").pack(side="left", padx=(12, 0))
        self.skill_search_var = tk.StringVar()
        search = ttk.Entry(row1, textvariable=self.skill_search_var, width=20)
        search.pack(side="left", padx=(3, 8))
        search.bind("<Return>", lambda _e: self._refresh_skill_table())
        search.bind("<KeyRelease>", lambda _e: self._refresh_skill_table())
        self.only_trained_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            row1, text="只显示已训练/有手动等级的技能",
            variable=self.only_trained_var, command=self._refresh_skill_table
        ).pack(side="left")

        row2 = ttk.Frame(tab, padding=(4, 2, 4, 2))
        row2.pack(fill="x")
        ttk.Label(row2, text="手动等级").pack(side="left")
        self.level_var = tk.StringVar(value="5")
        ttk.Combobox(row2, textvariable=self.level_var, state="readonly", width=3,
                     values=("0", "1", "2", "3", "4", "5")).pack(side="left", padx=(3, 6))
        ttk.Button(row2, text="设置所选", command=self._set_selected_level).pack(side="left")
        ttk.Button(row2, text="清除所选覆盖",
                   command=self._clear_selected_levels).pack(side="left", padx=(4, 0))
        ttk.Button(row2, text="清除全部手动覆盖",
                   command=self._clear_all_levels).pack(side="left", padx=(4, 0))
        self.skill_summary_var = tk.StringVar(value="")
        ttk.Label(row2, textvariable=self.skill_summary_var, foreground="#666"
                  ).pack(side="left", padx=(12, 0))

        self.progress_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self.progress_var, foreground="#555",
                  wraplength=1200, justify="left").pack(anchor="w", padx=6, pady=(0, 2))

        columns = [
            ("group", "技能组", 110, "w"),
            ("name", "技能", 220, "w"),
            ("esi", "ESI", 60, "center"),
            ("manual", "手动", 60, "center"),
            ("effective", "生效", 60, "center"),
        ]
        container, self.skill_tree = self.make_tree(tab, columns, height=22)
        container.pack(fill="both", expand=True, padx=4, pady=(0, 4))
        self.skill_tree.configure(selectmode="extended")

    def _build_meta_tab(self):
        tab = ttk.Frame(self.notebook)
        self.meta_tab = tab
        self.notebook.add(tab, text="植入体与声望")
        info = ttk.Label(
            tab, wraplength=1220, justify="left", foreground="#555",
            text="技能和植入体是人物档案的一部分。当前版本会在行业中读取技能覆盖；"
                 "精炼/行星/商品分析的技能和税费写入 config 后，需要重新打开或重新读取对应窗口。"
        )
        info.pack(anchor="w", padx=8, pady=(8, 4))

        implant_box = ttk.LabelFrame(tab, text="商业植入体", padding=(8, 4))
        implant_box.pack(fill="x", padx=8, pady=(2, 6))
        for slot in ("science", "manufacturing", "utility"):
            row = ttk.Frame(implant_box)
            row.pack(fill="x", pady=2)
            ttk.Label(row, text=self.SLOT_LABELS[slot], width=40).pack(side="left")
            var = tk.StringVar()
            labels = [profile_service.IMPLANT_LABELS.get(code, code or "无植入体")
                      for code in profile_service.IMPLANT_OPTIONS[slot]]
            box = ttk.Combobox(row, textvariable=var, values=labels,
                               state="readonly", width=34)
            box.pack(side="left", padx=(4, 0))
            box.bind("<<ComboboxSelected>>", self._on_implant_changed)
            self._implants[slot] = (var, box)
        ttk.Label(
            implant_box, foreground="#777", wraplength=1200, justify="left",
            text="槽位 6 的 RR 用于研究时间；槽位 7 的 MY 用于材料研究；槽位 8 的 RX 用于精炼。"
                 "槽位 8 的 SC/BX 也会保存到档案，但当前版本还没有把 SC/BX 接入工业/科研模拟。"
                 "研究模拟窗口里的 ME/TE 植入体在选择“应用到当前设置”时会同步更新。"
        ).pack(anchor="w", pady=(4, 0))

        standings_box = ttk.LabelFrame(tab, text="声望与 Jita 中介费", padding=(8, 4))
        standings_box.pack(fill="x", padx=8, pady=(2, 6))
        row = ttk.Frame(standings_box)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text="加达里合众国声望（关系学加成前）").pack(side="left")
        self.state_var = tk.StringVar()
        state_entry = ttk.Entry(row, textvariable=self.state_var, width=8)
        state_entry.pack(side="left", padx=(4, 16))
        ttk.Label(row, text="加达里海军声望（关系学加成前）").pack(side="left")
        self.navy_var = tk.StringVar()
        navy_entry = ttk.Entry(row, textvariable=self.navy_var, width=8)
        navy_entry.pack(side="left", padx=(4, 0))
        for entry in (state_entry, navy_entry):
            entry.bind("<KeyRelease>", lambda _e: self._update_broker_preview())
            entry.bind("<FocusOut>", lambda _e: self._apply_standings_quietly())
            entry.bind("<Return>", lambda _e: self._apply_standings_quietly())

        self.broker_preview_var = tk.StringVar(value="")
        ttk.Label(standings_box, textvariable=self.broker_preview_var,
                  foreground="#444").pack(anchor="w", pady=(2, 0))
        ttk.Label(
            standings_box, foreground="#777", wraplength=1200, justify="left",
            text="中介费估算公式（原版口径）：3% - 0.3% × 经纪人关系学等级 - 0.03% × "
                 "加达里合众国声望 - 0.02% × 加达里海军声望。声望值请填游戏里“关系学”加成前"
                 "的数值；实际挂单中介费以游戏显示为准。"
        ).pack(anchor="w", pady=(4, 0))

        ttk.Label(
            tab, foreground="#777", wraplength=1220, justify="left",
            text="应用到设置会写入：行业理论/高级工业理论/反应理论、提炼学/提炼效率/"
                 "碎铁处理、一个用于所有矿种的“矿石专精”最高等级、精炼植入体、"
                 "行星指挥中心升级理论、Jita 中介费（市场/LP/行星窗口共用的中介费字段）。"
                 "声望还会写入精炼 NPC 站声望字段，但不会自动勾选“启用 NPC 站声望修正”。"
        ).pack(anchor="w", padx=8, pady=(4, 8))

    # ------------------------------------------------------------------
    # 初始化与角色切换
    # ------------------------------------------------------------------
    def _initial_load(self):
        rows = []
        try:
            rows = self.store.public_characters() or []
        except Exception as exc:
            messagebox.showerror("人物档案", "读取角色列表失败：%s" % exc, parent=self)
            return
        self._characters = rows
        self._char_by_label = {}
        self._char_by_id = {}
        labels = []
        for row in rows:
            cid = int(row.get("character_id") or 0)
            if not cid:
                continue
            label = str(row.get("name") or cid)
            corp = row.get("corporation_name")
            if corp:
                label += "（%s）" % corp
            if label in self._char_by_label:
                label += " #%s" % cid
            self._char_by_label[label] = row
            self._char_by_id[cid] = row
            labels.append(label)
        self.character_box.configure(values=labels)
        if not labels:
            self._loading = False
            self.character_var.set("（未登录）")
            self.char_info_var.set("还没有登录角色。请先在主界面登录 EVE。")
            self.set_status("没有可用角色；人物档案仍可查看，但需要先登录。")
            self.skill_summary_var.set("暂无角色")
            self.broker_preview_var.set("")
            return

        # 优先使用主界面当前角色；没有则使用数据库中的活动角色。
        preferred = self.initial_character_id
        try:
            preferred = int(preferred) if preferred else None
        except (TypeError, ValueError):
            preferred = None
        if not preferred or int(preferred) not in self._char_by_id:
            main = getattr(self.core, "_main_window", None)
            current_fn = getattr(main, "current_character_id", None)
            if callable(current_fn):
                try:
                    preferred = current_fn()
                except Exception:
                    preferred = None
        if preferred and preferred not in self._char_by_id:
            preferred = None
        if not preferred:
            active = next((r for r in rows if r.get("is_active")), None)
            preferred = int(active.get("character_id")) if active else int(rows[0]["character_id"])
        label = next((lbl for lbl, row in self._char_by_label.items()
                      if int(row.get("character_id")) == int(preferred)), labels[0])
        self._loading = True
        self.character_var.set(label)
        self._loading = False
        self._load_character(int(preferred))

    def _on_character_selected(self, _event=None):
        if self._loading:
            return
        if self._character_id:
            # 切换前尽量保存当前档案，避免丢失技能/植入体改动。
            self._save_profile(strict=False, show_status=False)
        row = self._char_by_label.get(self.character_var.get())
        if not row:
            return
        self._load_character(int(row["character_id"]))

    def _load_character(self, character_id):
        character_id = int(character_id)
        row = self._char_by_id.get(character_id) or {}
        self._character_id = character_id
        self._profile = profile_service.normalize_profile(
            self.store.character_profile(character_id))
        self._loading = True
        self.auto_skills_var.set(bool(self._profile["auto_skills"]))
        for slot, (var, _box) in self._implants.items():
            code = self._profile["implants"].get(slot) or ""
            var.set(profile_service.IMPLANT_LABELS.get(code, code or "无植入体"))
        standings = self._profile["standings"]
        self.state_var.set("%.2f" % utils.num(standings.get("caldari_state")))
        self.navy_var.set("%.2f" % utils.num(standings.get("caldari_navy")))
        self._loading = False

        cache = self.store.kv_get("skills:%s" % character_id) or {}
        levels = cache.get("levels") or {}
        if levels:
            self._esi_levels = {}
            for key, value in levels.items():
                try:
                    self._esi_levels[int(key)] = utils.clamp(utils.num(value), 0.0, 5.0)
                except (TypeError, ValueError):
                    continue
            self._esi_loaded = True
            self._esi_source = "缓存"
        else:
            self._esi_levels = {}
            self._esi_loaded = False
            self._esi_source = ""

        name = row.get("name") or character_id
        corp = row.get("corporation_name") or "-"
        active = "当前角色" if row.get("is_active") else "非当前角色"
        self.char_info_var.set("%s ｜ %s ｜ %s" % (name, corp, active))
        self._update_esi_label()
        self._refresh_skill_table()
        self._update_broker_preview()
        self.set_status("已载入 %s 的人物档案。" % name)
        if not self._esi_loaded and character_id not in self._esi_attempted:
            self._esi_attempted.add(character_id)
            self.after(80, lambda cid=character_id: self._fetch_esi_skills(auto=True, cid=cid))

    def _update_esi_label(self):
        if self._esi_loaded:
            self.esi_state_var.set("ESI 技能：已读取（%s）" % (self._esi_source or "-"))
        else:
            self.esi_state_var.set("ESI 技能：未读取")

    # ------------------------------------------------------------------
    # 技能表
    # ------------------------------------------------------------------
    def _refresh_skill_table(self):
        tree = self.skill_tree
        if not self._character_id:
            tree.delete(*tree.get_children())
            self.skill_summary_var.set("暂无角色")
            self.progress_var.set("")
            return
        selected = set(tree.selection())
        query = self.skill_search_var.get().strip()
        only = bool(self.only_trained_var.get())
        rows = profile_service.skill_table(
            self.store, self._profile, self._esi_levels, query=query,
            only_trained=only)
        tree.delete(*tree.get_children())
        for row in rows:
            esi = _fmt_level(row.get("esi")) if row.get("has_esi") else "—"
            manual = _fmt_level(row.get("manual")) if row.get("manual") is not None else "—"
            effective = _fmt_level(row.get("effective"))
            iid = str(row["type_id"])
            tree.insert("", "end", iid=iid, values=(
                row.get("group_name") or "", row.get("name") or "",
                esi, manual, effective))
        for iid in selected:
            if tree.exists(iid):
                tree.selection_add(iid)

        all_count = len(profile_service.skill_rows(self.store))
        manual_count = len(self._profile["skills"])
        self.skill_summary_var.set(
            "显示 %d / 共 %d 个商业相关技能 ｜ 手动覆盖 %d 项 ｜ %s"
            % (len(rows), all_count, manual_count,
               "自动采用 ESI" if self._profile["auto_skills"] else "只用手动等级"))
        progress = profile_service.group_progress(
            self.store, self._profile, self._esi_levels)
        if progress:
            self.progress_var.set(
                "技能成长（各组平均等级）：" + " ｜ ".join(
                    "%s %.0f%%" % (p["name"], p["percent"]) for p in progress))
        else:
            self.progress_var.set("")

    def _selected_skill_ids(self):
        out = []
        for iid in self.skill_tree.selection():
            try:
                out.append(int(iid))
            except (TypeError, ValueError):
                pass
        return out

    def _set_selected_level(self):
        ids = self._selected_skill_ids()
        if not ids:
            self.set_status("请先在技能表里选择一个或多个技能。")
            return
        try:
            level = utils.clamp(float(self.level_var.get()), 0.0, 5.0)
        except Exception:
            self.set_status("手动等级无效。")
            return
        for skill_id in ids:
            self._profile["skills"][skill_id] = level
        self._save_profile(strict=False, show_status=False)
        self._refresh_skill_table()
        self._update_broker_preview()
        self.set_status("已设置 %d 项技能的手动等级为 %g。" % (len(ids), level))

    def _clear_selected_levels(self):
        ids = self._selected_skill_ids()
        if not ids:
            self.set_status("请先选择要清除覆盖的技能。")
            return
        for skill_id in ids:
            self._profile["skills"].pop(skill_id, None)
        self._save_profile(strict=False, show_status=False)
        self._refresh_skill_table()
        self._update_broker_preview()
        self.set_status("已清除 %d 项技能的手动覆盖。" % len(ids))

    def _clear_all_levels(self):
        if not self._profile.get("skills"):
            self.set_status("当前没有手动技能覆盖。")
            return
        if not messagebox.askyesno("清除技能覆盖",
                                   "清除该角色的全部手动技能等级覆盖？", parent=self):
            return
        self._profile["skills"] = {}
        self._save_profile(strict=False, show_status=False)
        self._refresh_skill_table()
        self._update_broker_preview()
        self.set_status("已清除全部手动技能覆盖。")

    def _on_auto_toggled(self):
        if self._loading:
            return
        self._profile["auto_skills"] = bool(self.auto_skills_var.get())
        self._save_profile(strict=False, show_status=False)
        self._refresh_skill_table()
        self._update_broker_preview()
        self.set_status("技能模式：%s" % (
            "自动采用 ESI + 手动覆盖" if self._profile["auto_skills"]
            else "只用手动等级"))

    # ------------------------------------------------------------------
    # 植入体 / 声望
    # ------------------------------------------------------------------
    def _read_implants_from_ui(self):
        out = {}
        for slot, (var, _box) in self._implants.items():
            label = var.get()
            code = ""
            for candidate in profile_service.IMPLANT_OPTIONS[slot]:
                if profile_service.IMPLANT_LABELS.get(candidate, candidate or "无植入体") == label:
                    code = candidate
                    break
            out[slot] = code
        return out

    def _on_implant_changed(self, _event=None):
        if self._loading:
            return
        self._profile["implants"] = self._read_implants_from_ui()
        self._save_profile(strict=False, show_status=False)
        self._update_broker_preview()
        self.set_status("植入体已记录到人物档案。")

    def _read_standings(self, strict=True):
        standing = {}
        for label, var, key in (
            ("加达里合众国声望", self.state_var, "caldari_state"),
            ("加达里海军声望", self.navy_var, "caldari_navy"),
        ):
            text = str(var.get()).strip().replace(",", "")
            if not text:
                value = 0.0
            else:
                try:
                    value = float(text)
                except Exception:
                    if strict:
                        raise ValueError("%s必须是数字。" % label)
                    value = utils.num(self._profile["standings"].get(key))
            standing[key] = utils.clamp(value, -10.0, 10.0)
        return standing

    def _apply_standings_quietly(self):
        if self._loading or not self._character_id:
            return
        try:
            standing = self._read_standings(strict=True)
        except ValueError as exc:
            self.set_status(str(exc))
            return
        self._profile["standings"] = standing
        self._save_profile(strict=False, show_status=False)
        self._update_broker_preview()

    def _update_broker_preview(self):
        if not self._character_id:
            self.broker_preview_var.set("")
            return
        try:
            standings = self._read_standings(strict=False)
        except Exception:
            standings = self._profile["standings"]
        skills = profile_service.effective_skills(self._profile, self._esi_levels)
        fee = profile_service.broker_fee_percent(skills, standings)
        level = utils.num(skills.get(profile_service.SKILL_BROKER_RELATIONS)
                          if profile_service.SKILL_BROKER_RELATIONS in skills
                          else skills.get(str(profile_service.SKILL_BROKER_RELATIONS)))
        self.broker_preview_var.set(
            "预计 Jita NPC 站挂单中介费：%.3f%%　（经纪人关系学 %g 级，"
            "合众国 %+.2f，海军 %+.2f）"
            % (fee, level, utils.num(standings.get("caldari_state")),
               utils.num(standings.get("caldari_navy"))))

    # ------------------------------------------------------------------
    # 保存 / 应用
    # ------------------------------------------------------------------
    def _save_profile(self, strict=True, show_status=True):
        if not self._character_id:
            return False
        standings = self._read_standings(strict=strict)
        profile = {
            "character_id": self._character_id,
            "auto_skills": bool(self.auto_skills_var.get()),
            "skills": dict(self._profile.get("skills") or {}),
            "standings": standings,
            "implants": self._read_implants_from_ui(),
        }
        self._profile = profile_service.normalize_profile(profile)
        self.store.put_character_profile(self._character_id, self._profile)
        if show_status:
            self.set_status("人物档案已保存。")
        return True

    def _manual_save(self):
        try:
            if self._save_profile(strict=True, show_status=True):
                self._refresh_skill_table()
                self._update_broker_preview()
        except Exception as exc:
            messagebox.showerror("保存人物档案失败", str(exc), parent=self)

    def _apply_to_settings(self):
        if not self._character_id:
            self.set_status("请先选择一个角色。")
            return
        active = self.store.active_character()
        active_id = int(active["character_id"]) if active else None
        if active_id and active_id != self._character_id:
            if not messagebox.askyesno(
                    "不是当前角色",
                    "你正在把非当前角色的档案写入全局设置。\n"
                    "行业/研究技能覆盖仍由主界面顶部选中的当前角色决定；"
                    "精炼、行星和商品分析等会采用本次写入的数值。\n\n"
                    "建议先在主界面把角色切换到该人物，或直接继续应用。是否继续？",
                    parent=self):
                return
        try:
            if not self._save_profile(strict=True, show_status=False):
                return
        except Exception as exc:
            messagebox.showerror("保存人物档案失败", str(exc), parent=self)
            return
        if self.auto_skills_var.get() and not self._esi_loaded:
            if not messagebox.askyesno(
                    "ESI 技能尚未读取",
                    "当前为“自动采用 ESI”模式，但还没有读取 ESI 技能。"
                    "继续应用会把未手动覆盖的技能按 0 级计算。\n\n是否仍然应用？",
                    parent=self):
                return
        try:
            updates = profile_service.apply_to_config(self._profile, self._esi_levels)
            self.config.update(updates)
            cfgmod.save_config(self.config)
        except Exception as exc:
            messagebox.showerror("应用人物档案失败", str(exc), parent=self)
            return
        self._sync_parent_research_implants()
        self._refresh_skill_table()
        self._update_broker_preview()
        self.set_status("人物档案已应用到当前计算设置。")
        lines = [
            "已写入 config.json：",
            "工业 %g / 高级工业 %g / 反应 %g" % (
                updates.get("industry_skill_level", 0),
                updates.get("advanced_industry_level", 0),
                updates.get("reaction_skill_level", 0)),
            "精炼 %g / 效率 %g / 碎铁 %g / 矿石专精 %g；植入体 %s" % (
                updates.get("refining_reprocessing_level", 0),
                updates.get("refining_efficiency_level", 0),
                updates.get("refining_scrapmetal_level", 0),
                updates.get("refining_ore_level", 0),
                updates.get("refining_implant")),
            "行星指挥中心升级理论 %s" % updates.get("planet_cc_skill"),
            "Jita 中介费 %.3f%%（市场/LP/行星窗口共用字段）" % (
                utils.num(updates.get("market_broker_fee")) * 100.0),
            "",
            "已打开的模块窗口需要重新打开或重新读取后才会使用新设置。",
            "SC/BX 植入体已记录在人物档案中，但当前版本的工业/科研计算还没有接入；"
            "RR/MY 如主窗口存在研究会同步到研究模拟下拉框。",
        ]
        messagebox.showinfo("已应用人物档案", "\n".join(lines), parent=self)

    def _sync_parent_research_implants(self):
        """如果父窗口是主界面，把 RR/MY 同步到研究模拟的当前选择。"""
        parent = getattr(self.core, "_main_window", None) or self.parent
        if parent is None:
            return
        mappings = (
            ("science", "_res_te_implants", "res_te_implant"),
            ("manufacturing", "_res_me_implants", "res_me_implant"),
        )
        for slot, mapping_attr, var_attr in mappings:
            code = (self._profile.get("implants") or {}).get(slot) or ""
            type_id = profile_service.implant_type_id(code)
            mapping = getattr(parent, mapping_attr, None)
            var = getattr(parent, var_attr, None)
            if not isinstance(mapping, dict) or var is None:
                continue
            label = None
            target = type_id if type_id else None
            for text, candidate in mapping.items():
                if candidate == target:
                    label = text
                    break
            if label:
                try:
                    var.set(label)
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # ESI
    # ------------------------------------------------------------------
    def _refresh_esi_clicked(self):
        self._refresh_esi_skills(auto=False)

    def _fetch_esi_skills(self, auto=False, cid=None):
        cid = int(cid or self._character_id or 0)
        if not cid:
            return
        if auto and getattr(self, "_worker", False):
            return
        if self.data is None:
            self.set_status("当前没有 ESI 数据对象。")
            return
        name = (self._char_by_id.get(cid) or {}).get("name") or cid

        def work():
            return self.data.character_skills(cid)

        def done(result):
            if not isinstance(result, dict) or not result.get("ok"):
                msg = (result or {}).get("message") if isinstance(result, dict) else ""
                self.set_status("读取 ESI 技能失败：%s" % (msg or "未知错误"))
                if not auto:
                    messagebox.showwarning("读取 ESI 技能失败", msg or "未知错误", parent=self)
                return
            levels = result.get("levels") or {}
            self.store.kv_set("skills:%s" % cid,
                              {"levels": levels, "_at": utils.now()})
            if cid != self._character_id:
                return
            self._esi_levels = {}
            for key, value in levels.items():
                try:
                    self._esi_levels[int(key)] = utils.clamp(utils.num(value), 0.0, 5.0)
                except (TypeError, ValueError):
                    continue
            self._esi_loaded = True
            self._esi_source = "ESI"
            self._update_esi_label()
            self._refresh_skill_table()
            self._update_broker_preview()
            self.set_status("已读取 %s 的 ESI 技能。" % name)

        def failed(exc):
            self.set_status("读取 ESI 技能失败：%s" % str(exc)[:120])
            if not auto:
                messagebox.showwarning("读取 ESI 技能失败", str(exc), parent=self)

        self.run_async("正在读取 %s 的 ESI 技能…" % name, work, done,
                       on_error=failed, on_busy=self._set_busy)

    def _set_busy(self, busy):
        state = "disabled" if busy else "normal"
        for button in self._busy_buttons:
            try:
                button.configure(state=state)
            except Exception:
                pass

    def close(self):
        try:
            self.after_cancel(self._after_id)
        except Exception:
            pass
        if self._character_id:
            try:
                self._save_profile(strict=False, show_status=False)
            except Exception:
                pass
        super().close()


def _fmt_level(value):
    if value is None:
        return "—"
    try:
        number = float(value)
    except Exception:
        return str(value)
    if abs(number - round(number)) < 1e-6:
        return str(int(round(number)))
    return ("%g" % number)
