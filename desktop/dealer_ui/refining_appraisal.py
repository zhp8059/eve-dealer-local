"""精炼配矿与物资估价窗口（Tkinter）。

对照原版 EVE_Dealer 的「精炼配矿」和「物资估价」：
- 精炼配矿：普通矿/冰矿/卫星矿筛选、配矿清单、数量调整、矿物需求表、产出与充裕度、
  精炼前后市值、复制配矿清单；
- 物资估价：剪贴板物品清单解析、原物品卖/买估值、可选矿石/其它物品精炼、
  折扣/运费、精炼前后总值与逐行参考。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

from app import config as cfgmod
from app import utils
from app.dealer.appraisal import Appraiser, TypeIndex, parse_item_lines
from app.dealer.pricing import unit_prices
from app.dealer.refining import (
    COMMON_MINERALS,
    FACILITY_PRESETS,
    IMPLANT_LABELS,
    RefiningCalculator,
    settings_from_config,
    settings_to_config,
)

from .base import DealerWindow


ORE_MODES = {
    "普通矿": "ore",
    "冰矿": "ice",
    "卫星矿": "moon",
    "全部小行星": "asteroids",
}


def _fmt_num(value, digits=2):
    try:
        return format(float(value), ",.%df" % digits)
    except Exception:
        return "-"


class RefiningSettingsPanel(ttk.LabelFrame):
    def __init__(self, parent, config: dict, on_applied):
        super().__init__(parent, text="精炼设置（技能 / 植入体 / 设施）", padding=(6, 4))
        self.config = config
        self.on_applied = on_applied
        self.skill_vars = {}
        self._implant_labels = {label: key for key, label in IMPLANT_LABELS}
        self._build()

    def _build(self):
        row1 = ttk.Frame(self)
        row1.pack(fill="x")
        ttk.Label(row1, text="设施基础产率").pack(side="left")
        self.preset_var = tk.StringVar()
        self.preset_box = ttk.Combobox(
            row1, textvariable=self.preset_var, width=39, state="readonly",
            values=[label for label, _value in FACILITY_PRESETS] + ["自定义"])
        self.preset_box.pack(side="left", padx=(4, 4))
        self.preset_box.bind("<<ComboboxSelected>>", self._on_preset)
        self.facility_var = tk.StringVar()
        ttk.Entry(row1, textvariable=self.facility_var, width=7).pack(side="left")
        ttk.Label(row1, text="%").pack(side="left", padx=(2, 10))
        for key, label in (("reprocessing", "提炼学"),
                           ("efficiency", "提炼效率"),
                           ("ore_skill", "矿石专精"),
                           ("scrapmetal", "碎铁处理")):
            ttk.Label(row1, text=label).pack(side="left")
            var = tk.StringVar()
            self.skill_vars[key] = var
            ttk.Spinbox(row1, from_=0, to=5, width=4, textvariable=var
                        ).pack(side="left", padx=(3, 9))

        row2 = ttk.Frame(self)
        row2.pack(fill="x", pady=(4, 0))
        ttk.Label(row2, text="植入体").pack(side="left")
        self.implant_var = tk.StringVar()
        self.implant_box = ttk.Combobox(
            row2, textvariable=self.implant_var, state="readonly", width=17,
            values=[label for _key, label in IMPLANT_LABELS])
        self.implant_box.pack(side="left", padx=(4, 12))
        self.npc_use_var = tk.BooleanVar()
        ttk.Checkbutton(row2, text="NPC站声望修正", variable=self.npc_use_var
                        ).pack(side="left")
        ttk.Label(row2, text="声望").pack(side="left", padx=(6, 0))
        self.npc_standing_var = tk.StringVar()
        ttk.Entry(row2, textvariable=self.npc_standing_var, width=6
                  ).pack(side="left", padx=(3, 12))
        ttk.Button(row2, text="应用并保存", command=self._apply).pack(side="left")
        ttk.Label(row2, text="设施产率已含建筑/安等/改装件；声望修正仅在设施 50% 时生效。",
                  foreground="#777").pack(side="left", padx=(10, 0))

    def _on_preset(self, _event=None):
        label = self.preset_var.get()
        for item_label, value in FACILITY_PRESETS:
            if item_label == label:
                self.facility_var.set(("%.2f" % value).rstrip("0").rstrip("."))
                return

    def load(self, settings: dict):
        base = utils.num(settings.get("facility_percent"), 50.0)
        self.facility_var.set(("%.2f" % base).rstrip("0").rstrip("."))
        found = "自定义"
        for label, value in FACILITY_PRESETS:
            if abs(value - base) < 0.005:
                found = label
                break
        self.preset_var.set(found)
        for key in ("reprocessing", "efficiency", "ore_skill", "scrapmetal"):
            self.skill_vars[key].set(str(utils.num(settings.get(key), 5)))
        implant = str(settings.get("implant") or "none")
        label = next((lbl for key, lbl in IMPLANT_LABELS if key == implant), "无植入体")
        self.implant_var.set(label)
        self.npc_use_var.set(bool(settings.get("use_npc_standing")))
        self.npc_standing_var.set(str(utils.num(settings.get("npc_standing"), 0.0)))

    def _read_number(self, var, label, low, high):
        raw = str(var.get()).replace(",", "").strip()
        try:
            value = float(raw)
        except Exception:
            raise ValueError("%s 必须是数字。" % label)
        if value < low or value > high:
            raise ValueError("%s 必须在 %s 到 %s 之间。" % (label, low, high))
        return value

    def read(self) -> dict:
        facility = self._read_number(self.facility_var, "设施基础产率", 0.0, 100.0)
        skills = {}
        for key, label in (("reprocessing", "提炼学"),
                           ("efficiency", "提炼效率"),
                           ("ore_skill", "矿石专精"),
                           ("scrapmetal", "碎铁处理")):
            skills[key] = self._read_number(self.skill_vars[key], label, 0.0, 5.0)
        npc_standing = self._read_number(self.npc_standing_var, "NPC站声望", 0.0, 10.0)
        implant = self._implant_labels.get(self.implant_var.get(), "none")
        return {
            "facility_percent": facility,
            **skills,
            "implant": implant,
            "use_npc_standing": bool(self.npc_use_var.get()),
            "npc_standing": npc_standing,
        }

    def _apply(self):
        try:
            settings = self.read()
        except ValueError as exc:
            messagebox.showerror("精炼设置", str(exc), parent=self)
            return
        try:
            settings_to_config(self.config, settings)
            cfgmod.save_config(self.config)
        except Exception as exc:
            messagebox.showerror("读取设置失败", str(exc), parent=self)
            return
        self.on_applied(settings)


class DemandDialog(tk.Toplevel):
    """矿物需求表。"""

    def __init__(self, parent, store, type_index, current, on_save):
        super().__init__(parent)
        self.store = store
        self.index = type_index
        self.on_save = on_save
        self.title("精炼需求表")
        self.transient(parent)
        self.resizable(True, True)
        self.vars = {}
        self.ids = []
        for type_id in list(COMMON_MINERALS):
            self.ids.append(int(type_id))
        for type_id in sorted((current or {}).keys()):
            type_id = int(type_id)
            if type_id not in self.ids:
                self.ids.append(type_id)
        names = store.type_names(self.ids)
        self.names = names
        body = ttk.Frame(self, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="需要精炼出的矿物数量（留空为 0）").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        for row, type_id in enumerate(self.ids, start=1):
            ttk.Label(body, text=names.get(type_id) or "物品 %s" % type_id).grid(
                row=row, column=0, sticky="w", padx=(0, 10), pady=2)
            var = tk.StringVar()
            self.vars[type_id] = var
            qty = (current or {}).get(type_id)
            if qty:
                var.set(str(utils.as_int(qty)))
            ttk.Entry(body, textvariable=var, width=14).grid(
                row=row, column=1, sticky="w", pady=2)
        bar = ttk.Frame(body)
        bar.grid(row=len(self.ids) + 1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(bar, text="从剪贴板导入", command=self._from_clipboard).pack(side="left")
        ttk.Button(bar, text="保存", command=self._save).pack(side="right", padx=(6, 0))
        ttk.Button(bar, text="取消", command=self.destroy).pack(side="right")
        ttk.Label(body, text="每行支持：矿物名称<TAB>数量。只识别上表中的物品。",
                  foreground="#777").grid(row=len(self.ids) + 2, column=0,
                                          columnspan=2, sticky="w", pady=(6, 0))
        try:
            self.grab_set()
        except Exception:
            pass

    def _from_clipboard(self):
        try:
            text = self.clipboard_get()
        except Exception as exc:
            messagebox.showerror("剪贴板", "无法读取剪贴板：%s" % exc, parent=self)
            return
        matched = 0
        ignored = 0
        for item in parse_item_lines(text):
            type_id = self.index.resolve(item.get("name")) if self.index else None
            if type_id is not None and int(type_id) in self.vars:
                self.vars[int(type_id)].set(str(item.get("quantity")))
                matched += 1
            else:
                ignored += 1
        messagebox.showinfo(
            "需求表", "已识别 %d 行，忽略 %d 行（不在需求表中的物品）。" % (matched, ignored),
            parent=self)

    def _save(self):
        demand = {}
        for type_id, var in self.vars.items():
            raw = var.get().replace(",", "").strip()
            if not raw:
                continue
            try:
                value = int(float(raw))
            except Exception:
                messagebox.showerror("需求表", "数量必须是数字：%s" % raw, parent=self)
                return
            if value < 0:
                messagebox.showerror("需求表", "数量不能为负数。", parent=self)
                return
            if value:
                demand[type_id] = value
        self.on_save(demand)
        self.destroy()


class RefiningAppraisalWindow(DealerWindow):
    def __init__(self, parent, core, config: dict, initial_character_id=None,
                 initial_tab: str = "refining"):
        title = "精炼配矿 · EVE终极商人助手" if initial_tab == "refining" else \
            "物资估价 · EVE终极商人助手"
        super().__init__(parent, core, config, title,
                         initial_character_id=initial_character_id,
                         geometry="1280x820")
        self.calc = RefiningCalculator(core.store, config)
        self._appraiser = None
        self._settings = settings_from_config(config)
        self._mix = {}
        self._demand = {}
        self._appraisal_result = None
        self._busy_buttons = []
        self._build_ui()
        self.settings_panel.load(self._settings)
        self.notebook.select(0 if initial_tab == "refining" else 1)
        self.refresh_ore_list()
        self.refresh_mix()

    # ------------------------------------------------------------------
    # 界面
    # ------------------------------------------------------------------
    def _build_ui(self):
        self.settings_panel = RefiningSettingsPanel(self, self.config, self._on_settings_applied)
        self.settings_panel.pack(fill="x", padx=8, pady=(8, 4))
        self.add_status_bar(self)
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        self._build_refining_tab()
        self._build_appraisal_tab()

    def _build_refining_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="精炼配矿")
        paned = ttk.Panedwindow(tab, orient="horizontal")
        paned.pack(fill="both", expand=True)
        left = ttk.Frame(paned)
        right = ttk.Frame(paned)
        paned.add(left, weight=1)
        paned.add(right, weight=2)

        bar = ttk.Frame(left, padding=(0, 0, 0, 4))
        bar.pack(fill="x")
        self.ore_search_var = tk.StringVar()
        ttk.Entry(bar, textvariable=self.ore_search_var, width=18).pack(side="left")
        ttk.Button(bar, text="搜索", command=self.refresh_ore_list).pack(side="left", padx=(4, 4))
        self.ore_mode_var = tk.StringVar(value="普通矿")
        self.ore_mode_box = ttk.Combobox(
            bar, textvariable=self.ore_mode_var, values=list(ORE_MODES),
            state="readonly", width=9)
        self.ore_mode_box.pack(side="left")
        self.ore_mode_box.bind("<<ComboboxSelected>>", lambda _e: self.refresh_ore_list())
        columns = [
            ("name", "矿种", 140, "w"),
            ("group", "分组", 100, "w"),
            ("yield", "精炼率", 80, "e"),
            ("portion", "每份", 60, "e"),
        ]
        container, self.ore_tree = self.make_tree(left, columns, height=22)
        container.pack(fill="both", expand=True)
        self.ore_tree.bind("<Double-1>", lambda _e: self.add_selected_ore())
        self.ore_tree.bind("<Return>", lambda _e: self.add_selected_ore())
        ttk.Button(left, text="加入配矿 →", command=self.add_selected_ore
                   ).pack(fill="x", pady=(4, 0))

        top = ttk.Frame(right)
        top.pack(fill="x")
        ttk.Label(top, text="配矿清单").pack(side="left")
        for label, delta in (("+1", 1), ("+10", 10), ("+100", 100), ("+1000", 1000)):
            ttk.Button(top, text=label, width=5,
                       command=lambda d=delta: self.adjust_mix(d)).pack(side="left", padx=(4, 0))
        ttk.Button(top, text="设置数量", command=self.set_mix_quantity).pack(side="left", padx=(4, 0))
        ttk.Button(top, text="移除", command=self.remove_mix).pack(side="left", padx=(4, 0))
        ttk.Button(top, text="清空", command=self.clear_mix).pack(side="left", padx=(4, 0))
        ttk.Button(top, text="需求表", command=self.open_demand).pack(side="left", padx=(10, 0))
        ttk.Button(top, text="复制清单", command=self.copy_mix).pack(side="left", padx=(4, 0))
        mix_columns = [
            ("name", "矿石", 150, "w"),
            ("qty", "数量", 80, "e"),
            ("batches", "份数", 70, "e"),
            ("leftover", "余量", 70, "e"),
            ("yield", "精炼率", 80, "e"),
        ]
        mix_container, self.mix_tree = self.make_tree(right, mix_columns, height=8)
        mix_container.pack(fill="both", expand=True, pady=(4, 2))
        summary = ttk.LabelFrame(right, text="配矿估值（本地物价缓存）", padding=(6, 3))
        summary.pack(fill="x")
        self.mix_summary_var = tk.StringVar(value="尚未加入矿石。")
        ttk.Label(summary, textvariable=self.mix_summary_var, justify="left").pack(anchor="w")
        ttk.Label(right, text="精炼产出与需求", padding=(0, 2)).pack(anchor="w")
        out_columns = [
            ("name", "矿物", 140, "w"),
            ("produced", "产出", 90, "e"),
            ("required", "需求", 90, "e"),
            ("balance", "差额", 90, "e"),
            ("status", "充裕度", 80, "w"),
            ("price", "卖价", 90, "e"),
            ("value", "价值", 130, "e"),
        ]
        out_container, self.mix_output_tree = self.make_tree(right, out_columns, height=9)
        out_container.pack(fill="both", expand=True, pady=(0, 2))
        self.mix_output_tree.tag_configure("short", foreground="#b42318")
        self.mix_output_tree.tag_configure("covered", foreground="#1a7f37")
        self.mix_output_tree.tag_configure("unneeded", foreground="#777777")

    def _build_appraisal_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="物资估价")
        top = ttk.Frame(tab, padding=(0, 4, 0, 4))
        top.pack(fill="x")
        ttk.Label(top, text="折扣").pack(side="left")
        self.discount_var = tk.StringVar(value="1.0")
        ttk.Entry(top, textvariable=self.discount_var, width=6).pack(side="left", padx=(3, 10))
        ttk.Label(top, text="运费(ISK)").pack(side="left")
        self.freight_var = tk.StringVar(value="0")
        ttk.Entry(top, textvariable=self.freight_var, width=10).pack(side="left", padx=(3, 10))
        self.refine_ores_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="原矿都精炼", variable=self.refine_ores_var
                        ).pack(side="left")
        self.refine_other_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="其它可精炼物品也精炼", variable=self.refine_other_var
                        ).pack(side="left", padx=(8, 12))
        ttk.Button(top, text="读取剪贴板并估价", command=self.read_clipboard_and_appraise
                   ).pack(side="left", padx=2)
        ttk.Button(top, text="估价", command=self.run_appraisal).pack(side="left", padx=2)
        ttk.Button(top, text="清空", command=self.clear_appraisal).pack(side="left", padx=2)
        self.refresh_prices_btn = ttk.Button(
            top, text="刷新盘口并估价(慢)", command=self.refresh_prices_and_appraise)
        self.refresh_prices_btn.pack(side="left", padx=2)
        self._busy_buttons.append(self.refresh_prices_btn)

        ttk.Label(tab, text="粘贴物品清单：每行通常为「名称<TAB>数量」，支持从游戏机库/合同/钱包交易日志复制。",
                  foreground="#666").pack(anchor="w", padx=2)
        text_frame = ttk.Frame(tab)
        text_frame.pack(fill="x", pady=(2, 4))
        self.appraisal_text = tk.Text(text_frame, height=6, wrap="none")
        yv = ttk.Scrollbar(text_frame, orient="vertical", command=self.appraisal_text.yview)
        xv = ttk.Scrollbar(text_frame, orient="horizontal", command=self.appraisal_text.xview)
        self.appraisal_text.configure(yscrollcommand=yv.set, xscrollcommand=xv.set)
        self.appraisal_text.grid(row=0, column=0, sticky="nsew")
        yv.grid(row=0, column=1, sticky="ns")
        xv.grid(row=1, column=0, sticky="ew")
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)
        summary = ttk.LabelFrame(tab, text="估价汇总（先按原物品，再按所选精炼选项计算采用值）",
                                 padding=(6, 3))
        summary.pack(fill="x")
        self.appraisal_summary_var = tk.StringVar(value="尚未估价。")
        ttk.Label(summary, textvariable=self.appraisal_summary_var, justify="left"
                  ).pack(anchor="w")
        self.appraisal_unresolved_var = tk.StringVar(value="")
        ttk.Label(summary, textvariable=self.appraisal_unresolved_var,
                  foreground="#b42318", wraplength=1100, justify="left").pack(anchor="w")
        columns = [
            ("name", "物品", 230, "w"),
            ("qty", "数量", 80, "e"),
            ("raw_sell", "原卖价", 110, "e"),
            ("raw_buy", "原买价", 110, "e"),
            ("ref_sell", "精炼卖价", 110, "e"),
            ("ref_buy", "精炼买价", 110, "e"),
            ("method", "方式", 160, "w"),
            ("recommend", "建议", 110, "w"),
            ("per_m3", "ISK/m³", 100, "e"),
        ]
        container, self.appraisal_tree = self.make_tree(tab, columns, height=12)
        container.pack(fill="both", expand=True, pady=(2, 0))
        self.appraisal_tree.bind("<Double-1>", lambda _e: self._copy_tree_name(self.appraisal_tree))

    # ------------------------------------------------------------------
    # 设置/工具
    # ------------------------------------------------------------------
    def _on_settings_applied(self, settings):
        self._settings = settings
        self.refresh_ore_list()
        self.refresh_mix()
        self.set_status("精炼设置已保存。")

    def _current_settings(self):
        try:
            s = self.settings_panel.read()
        except ValueError as exc:
            messagebox.showerror("精炼设置", str(exc), parent=self)
            return None
        self._settings = s
        return s

    def _on_busy(self, busy: bool):
        state = "disabled" if busy else "normal"
        for btn in getattr(self, "_busy_buttons", []):
            try:
                btn.configure(state=state)
            except tk.TclError:
                pass

    def _get_appraiser(self):
        if self._appraiser is None:
            self._appraiser = Appraiser(self.store, self.market, self.config, self.calc)
        return self._appraiser

    def _copy_tree_name(self, tree):
        try:
            sel = tree.selection()
            if not sel:
                return
            vals = tree.item(sel[0], "values") or []
            if vals:
                self.copy_text(str(vals[0]))
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 精炼配矿：左侧矿种列表
    # ------------------------------------------------------------------
    def refresh_ore_list(self):
        self._settings = self._settings or settings_from_config(self.config)
        mode = ORE_MODES.get(self.ore_mode_var.get(), "ore")
        query = self.ore_search_var.get().strip()
        try:
            rows = self.calc.refinable_types(mode, query)
        except Exception as exc:
            messagebox.showerror("读取矿种失败", str(exc), parent=self)
            return
        tree = self.ore_tree
        tree.delete(*tree.get_children())
        shown = 0
        for row in rows:
            type_id = utils.as_int(row.get("type_id"))
            info = self.calc.type_info(type_id)
            try:
                y = self.calc.yield_details(type_id, self._settings)["percent"]
            except Exception:
                y = 0.0
            tree.insert("", "end", iid=str(type_id), values=(
                row.get("name") or "",
                row.get("group_name") or "",
                "%.2f%%" % y,
                utils.as_int(info.get("portion_size")) or 1,
            ))
            shown += 1
            if shown >= 2000:
                break
        self.set_status("可精炼矿种：%d 个（%s）" % (shown, mode))

    def _selected_ore_type(self):
        sel = self.ore_tree.selection()
        if not sel:
            return None
        try:
            return int(sel[0])
        except ValueError:
            return None

    def add_selected_ore(self):
        type_id = self._selected_ore_type()
        if type_id is None:
            return
        info = self.calc.type_info(type_id)
        portion = utils.as_int(info.get("portion_size")) or 1
        self._mix[type_id] = self._mix.get(type_id, 0) + portion
        self.refresh_mix()

    # ------------------------------------------------------------------
    # 精炼配矿：右侧数量/产出
    # ------------------------------------------------------------------
    def _selected_mix_type(self):
        sel = self.mix_tree.selection()
        if not sel:
            return None
        try:
            return int(sel[0])
        except ValueError:
            return None

    def adjust_mix(self, delta):
        type_id = self._selected_mix_type()
        if type_id is None:
            self.set_status("请先在配矿清单中选择一种矿石。")
            return
        qty = max(0, self._mix.get(type_id, 0) + int(delta))
        if qty <= 0:
            self._mix.pop(type_id, None)
        else:
            self._mix[type_id] = qty
        self.refresh_mix()

    def set_mix_quantity(self):
        type_id = self._selected_mix_type()
        if type_id is None:
            self.set_status("请先在配矿清单中选择一种矿石。")
            return
        current = self._mix.get(type_id, 0)
        raw = simpledialog.askstring(
            "设置数量", "输入要精炼的矿石数量：", parent=self,
            initialvalue=str(current))
        if raw is None:
            return
        try:
            qty = int(float(raw.replace(",", "").strip()))
        except Exception:
            messagebox.showerror("输入错误", "数量必须是数字。", parent=self)
            return
        if qty <= 0:
            self._mix.pop(type_id, None)
        else:
            self._mix[type_id] = qty
        self.refresh_mix()

    def remove_mix(self):
        type_id = self._selected_mix_type()
        if type_id is None:
            return
        self._mix.pop(type_id, None)
        self.refresh_mix()

    def clear_mix(self):
        self._mix = {}
        self.refresh_mix()

    def copy_mix(self):
        if not self._mix:
            return
        names = self.store.type_names(list(self._mix))
        lines = ["%s\t%s" % (names.get(tid) or tid, qty)
                 for tid, qty in self._mix.items() if qty > 0]
        self.copy_text("\n".join(lines))

    def open_demand(self):
        appraiser = self._get_appraiser()
        DemandDialog(self, self.store, appraiser.index, self._demand, self._on_demand_saved)

    def _on_demand_saved(self, demand):
        self._demand = dict(demand or {})
        self.refresh_mix()
        self.set_status("需求表已更新。")

    def refresh_mix(self):
        settings = self._settings or settings_from_config(self.config)
        tree = self.mix_tree
        selected = self._selected_mix_type()
        tree.delete(*tree.get_children())
        out_tree = self.mix_output_tree
        out_tree.delete(*out_tree.get_children())
        if not self._mix:
            self.mix_summary_var.set("尚未加入矿石。")
            self.set_status("配矿清单为空。")
            return
        try:
            result = self.calc.mix_outputs(self._mix, settings)
        except Exception as exc:
            messagebox.showerror("计算精炼产出失败", str(exc), parent=self)
            return
        names = self.store.type_names(
            set(self._mix.keys()) | set(result["materials"].keys()) | set(self._demand.keys()))
        ids = set(self._mix) | set(result["materials"]) | set(self._demand)
        sell = unit_prices(self.store, self.market, self.config, ids, "sell")
        buy = unit_prices(self.store, self.market, self.config, ids, "buy")

        for detail in result["ores"]:
            type_id = detail["type_id"]
            info = self.calc.type_info(type_id)
            tree.insert("", "end", iid=str(type_id), values=(
                names.get(type_id) or "物品 %s" % type_id,
                _fmt_num(detail["quantity"], 0),
                _fmt_num(detail["batches"], 0),
                _fmt_num(detail["leftover"], 0),
                "%.2f%%" % (detail["yield"] * 100),
            ))
        if selected is not None and tree.exists(str(selected)):
            tree.selection_set(str(selected))

        input_sell = sum(qty * utils.num(sell.get(tid)) for tid, qty in self._mix.items())
        input_buy = sum(qty * utils.num(buy.get(tid)) for tid, qty in self._mix.items())
        mineral_sell = sum(qty * utils.num(sell.get(tid))
                           for tid, qty in result["materials"].items())
        mineral_buy = sum(qty * utils.num(buy.get(tid))
                          for tid, qty in result["materials"].items())
        leftover_sell = sum(utils.as_int(d.get("leftover")) * utils.num(sell.get(d["type_id"]))
                            for d in result["ores"])
        leftover_buy = sum(utils.as_int(d.get("leftover")) * utils.num(buy.get(d["type_id"]))
                           for d in result["ores"])
        post_sell = mineral_sell + leftover_sell
        post_buy = mineral_buy + leftover_buy
        self.mix_summary_var.set(
            "精炼前：卖 %s / 买 %s\n"
            "精炼后：卖 %s / 买 %s\n"
            "差值　：卖 %s / 买 %s\n"
            "未精炼余量合计：%s 件"
            % (utils.compact(input_sell), utils.compact(input_buy),
               utils.compact(post_sell), utils.compact(post_buy),
               utils.compact(post_sell - input_sell), utils.compact(post_buy - input_buy),
               sum(utils.as_int(d.get("leftover")) for d in result["ores"])))

        coverage = self.calc.coverage(result["materials"], self._demand)
        for row in coverage:
            type_id = row["type_id"]
            if row["required"] > 0 and row["balance"] < 0:
                tag = "short"
                status = "不足"
            elif row["required"] > 0:
                tag = "covered"
                status = "充足"
            else:
                tag = "unneeded"
                status = "无需求"
            out_tree.insert("", "end", iid=str(type_id), tags=(tag,), values=(
                names.get(type_id) or "物品 %s" % type_id,
                _fmt_num(row["produced"], 0),
                _fmt_num(row["required"], 0),
                _fmt_num(row["balance"], 0),
                status,
                utils.isk(sell.get(type_id)),
                utils.isk(utils.num(row["produced"]) * utils.num(sell.get(type_id))),
            ))

    # ------------------------------------------------------------------
    # 物资估价
    # ------------------------------------------------------------------
    def _appraisal_options(self):
        try:
            discount = float(self.discount_var.get().replace(",", "").strip() or "1")
        except Exception:
            raise ValueError("折扣必须是数字。")
        try:
            freight = float(self.freight_var.get().replace(",", "").strip() or "0")
        except Exception:
            raise ValueError("运费必须是数字。")
        if discount < 0 or discount > 10:
            raise ValueError("折扣应在 0 到 10 之间。")
        if freight < 0:
            raise ValueError("运费不能为负数。")
        return {
            "refine_ores": bool(self.refine_ores_var.get()),
            "refine_other": bool(self.refine_other_var.get()),
            "discount": discount,
            "freight": freight,
        }

    def read_clipboard_and_appraise(self):
        try:
            text = self.clipboard_get()
        except Exception as exc:
            messagebox.showerror("剪贴板", "无法读取剪贴板：%s" % exc, parent=self)
            return
        self.appraisal_text.delete("1.0", "end")
        self.appraisal_text.insert("1.0", text)
        self.run_appraisal()

    def clear_appraisal(self):
        self.appraisal_text.delete("1.0", "end")
        self.appraisal_tree.delete(*self.appraisal_tree.get_children())
        self.appraisal_summary_var.set("尚未估价。")
        self.appraisal_unresolved_var.set("")
        self._appraisal_result = None
        self.set_status("已清空。")

    def run_appraisal(self, text=None):
        settings = self._current_settings()
        if settings is None:
            return
        try:
            options = self._appraisal_options()
        except ValueError as exc:
            messagebox.showerror("估价设置", str(exc), parent=self)
            return
        if text is None:
            text = self.appraisal_text.get("1.0", "end-1c")
        if not text.strip():
            messagebox.showinfo("物资估价", "请先粘贴物品清单。", parent=self)
            return
        appraiser = self._get_appraiser()
        try:
            result = appraiser.appraise(text=text, settings=settings, options=options)
        except Exception as exc:
            messagebox.showerror("估价失败", str(exc), parent=self)
            return
        self._appraisal_result = result
        self._render_appraisal(result)

    def _render_appraisal(self, result):
        t = result.get("totals") or {}
        self.appraisal_summary_var.set(
            "原物品：卖 %s / 买 %s\n"
            "采用估值（折扣 %.2f）：卖 %s / 买 %s\n"
            "净额（运费 %s）：卖 %s / 买 %s\n"
            "物品 %d 种 / 数量 %s / 总体积 %s m³"
            % (utils.compact(t.get("raw_sell")), utils.compact(t.get("raw_buy")),
               result.get("options", {}).get("discount", 1.0),
               utils.compact(t.get("discounted_sell")), utils.compact(t.get("discounted_buy")),
               utils.isk(t.get("freight")), utils.compact(t.get("net_sell")),
               utils.compact(t.get("net_buy")),
               utils.as_int(t.get("item_types")), _fmt_num(t.get("quantity"), 0),
               _fmt_num(t.get("volume"), 2)))
        unresolved = result.get("unresolved") or []
        if unresolved:
            self.appraisal_unresolved_var.set("未识别：" + "、".join(
                "%s×%d" % (u.get("name"), utils.as_int(u.get("quantity"))) for u in unresolved[:20])
                + (" ..." if len(unresolved) > 20 else ""))
        else:
            self.appraisal_unresolved_var.set("")
        tree = self.appraisal_tree
        tree.delete(*tree.get_children())
        for idx, row in enumerate(result.get("rows") or []):
            def money(value):
                return "-" if value is None else utils.isk(value)
            tree.insert("", "end", iid="ap-%s" % idx, values=(
                row.get("name") or "",
                _fmt_num(row.get("quantity"), 0),
                utils.isk(row.get("raw_sell")),
                utils.isk(row.get("raw_buy")),
                money(row.get("refined_sell")),
                money(row.get("refined_buy")),
                row.get("method") or "",
                row.get("recommendation") or "",
                utils.isk(row.get("per_m3")),
            ))
        self.set_status("估价完成：%d 种物品，未识别 %d 种。" % (
            len(result.get("rows") or []), len(unresolved)))

    def _refresh_price_targets(self, text):
        appraiser = self._get_appraiser()
        ids = set()
        for item in parse_item_lines(text):
            type_id = appraiser.index.resolve(item.get("name"))
            if type_id is None:
                continue
            ids.add(type_id)
            for mat in self.calc.materials_of(type_id):
                if mat.get("material_type_id"):
                    ids.add(mat["material_type_id"])
        return sorted(ids)

    def refresh_prices_and_appraise(self):
        text = self.appraisal_text.get("1.0", "end-1c")
        if not text.strip():
            messagebox.showinfo("物资估价", "请先粘贴物品清单。", parent=self)
            return
        try:
            ids = self._refresh_price_targets(text)
        except Exception as exc:
            messagebox.showerror("估价失败", str(exc), parent=self)
            return
        if not ids:
            messagebox.showinfo("物资估价", "清单里没有可识别的物品。", parent=self)
            return
        limit = max(1, utils.as_int(self.config.get("market_refresh_max_items"), 250))
        targets = ids[:limit]
        region_id = int(self.config.get("region_id") or 10000002)

        def work():
            price_res = self.market.ensure_prices()
            stat_res = self.market.ensure_market_stats(
                targets, region_id=region_id, force=True, max_pages=3)
            return {"price": price_res, "stats": stat_res,
                    "total": len(ids), "targets": len(targets)}

        def done(result):
            msg = "盘口刷新完成：%d/%d 个物品。" % (
                utils.as_int(result.get("targets")), utils.as_int(result.get("total")))
            if utils.as_int(result.get("total")) > utils.as_int(result.get("targets")):
                msg += " 超过上限，只刷新了前 %d 个。" % utils.as_int(result.get("targets"))
            self.set_status(msg)
            self.run_appraisal(text=text)
            if utils.as_int(result.get("total")) > utils.as_int(result.get("targets")):
                messagebox.showwarning("物资估价", msg, parent=self)

        self.run_async("正在刷新物价与盘口（物品多时会较慢）...", work, done,
                       on_busy=self._on_busy)


class RefiningWindow(RefiningAppraisalWindow):
    def __init__(self, parent, core, config: dict, initial_character_id=None):
        super().__init__(parent, core, config, initial_character_id=initial_character_id,
                         initial_tab="refining")


class AppraisalWindow(RefiningAppraisalWindow):
    def __init__(self, parent, core, config: dict, initial_character_id=None):
        super().__init__(parent, core, config, initial_character_id=initial_character_id,
                         initial_tab="appraisal")
