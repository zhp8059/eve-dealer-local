"""行星开发窗口：加工链浏览与来料加工方案估算。"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk, messagebox

from app import config as cfgmod
from app import utils
from app.dealer.planets import FACILITY_SPECS, PlanetPlanner, ensure_planet_data

from .base import DealerWindow


PRICE_MODE_LABELS = {
    "sell": "卖单",
    "buy": "买单",
    "average": "平均价",
    "adjusted": "调整价",
}
PRICE_LABEL_TO_MODE = {label: key for key, label in PRICE_MODE_LABELS.items()}
PRICE_ALIASES = {
    "jita_sell": "sell", "jita_buy": "buy",
    "sell": "sell", "buy": "buy",
    "average": "average", "adjusted": "adjusted",
}
FACILITY_SHORT = {
    "basic": "基础", "advanced": "高级", "high_tech": "高科", "launchpad": "发射",
}
FACILITY_ORDER = ["basic", "advanced", "high_tech", "launchpad"]


def _make_chain_tree(parent, height=22):
    """带树形层级列的 Treeview。"""
    container = ttk.Frame(parent)
    tree = ttk.Treeview(container, columns=("quantity", "tier"),
                        show="tree headings", height=height, selectmode="browse")
    tree.heading("#0", text="产物")
    tree.column("#0", width=300, minwidth=120, anchor="w")
    tree.heading("quantity", text="数量/周期")
    tree.column("quantity", width=95, anchor="e")
    tree.heading("tier", text="层级")
    tree.column("tier", width=65, anchor="center")
    yv = ttk.Scrollbar(container, orient="vertical", command=tree.yview)
    xv = ttk.Scrollbar(container, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=yv.set, xscrollcommand=xv.set)
    tree.grid(row=0, column=0, sticky="nsew")
    yv.grid(row=0, column=1, sticky="ns")
    xv.grid(row=1, column=0, sticky="ew")
    container.rowconfigure(0, weight=1)
    container.columnconfigure(0, weight=1)
    return container, tree


def _fmt_qty(value):
    try:
        f = float(value)
    except Exception:
        return "-"
    if abs(f - round(f)) < 1e-6:
        return format(int(round(f)), ",")
    return format(f, ",.2f")


class PlanetWindow(DealerWindow):
    def __init__(self, parent, core, config: dict, initial_character_id=None):
        super().__init__(parent, core, config, "行星开发 · EVE终极商人助手",
                         initial_character_id=initial_character_id, geometry="1380x860")
        self.planner = None
        self._plans = []
        self._busy_buttons = []
        self._after_id = None
        self._build_ui()
        self._load_settings()
        self._after_id = self.after(150, self._initial_load)

    # ------------------------------------------------------------------
    # 界面
    # ------------------------------------------------------------------
    def _build_ui(self):
        self.add_status_bar(self)
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(8, 4))
        self._build_chain_tab()
        self._build_plan_tab()

    def _build_chain_tab(self):
        tab = ttk.Frame(self.notebook)
        self.chain_tab = tab
        self.notebook.add(tab, text="加工链")
        top = ttk.Frame(tab, padding=(0, 4, 0, 4))
        top.pack(fill="x")
        ttk.Label(top, text="搜索物品").pack(side="left")
        self.chain_search_var = tk.StringVar()
        chain_search = ttk.Entry(top, textvariable=self.chain_search_var, width=26)
        chain_search.pack(side="left", padx=(4, 10))
        chain_search.bind("<Return>", lambda _e: self.refresh_chain_list())
        chain_search.bind("<KeyRelease>", lambda _e: self.refresh_chain_list())
        ttk.Label(top, text="层级").pack(side="left")
        self.chain_tier_var = tk.StringVar(value="全部")
        self.chain_tier_box = ttk.Combobox(
            top, textvariable=self.chain_tier_var, values=["全部", "P1", "P2", "P3", "P4"],
            state="readonly", width=5)
        self.chain_tier_box.pack(side="left", padx=(4, 6))
        self.chain_tier_box.bind("<<ComboboxSelected>>", lambda _e: self.refresh_chain_list())
        ttk.Button(top, text="筛选", command=self.refresh_chain_list).pack(side="left")
        self.chain_count_var = tk.StringVar(value="")
        ttk.Label(top, textvariable=self.chain_count_var, foreground="#777"
                  ).pack(side="left", padx=(12, 0))

        paned = ttk.Panedwindow(tab, orient="horizontal")
        paned.pack(fill="both", expand=True)
        left = ttk.Frame(paned)
        right = ttk.Frame(paned)
        paned.add(left, weight=1)
        paned.add(right, weight=2)
        container, self.chain_list = self.make_tree(
            left, [("tier", "层级", 55, "center"), ("name", "产物", 190, "w"),
                   ("cycle", "周期", 70, "e"), ("out", "每周期产量", 90, "e")],
            height=25)
        container.pack(fill="both", expand=True)
        self.chain_list.bind("<<TreeviewSelect>>", lambda _e: self.show_chain_recipe())
        self.chain_title_var = tk.StringVar(value="请选择产物查看加工链")
        ttk.Label(right, textvariable=self.chain_title_var,
                  foreground="#444").pack(anchor="w", pady=(4, 2))
        self.chain_usage_var = tk.StringVar(value="")
        ttk.Label(right, textvariable=self.chain_usage_var, foreground="#666"
                  ).pack(anchor="w", pady=(0, 2))
        chain_container, self.chain_tree = _make_chain_tree(right, height=24)
        chain_container.pack(fill="both", expand=True)
        self.chain_tree.tag_configure("raw", foreground="#777777")

    def _build_plan_tab(self):
        tab = ttk.Frame(self.notebook)
        self.plan_tab = tab
        self.notebook.add(tab, text="加工方案")
        settings = ttk.LabelFrame(tab, text="方案设置", padding=(6, 4))
        settings.pack(fill="x", padx=2, pady=(4, 3))

        row1 = ttk.Frame(settings)
        row1.pack(fill="x")
        ttk.Label(row1, text="进口价格").pack(side="left")
        self.input_mode_var = tk.StringVar()
        self.input_mode_box = ttk.Combobox(
            row1, textvariable=self.input_mode_var, values=list(PRICE_MODE_LABELS.values()),
            state="readonly", width=7)
        self.input_mode_box.pack(side="left", padx=(3, 8))
        ttk.Label(row1, text="出口价格").pack(side="left")
        self.output_mode_var = tk.StringVar()
        self.output_mode_box = ttk.Combobox(
            row1, textvariable=self.output_mode_var, values=list(PRICE_MODE_LABELS.values()),
            state="readonly", width=7)
        self.output_mode_box.pack(side="left", padx=(3, 8))
        for label, attr, width in (
            ("销售税 %", "sales_tax_var", 6), ("中介费 %", "broker_fee_var", 6),
            ("进口关税 %", "import_tax_var", 6), ("出口关税 %", "export_tax_var", 6),
        ):
            ttk.Label(row1, text=label).pack(side="left")
            var = tk.StringVar()
            setattr(self, attr, var)
            ttk.Entry(row1, textvariable=var, width=width).pack(side="left", padx=(3, 8))

        row2 = ttk.Frame(settings)
        row2.pack(fill="x", pady=(3, 0))
        ttk.Label(row2, text="指挥中心技能").pack(side="left")
        self.cc_skill_var = tk.StringVar()
        ttk.Spinbox(row2, from_=0, to=5, width=4, textvariable=self.cc_skill_var
                    ).pack(side="left", padx=(3, 8))
        ttk.Label(row2, text="最低生产").pack(side="left")
        self.min_tier_var = tk.StringVar()
        self.min_tier_box = ttk.Combobox(
            row2, textvariable=self.min_tier_var, values=["P1", "P2", "P3", "P4"],
            state="readonly", width=4)
        self.min_tier_box.pack(side="left", padx=(3, 8))
        ttk.Label(row2, text="小时数").pack(side="left")
        self.hours_var = tk.StringVar()
        ttk.Entry(row2, textvariable=self.hours_var, width=5).pack(side="left", padx=(3, 8))
        self.optimize_var = tk.BooleanVar()
        ttk.Checkbutton(row2, text="优化", variable=self.optimize_var).pack(side="left", padx=(0, 8))
        self.recalc_btn = ttk.Button(row2, text="重新计算", command=self.recalculate)
        self.recalc_btn.pack(side="left")
        ttk.Button(row2, text="说明", command=self.show_help).pack(side="left", padx=(4, 0))
        ttk.Label(row2, text="参考价：%s（本地缓存）" % self._price_region_name(),
                  foreground="#777").pack(side="left", padx=(12, 0))
        self._busy_buttons.append(self.recalc_btn)

        row3 = ttk.Frame(settings)
        row3.pack(fill="x", pady=(3, 0))
        ttk.Label(row3, text="目标层级").pack(side="left")
        ttk.Label(row3, text="从").pack(side="left", padx=(6, 0))
        self.tier_from_var = tk.StringVar(value="P1")
        self.tier_from_box = ttk.Combobox(
            row3, textvariable=self.tier_from_var, values=["P1", "P2", "P3", "P4"],
            state="readonly", width=4)
        self.tier_from_box.pack(side="left", padx=(3, 4))
        ttk.Label(row3, text="到").pack(side="left")
        self.tier_to_var = tk.StringVar(value="P4")
        self.tier_to_box = ttk.Combobox(
            row3, textvariable=self.tier_to_var, values=["P1", "P2", "P3", "P4"],
            state="readonly", width=4)
        self.tier_to_box.pack(side="left", padx=(3, 8))
        ttk.Label(row3, text="搜索物品").pack(side="left")
        self.plan_search_var = tk.StringVar()
        plan_search = ttk.Entry(row3, textvariable=self.plan_search_var, width=26)
        plan_search.pack(side="left", padx=(3, 4))
        plan_search.bind("<Return>", lambda _e: self.recalculate(save=False))
        plan_search.bind("<KeyRelease>", lambda _e: self.recalculate(save=False))
        ttk.Button(row3, text="筛选",
                   command=lambda: self.recalculate(save=False)).pack(side="left")
        self.plan_count_var = tk.StringVar(value="")
        ttk.Label(row3, textvariable=self.plan_count_var, foreground="#777"
                  ).pack(side="left", padx=(10, 0))

        columns = [
            ("tier", "层级", 50, "center"),
            ("name", "产物", 165, "w"),
            ("rating", "评价", 70, "e"),
            ("out", "产量/时", 75, "e"),
            ("facilities", "需要的设施", 170, "w"),
            ("import", "进口成本", 95, "e"),
            ("revenue", "出口收入", 95, "e"),
            ("profit_h", "利润/时", 95, "e"),
            ("profit_d", "利润/天", 100, "e"),
            ("margin", "利润率", 70, "e"),
            ("fit", "单星", 65, "center"),
        ]
        container, self.plan_tree = self.make_tree(tab, columns, height=13)
        container.pack(fill="both", expand=True, padx=2, pady=(0, 3))
        self.plan_tree.tag_configure("loss", foreground="#b42318")
        self.plan_tree.bind("<<TreeviewSelect>>", lambda _e: self.show_plan_detail())
        detail = ttk.LabelFrame(tab, text="方案详情", padding=(5, 3))
        detail.pack(fill="x", padx=2)
        self.plan_detail = tk.Text(detail, height=12, wrap="word", state="disabled")
        self.plan_detail.pack(fill="x")
        ttk.Button(detail, text="复制进口/采集清单", command=self.copy_imports
                   ).pack(anchor="e", pady=(2, 0))

    def _price_region_name(self):
        rid = int(self.config.get("region_id") or 10000002)
        for info in cfgmod.REGIONS.values():
            if int(info.get("id") or 0) == rid:
                return info.get("name") or str(rid)
        return str(rid)

    # ------------------------------------------------------------------
    # 设置
    # ------------------------------------------------------------------
    @staticmethod
    def _mode_label(mode):
        mode = PRICE_ALIASES.get(str(mode or "").strip().lower(), str(mode or "").strip().lower())
        return PRICE_MODE_LABELS.get(mode, "卖单")

    def _load_settings(self):
        self.input_mode_var.set(self._mode_label(self.config.get("planet_input_price_mode")))
        self.output_mode_var.set(self._mode_label(self.config.get("planet_output_price_mode")))
        self.sales_tax_var.set("%.3f" % (utils.num(self.config.get("planet_sales_tax")) * 100.0))
        self.broker_fee_var.set("%.3f" % (utils.num(self.config.get("planet_broker_fee")) * 100.0))
        self.import_tax_var.set("%.3f" % (utils.num(self.config.get("planet_import_tax")) * 100.0))
        self.export_tax_var.set("%.3f" % (utils.num(self.config.get("planet_export_tax")) * 100.0))
        self.cc_skill_var.set(str(utils.as_int(self.config.get("planet_cc_skill"), 4)))
        self.min_tier_var.set("P%d" % utils.clamp(
            utils.as_int(self.config.get("planet_min_tier"), 2), 1, 4))
        self.hours_var.set(str(utils.as_int(self.config.get("planet_hours"), 25)))
        self.optimize_var.set(bool(self.config.get("planet_optimize")))

    def _read_settings(self) -> dict:
        input_mode = PRICE_LABEL_TO_MODE.get(self.input_mode_var.get())
        output_mode = PRICE_LABEL_TO_MODE.get(self.output_mode_var.get())
        if not input_mode or not output_mode:
            raise ValueError("价格口径无效。")
        values = {}
        for label, var in (
            ("销售税", self.sales_tax_var), ("中介费", self.broker_fee_var),
            ("进口关税", self.import_tax_var), ("出口关税", self.export_tax_var),
        ):
            try:
                value = float(str(var.get()).replace(",", "").strip() or "0")
            except Exception:
                raise ValueError("%s必须是数字（百分数）。" % label)
            if value < 0 or value > 100:
                raise ValueError("%s应在 0 到 100 之间。" % label)
            values[label] = value / 100.0
        try:
            cc_skill = int(float(str(self.cc_skill_var.get()).strip()))
        except Exception:
            raise ValueError("指挥中心技能必须是数字。")
        if cc_skill < 0 or cc_skill > 5:
            raise ValueError("指挥中心技能应在 0 到 5 之间。")
        min_label = self.min_tier_var.get()
        if min_label not in ("P1", "P2", "P3", "P4"):
            raise ValueError("最低生产层级无效。")
        try:
            hours = int(float(str(self.hours_var.get()).strip()))
        except Exception:
            raise ValueError("小时数必须是数字。")
        if hours < 1 or hours > 720:
            raise ValueError("小时数应在 1 到 720 之间。")
        return {
            "input_mode": input_mode, "output_mode": output_mode,
            "sales_tax": values["销售税"], "broker_fee": values["中介费"],
            "import_tax": values["进口关税"], "export_tax": values["出口关税"],
            "cc_skill": cc_skill, "min_tier": int(min_label[1]),
            "optimize": bool(self.optimize_var.get()), "hours": hours,
        }

    def _save_settings(self, settings):
        self.config["planet_input_price_mode"] = settings["input_mode"]
        self.config["planet_output_price_mode"] = settings["output_mode"]
        self.config["planet_sales_tax"] = settings["sales_tax"]
        self.config["planet_broker_fee"] = settings["broker_fee"]
        self.config["planet_import_tax"] = settings["import_tax"]
        self.config["planet_export_tax"] = settings["export_tax"]
        self.config["planet_cc_skill"] = settings["cc_skill"]
        self.config["planet_min_tier"] = settings["min_tier"]
        self.config["planet_optimize"] = settings["optimize"]
        self.config["planet_hours"] = settings["hours"]
        cfgmod.save_config(self.config)

    # ------------------------------------------------------------------
    # 初始化 / 加工链
    # ------------------------------------------------------------------
    def _initial_load(self):
        try:
            ensure_planet_data(self.store)
            self.planner = PlanetPlanner(self.store, self.market, self.config)
        except Exception as exc:
            messagebox.showerror("行星数据", str(exc), parent=self)
            self.set_status("无法加载行星配方。")
            return
        self.refresh_chain_list()
        self.recalculate(save=False)
        self.set_status("行星配方已加载：%d 个产物。" % len(self.planner.recipes))

    def refresh_chain_list(self):
        if self.planner is None:
            return
        selected = self._selected_chain_type()
        tier_label = self.chain_tier_var.get()
        tier = int(tier_label[1]) if tier_label.startswith("P") else None
        rows = self.planner.schematics(
            self.chain_search_var.get().strip(), tier_from=tier, tier_to=tier)
        self.chain_list.delete(*self.chain_list.get_children())
        for rec in rows:
            tid = rec["output_type_id"]
            self.chain_list.insert("", "end", iid=str(tid), values=(
                "P%d" % rec["tier"], self.planner.names.get(tid) or rec["name"],
                rec["cycle_time"], rec["output_quantity"]))
        self.chain_count_var.set("共 %d 个产物" % len(rows))
        if selected and self.chain_list.exists(str(selected)):
            self.chain_list.selection_set(str(selected))
        elif rows:
            first = str(rows[0]["output_type_id"])
            self.chain_list.selection_set(first)
        else:
            self.chain_title_var.set("没有匹配的产物")
            self.chain_usage_var.set("")
            self.chain_tree.delete(*self.chain_tree.get_children())
            self.set_status("没有匹配的行星产物。")

    def _selected_chain_type(self):
        sel = self.chain_list.selection()
        if not sel:
            return None
        try:
            return int(sel[0])
        except (TypeError, ValueError):
            return None

    def show_chain_recipe(self):
        tid = self._selected_chain_type()
        tree = self.chain_tree
        tree.delete(*tree.get_children())
        if tid is None or self.planner is None:
            return
        node = self.planner.recipe_tree(tid)
        label = "P%d" % node["tier"] if node["is_recipe"] else "P0"
        self.chain_title_var.set(
            "%s（%s）｜ 每周期 %s 秒，产出 %s" % (
                node["name"], label, node["cycle_time"] or "-",
                _fmt_qty(node["output_quantity"])) if node["is_recipe"] else node["name"])
        users = self.planner.used_by_products(tid)
        if users:
            names = [self.planner.names.get(r["output_type_id"]) or r["name"] for r in users]
            self.chain_usage_var.set("可用于继续加工：" + "、".join(names))
        else:
            self.chain_usage_var.set("没有其它行星配方使用该产物（终端产物或 P0 原料）。")

        def insert(parent, data, root=False):
            tier_text = "P%d" % data["tier"] if data["tier"] else "P0"
            qty = data.get("output_quantity") if root else data.get("quantity", 0)
            tags = () if data["is_recipe"] else ("raw",)
            iid = tree.insert(
                parent, "end", text=("◆ " if root else "• ") + data["name"],
                values=(_fmt_qty(qty) if qty else "-", tier_text),
                open=True, tags=tags)
            for child in data.get("inputs") or []:
                insert(iid, child)
            return iid

        insert("", node, root=True)

    # ------------------------------------------------------------------
    # 加工方案
    # ------------------------------------------------------------------
    def recalculate(self, save=True):
        if self.planner is None:
            return
        try:
            settings = self._read_settings()
        except ValueError as exc:
            messagebox.showerror("行星方案设置", str(exc), parent=self)
            return
        from_label = self.tier_from_var.get()
        to_label = self.tier_to_var.get()
        if from_label not in ("P1", "P2", "P3", "P4") or \
                to_label not in ("P1", "P2", "P3", "P4"):
            messagebox.showerror("目标层级", "目标层级无效。", parent=self)
            return
        tier_from, tier_to = int(from_label[1]), int(to_label[1])
        if tier_from > tier_to:
            messagebox.showerror("目标层级", "“从”层级不能高于“到”层级。", parent=self)
            return
        if save:
            try:
                self._save_settings(settings)
            except Exception as exc:
                messagebox.showerror("保存设置失败", str(exc), parent=self)
                return
        self.planner.clear_price_cache()
        query = self.plan_search_var.get().strip()
        recipes = self.planner.schematics(query, tier_from=tier_from, tier_to=tier_to)
        plans = []
        for rec in recipes:
            plan = self.planner.build_plan(
                rec["output_type_id"], input_mode=settings["input_mode"],
                output_mode=settings["output_mode"],
                sales_tax=settings["sales_tax"], broker_fee=settings["broker_fee"],
                import_tax=settings["import_tax"], export_tax=settings["export_tax"],
                cc_skill=settings["cc_skill"], min_tier=settings["min_tier"],
                optimize=settings["optimize"], hours=settings["hours"])
            if plan:
                plans.append(plan)
        plans.sort(key=lambda p: (p.get("profit_day") is not None,
                                  p.get("profit_day") if p.get("profit_day") is not None else -1e18),
                   reverse=True)
        self._plans = plans
        self._render_plans()
        self.set_status("显示 %d 个加工方案。" % len(plans))

    def _selected_plan_type(self):
        sel = self.plan_tree.selection()
        if not sel:
            return None
        try:
            return int(sel[0])
        except (TypeError, ValueError):
            return None

    def _plan_by_type(self, type_id):
        for plan in self._plans:
            if plan["target_type_id"] == type_id:
                return plan
        return None

    @staticmethod
    def _facility_summary(plan):
        parts = []
        by_kind = {f["kind"]: f["count"] for f in plan.get("facilities") or []}
        for kind in FACILITY_ORDER:
            count = by_kind.get(kind, 0)
            if count:
                parts.append("%s×%s" % (FACILITY_SHORT.get(kind, kind), _fmt_qty(count)))
        return " ".join(parts)

    def _render_plans(self):
        selected = self._selected_plan_type()
        tree = self.plan_tree
        tree.delete(*tree.get_children())
        for plan in self._plans:
            tid = plan["target_type_id"]
            rating = plan.get("step_rate")
            if plan.get("min_cc_skill") is None:
                fit = "多星"
            elif plan.get("fits"):
                fit = "可"
            else:
                fit = "需L%d" % plan["min_cc_skill"]
            tags = ("loss",) if plan.get("profit_day", 0) < 0 else ()
            tree.insert("", "end", iid=str(tid), tags=tags, values=(
                "P%d" % plan["target_tier"],
                plan["target_name"],
                utils.pct(rating) if rating is not None else "-",
                _fmt_qty(plan["output_per_hour"]),
                self._facility_summary(plan),
                utils.compact(plan["import_cost"]),
                utils.compact(plan["revenue"]),
                utils.compact(plan["profit_hour"]),
                utils.compact(plan["profit_day"]),
                utils.pct(plan["margin"]) if plan["margin"] is not None else "-",
                fit,
            ))
        self.plan_count_var.set("共 %d 个方案" % len(self._plans))
        if selected and tree.exists(str(selected)):
            tree.selection_set(str(selected))
        elif self._plans:
            first = str(self._plans[0]["target_type_id"])
            tree.selection_set(first)
        if self._plans:
            self.show_plan_detail()
        else:
            self.plan_detail.configure(state="normal")
            self.plan_detail.delete("1.0", "end")
            self.plan_detail.configure(state="disabled")

    def _current_plan(self):
        tid = self._selected_plan_type()
        if tid is None:
            return None
        return self._plan_by_type(tid)

    def show_plan_detail(self):
        plan = self._current_plan()
        if not plan:
            return
        o = plan["output"]
        target_facility = (FACILITY_SPECS.get(plan.get("target_facility") or "advanced")
                           or FACILITY_SPECS["advanced"])["name"]
        fit_text = ("可" if plan["fits"]
                    else ("需 L%d" % plan["min_cc_skill"]
                          if plan["min_cc_skill"] is not None else "需多星"))
        lines = [
            "目标：%s（P%d） ｜ 目标工厂：%s×%s ｜ 周期 %s 秒 ｜ 产出 %s/小时" % (
                plan["target_name"], plan["target_tier"],
                target_facility, _fmt_qty(plan["target_factories"]),
                plan["cycle_time"], _fmt_qty(plan["output_per_hour"])),
            "价格：进口=%s，出口=%s ｜ 销售税 %.3f%% ｜ 中介费 %.3f%% ｜ 进口关税 %.3f%% ｜ 出口关税 %.3f%%" % (
                PRICE_MODE_LABELS.get(plan["input_mode"], plan["input_mode"]),
                PRICE_MODE_LABELS.get(plan["output_mode"], plan["output_mode"]),
                plan["sales_tax"] * 100, plan["broker_fee"] * 100,
                plan["import_tax"] * 100, plan["export_tax"] * 100),
            "指挥中心技能 %d ｜ 最低生产层级 P%d ｜ 优化：%s ｜ 小时数 %d" % (
                plan["cc_skill"], plan["min_tier"], "是" if plan["optimize"] else "否",
                plan["hours"]),
            "财务：进口成本 %s ｜ 出口收入 %s ｜ 利润/小时 %s ｜ 利润/天 %s ｜ 利润率 %s" % (
                utils.isk(plan["import_cost"]), utils.isk(plan["revenue"]),
                utils.isk(plan["profit_hour"]), utils.isk(plan["profit_day"]),
                utils.pct(plan["margin"]) if plan["margin"] is not None else "-"),
            "按 %d 小时：进口成本 %s ｜ 出口收入 %s ｜ 利润 %s" % (
                plan["hours"], utils.isk(plan["import_cost"] * plan["hours"]),
                utils.isk(plan["revenue"] * plan["hours"]),
                utils.isk(plan["profit_period"])),
            "设施：%s ｜ PG %s/%s，CPU %s/%s ｜ 单星：%s" % (
                self._facility_summary(plan), _fmt_qty(plan["pg_need"]),
                _fmt_qty(plan["pg_cap"]), _fmt_qty(plan["cpu_need"]),
                _fmt_qty(plan["cpu_cap"]),
                fit_text),
        ]
        if plan.get("notes"):
            for note in plan["notes"]:
                lines.append("提示：" + note)
        if plan.get("imports"):
            lines.append("")
            lines.append("进口材料（%d 小时）：" % plan["hours"])
            for item in plan["imports"]:
                lines.append("  • %s ×%s（%s/小时） ｜ 单价 %s ｜ 进口税 %s ｜ 合计 %s" % (
                    item["name"], _fmt_qty(item["quantity_period"]),
                    _fmt_qty(item["quantity"]), utils.isk(item["unit_price"]),
                    utils.isk(item["import_tax_period"]), utils.isk(item["total_cost_period"])))
        if plan.get("raw_materials"):
            lines.append("")
            lines.append("本星采集原料（%d 小时）：" % plan["hours"])
            for item in plan["raw_materials"]:
                lines.append("  • %s ×%s（%s/小时）" % (
                    item["name"], _fmt_qty(item["quantity_period"]),
                    _fmt_qty(item["quantity"])))
        lines.append("")
        lines.append("出口成品（%d 小时）：%s ×%s（%s/小时） ｜ 扣市场税费后单价 %s ｜ 出口税 %s ｜ 净收入 %s" % (
            plan["hours"], o["name"], _fmt_qty(o["quantity_period"]),
            _fmt_qty(o["quantity_per_hour"]), utils.isk(o["unit_price"]),
            utils.isk(o["export_tax_period"]), utils.isk(o["revenue_period"])))
        self.plan_detail.configure(state="normal")
        self.plan_detail.delete("1.0", "end")
        self.plan_detail.insert("1.0", "\n".join(lines))
        self.plan_detail.configure(state="disabled")

    def copy_imports(self):
        plan = self._current_plan()
        if not plan:
            self.set_status("请先选择一个方案。")
            return
        lines = []
        for item in plan.get("imports") or []:
            lines.append("%s\t%s" % (item["name"], _fmt_qty(item["quantity_period"])))
        for item in plan.get("raw_materials") or []:
            lines.append("%s\t%s" % (item["name"], _fmt_qty(item["quantity_period"])))
        if not lines:
            self.set_status("该方案没有进口/采集材料。")
            return
        self.copy_text("\n".join(lines))

    def show_help(self):
        messagebox.showinfo(
            "行星开发说明",
            "本模块是一个本地行星加工计算器；不读取/修改角色实际殖民地，也不需要额外 ESI scope。\n\n"
            "数据来自本地 SDE 的 planetSchematics.jsonl；旧数据库首次打开时会自动从本地 SDE zip 懒加载。\n\n"
            "加工方案以 1 座目标工厂为基准，按每小时物料流计算：\n"
            "• P1 使用基础工业设施，P2/P3 使用高级工业设施，P4 使用高科技工厂；\n"
            "• 固定预留 1 座发射台；\n"
            "• 默认最低生产层级 P2，即 P1 作为来料采购，自己生产 P2-P4；\n"
            "• “优化”会在某个中间环节的直接投入市值高于该产物市值时，改为采购该中间产物；\n"
            "• 进口/出口价格、销售税、中介费、海关税、指挥中心技能和小时数均可调整；\n"
            "• 价格来自本地缓存，按当前设置的价格星域；P0 原始资源按本星采集处理，不计采购价。\n\n"
            "设施容量按指挥中心升级理论 0-5 级对应的 CPU/能量栅格计算；"
            "“单星”列显示当前技能下是否可容纳，若需多星或更高技能会提示。\n"
            "当前尚未迁移原版的殖民地列表、设施布局/编辑、储藏库、启动材料、"
            "把工厂加入其它制造规划和按方案添加所有工厂等操作。",
            parent=self)

    def close(self):
        try:
            self.after_cancel(self._after_id)
        except Exception:
            pass
        super().close()
