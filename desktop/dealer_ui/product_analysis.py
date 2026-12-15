"""商品分析窗口：价格 / 倒卖 / 跑商 / 制造 / 再生。"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk, messagebox

from app import config as cfgmod
from app import utils
from app.dealer.analysis import MODE_LABELS, ProductAnalyzer

from .base import DealerWindow


MATERIAL_PRICE_LABELS = {
    "buy": "买单", "sell": "卖单", "average": "平均价", "adjusted": "调整价",
}
MATERIAL_LABEL_TO_MODE = {v: k for k, v in MATERIAL_PRICE_LABELS.items()}

MODE_COLUMNS = {
    "price": [
        ("name", "物品", 175, "w", "name", "text"),
        ("category", "分类", 75, "w", "category_name", "text"),
        ("sell", "卖单", 78, "e", "sell", "isk"),
        ("buy", "买单", 78, "e", "buy", "isk"),
        ("adjusted", "调整价", 78, "e", "adjusted", "isk"),
        ("average", "平均价", 78, "e", "average", "isk"),
        ("spread_pct", "价差%", 65, "e", "spread_pct", "pct"),
        ("volume", "交易量", 82, "e", "volume", "num"),
        ("active", "成交天数", 66, "e", "active_days", "int"),
    ],
    "trade": [
        ("name", "物品", 175, "w", "name", "text"),
        ("buy", "买单", 78, "e", "buy", "isk"),
        ("sell", "卖单", 78, "e", "sell", "isk"),
        ("profit", "每件利润", 85, "e", "profit", "isk"),
        ("margin", "利润率", 68, "e", "margin", "pct"),
        ("volume", "交易量", 82, "e", "volume", "num"),
        ("ideal", "理想日利润", 95, "e", "ideal_profit", "isk"),
    ],
    "haul": [
        ("name", "物品", 170, "w", "name", "text"),
        ("method", "方式", 78, "center", "method", "text"),
        ("source", "源价", 75, "e", "source_price", "isk"),
        ("dest", "目标价", 75, "e", "dest_price", "isk"),
        ("profit", "每件利润", 85, "e", "profit", "isk"),
        ("margin", "利润率", 68, "e", "margin", "pct"),
        ("volume", "交易量", 82, "e", "volume", "num"),
        ("ideal", "理想日利润", 95, "e", "ideal_profit", "isk"),
    ],
    "manufacture": [
        ("name", "物品", 180, "w", "name", "text"),
        ("cost", "制造成本", 88, "e", "unit_cost", "isk"),
        ("price", "成品价", 85, "e", "unit_price", "isk"),
        ("profit", "每件利润", 85, "e", "profit", "isk"),
        ("margin", "利润率", 68, "e", "margin", "pct"),
        ("time", "制造时间", 82, "e", "time_text", "text"),
        ("volume", "交易量", 82, "e", "volume", "num"),
        ("ideal", "日销量上限利润", 105, "e", "ideal_profit", "isk"),
    ],
    "reprocess": [
        ("name", "物品", 175, "w", "name", "text"),
        ("gross", "化矿毛值", 85, "e", "reprocess_value", "isk"),
        ("net", "化矿净值", 85, "e", "reprocess_net_value", "isk"),
        ("direct", "直买利润", 85, "e", "direct_profit", "isk"),
        ("buy", "收购利润", 85, "e", "buy_order_profit", "isk"),
        ("margin", "收购利润率", 78, "e", "buy_order_margin", "pct"),
        ("volume", "交易量", 82, "e", "volume", "num"),
        ("ideal", "收购理想利润", 100, "e", "ideal_profit", "isk"),
    ],
}


def _fmt_value(value, fmt):
    if value is None:
        return "-"
    try:
        if fmt == "isk":
            return utils.compact(value)
        if fmt == "num":
            return utils.compact(value)
        if fmt == "pct":
            return utils.pct(value)
        if fmt == "int":
            return format(int(round(float(value))), ",")
        return str(value)
    except Exception:
        return str(value)


class ProductAnalysisWindow(DealerWindow):
    def __init__(self, parent, core, config: dict, initial_character_id=None):
        super().__init__(parent, core, config, "商品分析 · EVE终极商人助手",
                         initial_character_id=initial_character_id, geometry="1400x880")
        self.analyzer = None
        self._rows = []
        self._row_by_type = {}
        self._regions = []
        self._region_name_to_id = {}
        self._region_id_to_name = {}
        self._region_label_by_key = {}
        self._category_name_to_id = {}
        self._columns = []
        self._sort_key = None
        self._sort_reverse = True
        self._result = None
        self._busy_buttons = []
        self._after_id = None
        self._history_canvas = None
        self._history_title = None
        self._build_ui()
        self._mode_changed()
        self._after_id = self.after(150, self._initial_load)

    # ------------------------------------------------------------------
    # 界面
    # ------------------------------------------------------------------
    def _build_ui(self):
        self.add_status_bar(self)
        top = ttk.LabelFrame(self, text="模式与市场", padding=(6, 4))
        top.pack(fill="x", padx=8, pady=(8, 3))
        row1 = ttk.Frame(top)
        row1.pack(fill="x")
        ttk.Label(row1, text="模式").pack(side="left")
        self.mode_var = tk.StringVar(value="价格")
        self.mode_box = ttk.Combobox(
            row1, textvariable=self.mode_var, values=list(MODE_LABELS.values()),
            state="readonly", width=6)
        self.mode_box.pack(side="left", padx=(3, 8))
        self.mode_box.bind("<<ComboboxSelected>>", lambda _e: self._mode_changed())
        ttk.Label(row1, text="星域").pack(side="left")
        self.source_region_var = tk.StringVar()
        self.source_region_box = ttk.Combobox(
            row1, textvariable=self.source_region_var, state="readonly", width=22)
        self.source_region_box.pack(side="left", padx=(3, 8))
        ttk.Label(row1, text="目标星域").pack(side="left")
        self.dest_region_var = tk.StringVar()
        self.dest_region_box = ttk.Combobox(
            row1, textvariable=self.dest_region_var, state="readonly", width=22)
        self.dest_region_box.pack(side="left", padx=(3, 8))
        for label, attr, width in (
            ("销售税 %", "sales_tax_var", 6), ("中介费 %", "broker_fee_var", 6),
            ("ME", "me_var", 5), ("TE", "te_var", 5),
        ):
            ttk.Label(row1, text=label).pack(side="left")
            var = tk.StringVar()
            setattr(self, attr, var)
            ttk.Entry(row1, textvariable=var, width=width).pack(side="left", padx=(3, 8))
        ttk.Label(row1, text="化矿产价").pack(side="left")
        self.material_price_var = tk.StringVar()
        self.material_price_box = ttk.Combobox(
            row1, textvariable=self.material_price_var,
            values=list(MATERIAL_PRICE_LABELS.values()), state="readonly", width=7)
        self.material_price_box.pack(side="left", padx=(3, 8))

        row2 = ttk.Frame(top)
        row2.pack(fill="x", pady=(4, 0))
        ttk.Label(row2, text="搜索物品").pack(side="left")
        self.query_var = tk.StringVar()
        query_entry = ttk.Entry(row2, textvariable=self.query_var, width=22)
        query_entry.pack(side="left", padx=(3, 8))
        query_entry.bind("<Return>", lambda _e: self._start_analysis())
        ttk.Label(row2, text="分类").pack(side="left")
        self.category_var = tk.StringVar(value="全部分类")
        self.category_box = ttk.Combobox(
            row2, textvariable=self.category_var, state="readonly", width=18)
        self.category_box.pack(side="left", padx=(3, 8))
        for label, attr in (("最低量", "min_volume_var"), ("最低价", "min_price_var"),
                            ("最高价", "max_price_var"), ("上限", "limit_var")):
            ttk.Label(row2, text=label).pack(side="left")
            var = tk.StringVar()
            setattr(self, attr, var)
            ttk.Entry(row2, textvariable=var, width=7).pack(side="left", padx=(3, 8))
        self.positive_var = tk.BooleanVar(value=True)
        self.positive_check = ttk.Checkbutton(row2, text="只显示正利润",
                                              variable=self.positive_var)
        self.positive_check.pack(side="left", padx=(0, 8))
        self.exclude_bp_var = tk.BooleanVar(value=True)
        self.exclude_bp_check = ttk.Checkbutton(
            row2, text="排除蓝图/技能", variable=self.exclude_bp_var)
        self.exclude_bp_check.pack(side="left")

        row3 = ttk.Frame(top)
        row3.pack(fill="x", pady=(4, 0))
        self.calc_btn = ttk.Button(row3, text="全部计算", command=self._start_analysis)
        self.calc_btn.pack(side="left")
        self.refresh_btn = ttk.Button(
            row3, text="刷新盘口并计算", command=lambda: self._start_analysis(refresh_market=True))
        self.refresh_btn.pack(side="left", padx=(4, 0))
        self.refresh_prices_btn = ttk.Button(
            row3, text="刷新参考价并计算", command=self._refresh_prices)
        self.refresh_prices_btn.pack(side="left", padx=(4, 0))
        ttk.Button(row3, text="说明", command=self.show_help).pack(side="left", padx=(4, 0))
        self.mode_hint_var = tk.StringVar(value="")
        ttk.Label(row3, textvariable=self.mode_hint_var, foreground="#666"
                  ).pack(side="left", padx=(12, 0))
        self._busy_buttons = [self.calc_btn, self.refresh_btn, self.refresh_prices_btn]

        self.result_container = ttk.Frame(self)
        self.result_container.pack(fill="both", expand=True, padx=8, pady=(0, 3))
        self.result_note_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.result_note_var, foreground="#666"
                  ).pack(anchor="w", padx=10)

        detail = ttk.LabelFrame(self, text="商品详情", padding=(5, 3))
        detail.pack(fill="x", padx=8, pady=(3, 5))
        detail_left = ttk.Frame(detail)
        detail_left.pack(side="left", fill="both", expand=True)
        self.detail_text = tk.Text(detail_left, height=10, wrap="word", state="disabled")
        self.detail_text.pack(fill="both", expand=True)
        self.history_btn = ttk.Button(
            detail, text="查询 30 天历史", command=self._query_history)
        self.history_btn.pack(side="right", anchor="n", padx=(6, 0))
        self._busy_buttons.append(self.history_btn)

        self._build_result_tree()

    def _build_result_tree(self):
        for child in self.result_container.winfo_children():
            child.destroy()
        mode = self._mode_key()
        cols = MODE_COLUMNS.get(mode) or MODE_COLUMNS["price"]
        self._columns = cols
        specs = [(c[0], c[1], c[2], c[3]) for c in cols]
        container, tree = self.make_tree(self.result_container, specs, height=15)
        container.pack(fill="both", expand=True)
        self.result_tree = tree
        self._field_by_key = {c[0]: c[4] for c in cols}
        for key in self._field_by_key:
            tree.heading(key, command=lambda k=key: self._sort_by(k))
        tree.bind("<<TreeviewSelect>>", lambda _e: self._show_detail())
        self._sort_key = None
        self._sort_reverse = True

    # ------------------------------------------------------------------
    # 初始化 / 控件状态
    # ------------------------------------------------------------------
    def _mode_key(self):
        label = self.mode_var.get()
        for key, text in MODE_LABELS.items():
            if text == label:
                return key
        return "price"

    def _mode_changed(self):
        mode = self._mode_key()
        descriptions = {
            "price": "本地价格与盘口；无需输入",
            "trade": "同星域改单：挂买挂卖",
            "haul": "源星域 → 目标星域；自动选择两种买卖方式中利润更高的一种",
            "manufacture": "复用制造排行，扣成品销售税/中介费",
            "reprocess": "按精炼设置连续计算化矿价值",
        }
        self.mode_hint_var.set(descriptions.get(mode, ""))
        self.dest_region_box.configure(state="readonly" if mode == "haul" else "disabled")
        self.me_var.set(self.me_var.get() or "10")
        self.te_var.set(self.te_var.get() or "20")
        self.material_price_box.configure(
            state="readonly" if mode == "reprocess" else "disabled")
        self.positive_check.configure(
            state="normal" if mode != "price" else "disabled")
        self.exclude_bp_check.configure(
            state="normal" if mode in ("price", "trade", "haul") else "disabled")
        self._build_result_tree()
        self._rows = []
        self._row_by_type = {}
        self._set_detail("选择模式与过滤器后点击“全部计算”。")
        self.result_note_var.set("")

    def _load_settings(self):
        # 星域
        self._regions = self.analyzer.regions() if self.analyzer else []
        labels = [r["name"] for r in self._regions]
        self.source_region_box.configure(values=labels)
        self.dest_region_box.configure(values=labels)
        self._region_name_to_id = {r["name"]: r["id"] for r in self._regions}
        self._region_id_to_name = {r["id"]: r["name"] for r in self._regions}
        source_key = self.config.get("analysis_source_region_key") or \
            self.config.get("region_key") or "the_forge"
        dest_key = self.config.get("analysis_dest_region_key") or "domain"
        source = self._region_for_key(source_key)
        dest = self._region_for_key(dest_key)
        if source:
            self.source_region_var.set(source["name"])
        elif labels:
            self.source_region_var.set(labels[0])
        if dest:
            self.dest_region_var.set(dest["name"])
        elif labels:
            self.dest_region_var.set(labels[-1])
        self.sales_tax_var.set("%.3f" % (utils.num(self.config.get("market_sales_tax")) * 100.0))
        self.broker_fee_var.set("%.3f" % (utils.num(self.config.get("market_broker_fee")) * 100.0))
        self.me_var.set(str(utils.num(self.config.get("analysis_me"), 10)))
        self.te_var.set(str(utils.num(self.config.get("analysis_te"), 20)))
        self.limit_var.set(str(utils.as_int(self.config.get("analysis_limit"), 300)))
        self.exclude_bp_var.set(bool(self.config.get("analysis_exclude_blueprints", True)))
        self.material_price_var.set(MATERIAL_PRICE_LABELS.get(
            self.config.get("analysis_material_price_mode") or "buy", "买单"))
        # 分类
        categories = self.analyzer.category_options() if self.analyzer else []
        self._category_name_to_id = {"全部分类": None}
        labels = ["全部分类"]
        for cat in categories:
            label = "%s (%d)" % (cat["name"], cat["count"])
            # 名称可能重复时，避免覆盖映射
            if label in self._category_name_to_id:
                label = "%s#%s (%d)" % (cat["name"], cat["id"], cat["count"])
            self._category_name_to_id[label] = cat["id"]
            labels.append(label)
        self.category_box.configure(values=labels)
        self.category_var.set("全部分类")
        self.mode_box.configure(values=list(MODE_LABELS.values()))
        self.mode_var.set("价格")
        self.positive_var.set(True)

    def _region_for_key(self, key):
        info = cfgmod.REGIONS.get(str(key or "")) or {}
        rid = info.get("id")
        if not rid:
            return None
        for region in self._regions:
            if int(region["id"]) == int(rid):
                return region
        return None

    def _read_settings(self):
        try:
            sales_tax = float(str(self.sales_tax_var.get()).strip() or "0") / 100.0
            broker_fee = float(str(self.broker_fee_var.get()).strip() or "0") / 100.0
        except Exception:
            raise ValueError("销售税和中介费必须是数字（百分数）。")
        if not (0 <= sales_tax <= 1 and 0 <= broker_fee <= 1):
            raise ValueError("销售税/中介费应在 0 到 100 之间。")
        try:
            me = float(str(self.me_var.get()).strip() or "0")
            te = float(str(self.te_var.get()).strip() or "0")
        except Exception:
            raise ValueError("ME/TE 必须是数字。")
        if me < 0 or te < 0:
            raise ValueError("ME/TE 不能为负数。")
        try:
            limit = int(float(str(self.limit_var.get()).strip() or "0"))
        except Exception:
            raise ValueError("上限必须是数字。")
        if limit < 1 or limit > 2000:
            raise ValueError("上限应在 1 到 2000 之间。")
        values = {}
        for label, var, key in (
            ("最低量", self.min_volume_var, "min_volume"),
            ("最低价", self.min_price_var, "min_price"),
            ("最高价", self.max_price_var, "max_price"),
        ):
            try:
                values[key] = float(str(var.get()).replace(",", "").strip() or "0")
            except Exception:
                raise ValueError("%s必须是数字。" % label)
        source_name = self.source_region_var.get()
        dest_name = self.dest_region_var.get()
        source_id = self._region_name_to_id.get(source_name)
        dest_id = self._region_name_to_id.get(dest_name)
        if not source_id:
            raise ValueError("请选择源星域。")
        if not dest_id:
            dest_id = source_id
        return {
            "mode": self._mode_key(),
            "region_id": int(source_id), "dest_region_id": int(dest_id),
            "source_name": source_name, "dest_name": dest_name,
            "query": self.query_var.get().strip(),
            "category_id": self._category_name_to_id.get(self.category_var.get()),
            "min_volume": values["min_volume"], "min_price": values["min_price"],
            "max_price": values["max_price"], "limit": limit,
            "me": me, "te": te, "sales_tax": sales_tax, "broker_fee": broker_fee,
            "exclude_blueprints": bool(self.exclude_bp_var.get()),
            "positive_only": bool(self.positive_var.get()),
            "material_price_mode": MATERIAL_LABEL_TO_MODE.get(
                self.material_price_var.get(), "buy"),
        }

    def _save_settings(self, s):
        self.config["market_sales_tax"] = s["sales_tax"]
        self.config["market_broker_fee"] = s["broker_fee"]
        self.config["analysis_me"] = s["me"]
        self.config["analysis_te"] = s["te"]
        self.config["analysis_limit"] = s["limit"]
        self.config["analysis_exclude_blueprints"] = s["exclude_blueprints"]
        self.config["analysis_material_price_mode"] = s["material_price_mode"]
        source_key = None
        dest_key = None
        for key, info in cfgmod.REGIONS.items():
            if int(info.get("id") or 0) == s["region_id"]:
                source_key = key
            if int(info.get("id") or 0) == s["dest_region_id"]:
                dest_key = key
        if source_key:
            self.config["analysis_source_region_key"] = source_key
        if dest_key:
            self.config["analysis_dest_region_key"] = dest_key
        cfgmod.save_config(self.config)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def _initial_load(self):
        try:
            self.analyzer = ProductAnalyzer(self.store, self.market, self.config)
            self._load_settings()
        except Exception as exc:
            messagebox.showerror("商品分析", str(exc), parent=self)
            self.set_status("商品分析初始化失败。")
            return
        self._mode_changed()
        self._start_analysis()

    def _start_analysis(self, refresh_market=False):
        try:
            s = self._read_settings()
        except ValueError as exc:
            messagebox.showerror("商品分析设置", str(exc), parent=self)
            return
        if self.analyzer is None:
            return
        try:
            self._save_settings(s)
        except Exception as exc:
            messagebox.showerror("保存商品分析设置失败", str(exc), parent=self)
            return
        mode = s["mode"]

        def work():
            if refresh_market:
                # 制造模式由内核的利润排行内部刷新候选成品盘口。
                if mode == "manufacture":
                    pass
            return self.analyzer.analyze(
                mode=mode, query=s["query"], category_id=s["category_id"],
                region_id=s["region_id"], dest_region_id=s["dest_region_id"],
                min_volume=s["min_volume"], min_price=s["min_price"],
                max_price=s["max_price"], limit=s["limit"],
                me=s["me"], te=s["te"],
                exclude_blueprints=s["exclude_blueprints"],
                material_price_mode=s["material_price_mode"],
                positive_only=s["positive_only"], refresh_market=refresh_market,
                sales_tax=s["sales_tax"], broker_fee=s["broker_fee"])

        self.run_async("商品分析计算中…（%s）" % MODE_LABELS.get(mode, mode),
                       work, self._apply_result,
                       on_error=lambda exc: self._analysis_error(exc),
                       on_busy=self._set_busy)

    def _refresh_prices(self):
        try:
            s = self._read_settings()
        except ValueError as exc:
            messagebox.showerror("商品分析设置", str(exc), parent=self)
            return
        if self.analyzer is None or self.market is None:
            return
        try:
            self._save_settings(s)
        except Exception as exc:
            messagebox.showerror("保存商品分析设置失败", str(exc), parent=self)
            return

        def work():
            self.analyzer.refresh_prices()
            return self.analyzer.analyze(
                mode=s["mode"], query=s["query"], category_id=s["category_id"],
                region_id=s["region_id"], dest_region_id=s["dest_region_id"],
                min_volume=s["min_volume"], min_price=s["min_price"],
                max_price=s["max_price"], limit=s["limit"],
                me=s["me"], te=s["te"],
                exclude_blueprints=s["exclude_blueprints"],
                material_price_mode=s["material_price_mode"],
                positive_only=s["positive_only"],
                sales_tax=s["sales_tax"], broker_fee=s["broker_fee"])

        self.run_async("正在刷新调整价/平均价…", work, self._apply_result,
                       on_error=lambda exc: self._analysis_error(exc),
                       on_busy=self._set_busy)

    def _analysis_error(self, exc):
        self.set_status("商品分析失败：%s" % str(exc)[:120])
        messagebox.showerror("商品分析失败", str(exc), parent=self)

    def _set_busy(self, busy):
        state = "disabled" if busy else "normal"
        for button in self._busy_buttons:
            try:
                button.configure(state=state)
            except Exception:
                pass

    def _apply_result(self, result):
        result_mode = result.get("mode")
        if result_mode and result_mode != self._mode_key():
            self.mode_var.set(MODE_LABELS.get(result_mode, "价格"))
            self._mode_changed()
        self._result = result
        self._rows = list(result.get("rows") or [])
        self._row_by_type = {int(row["type_id"]): row for row in self._rows}
        self._build_result_tree()
        tree = self.result_tree
        for row in self._rows:
            vals = []
            for col in self._columns:
                vals.append(_fmt_value(row.get(col[4]), col[5]))
            tree.insert("", "end", iid=str(row["type_id"]),
                        values=tuple(vals))
        # 结果集重新排序时重建了表，默认按结果本身顺序显示
        self.result_note_var.set(
            "模式：%s ｜ 匹配 %d 个 ｜ 显示 %d 个 ｜ 交易量优先 30 日历史，缺失时用当前卖单量"
            % (result.get("mode_label"), result.get("matched", len(self._rows)),
               len(self._rows)))
        if result.get("refresh_note") or result.get("refresh_note") == "":
            note = result.get("refresh_note")
            if note:
                self.result_note_var.set(self.result_note_var.get() + " ｜ " + note)
        self.set_status("商品分析完成：%d 个结果" % len(self._rows))
        if self._rows:
            first = str(self._rows[0]["type_id"])
            if tree.exists(first):
                tree.selection_set(first)
        else:
            self._set_detail("没有匹配结果。可以检查盘口数据是否已刷新、过滤条件或分类。")

    # ------------------------------------------------------------------
    # 排序 / 选中
    # ------------------------------------------------------------------
    def _sort_by(self, key):
        field = self._field_by_key.get(key)
        if not field:
            return
        if self._sort_key == key:
            self._sort_reverse = not self._sort_reverse
        else:
            self._sort_key = key
            # 文本默认升序，数值默认降序
            mode = self._mode_key()
            col = next((c for c in self._columns if c[0] == key), None)
            self._sort_reverse = not (col and col[5] == "text")
        reverse = self._sort_reverse

        def sort_val(row):
            value = row.get(field)
            if value is None:
                return float("-inf") if reverse else ""
            if isinstance(value, (int, float)):
                return float(value)
            return str(value)

        try:
            self._rows.sort(key=sort_val, reverse=reverse)
        except TypeError:
            self._rows.sort(key=lambda row: str(row.get(field) or ""), reverse=reverse)
        tree = self.result_tree
        tree.delete(*tree.get_children())
        for row in self._rows:
            vals = tuple(_fmt_value(row.get(c[4]), c[5]) for c in self._columns)
            tree.insert("", "end", iid=str(row["type_id"]), values=vals)

    def _current_row(self):
        try:
            sel = self.result_tree.selection()
        except Exception:
            return None
        if not sel:
            return None
        try:
            return self._row_by_type.get(int(sel[0]))
        except (TypeError, ValueError):
            return None

    def _set_detail(self, text):
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("1.0", text)
        self.detail_text.configure(state="disabled")

    def _show_detail(self):
        row = self._current_row()
        if not row:
            return
        mode = (self._result or {}).get("mode") or self._mode_key()
        lines = ["%s（ID %s）" % (row.get("name"), row.get("type_id"))]
        if row.get("group_name") or row.get("category_name"):
            lines.append("分类：%s / %s" % (row.get("category_name") or "-",
                                         row.get("group_name") or "-"))
        if mode == "price":
            lines.append("卖单 %s ｜ 买单 %s ｜ 调整价 %s ｜ 平均价 %s ｜ 价差 %s%%"
                         % (utils.isk(row.get("sell")), utils.isk(row.get("buy")),
                            utils.isk(row.get("adjusted")), utils.isk(row.get("average")),
                            "%.2f" % utils.num(row.get("spread_pct"))))
            lines.append("交易量 %s（%s） ｜ 成交天数 %s"
                         % (utils.compact(row.get("volume")), row.get("volume_source"),
                            row.get("active_days") if row.get("active_days") is not None else "-"))
        elif mode == "trade":
            lines.append("买单 %s × (1+中介费) = 成本 %s"
                         % (utils.isk(row.get("buy")), utils.isk(row.get("buy_cost"))))
            lines.append("卖单 %s × (1-销售税-中介费) = 收入 %s"
                         % (utils.isk(row.get("sell")), utils.isk(row.get("sell_revenue"))))
            lines.append("每件利润 %s ｜ 利润率 %s"
                         % (utils.isk(row.get("profit")), utils.pct(row.get("margin"))))
            lines.append("交易量 %s（%s） ｜ 理想日利润（利润×交易量×0.5）%s"
                         % (utils.compact(row.get("volume")), row.get("volume_source"),
                            utils.isk(row.get("ideal_profit"))))
        elif mode == "haul":
            lines.append("路线：%s → %s ｜ 方式：%s"
                         % (row.get("source_region"), row.get("dest_region"),
                            row.get("method")))
            lines.append("源价 %s ｜ 目标价 %s ｜ 源成本 %s ｜ 目标收入 %s"
                         % (utils.isk(row.get("source_price")),
                            utils.isk(row.get("dest_price")),
                            utils.isk(row.get("source_cost")),
                            utils.isk(row.get("dest_revenue"))))
            lines.append("每件利润 %s ｜ 利润率 %s"
                         % (utils.isk(row.get("profit")), utils.pct(row.get("margin"))))
            lines.append("交易量 %s（%s） ｜ 理想日利润（利润×交易量×0.5）%s"
                         % (utils.compact(row.get("volume")), row.get("volume_source"),
                            utils.isk(row.get("ideal_profit"))))
            lines.append("现买挂卖 = 源星域最低卖单直接买，目标星域最低卖单挂单卖；"
                         "挂买现卖 = 源星域最高买单挂单买，目标星域最高买单直接卖。")
        elif mode == "manufacture":
            lines.append("制造成本 %s（材料 %s + 制造费 %s） ｜ ME %s ｜ TE %s"
                         % (utils.isk(row.get("unit_cost")),
                            utils.isk(row.get("material_cost")),
                            utils.isk(row.get("job_cost")),
                            row.get("me"), row.get("te")))
            lines.append("成品价 %s ｜ 扣市场税费后 %s ｜ 每件利润 %s ｜ 利润率 %s"
                         % (utils.isk(row.get("unit_price")),
                            utils.isk(row.get("net_price")),
                            utils.isk(row.get("profit")), utils.pct(row.get("margin"))))
            lines.append("制造时间 %s ｜ 交易量 %s（%s） ｜ 日销量上限利润 %s"
                         % (row.get("time_text"), utils.compact(row.get("volume")),
                            row.get("volume_source"), utils.isk(row.get("ideal_profit"))))
            lines.append("制造成本沿用当前制造价格设置；成品收入按当前价源后扣销售税和中介费。"
                         "日销量上限利润 = 单件利润 × 交易量（未计角色产线数量）。")
        elif mode == "reprocess":
            lines.append("每批数量 %s ｜ 化矿毛值 %s ｜ 销售税后化矿净值 %s"
                         % (row.get("portion_size"), utils.isk(row.get("reprocess_value")),
                            utils.isk(row.get("reprocess_net_value"))))
            lines.append("直买：成本 %s ｜ 利润 %s ｜ 利润率 %s"
                         % (utils.isk(row.get("direct_buy_cost")),
                            utils.isk(row.get("direct_profit")),
                            utils.pct(row.get("direct_margin"))))
            lines.append("收购：成本 %s ｜ 利润 %s ｜ 利润率 %s"
                         % (utils.isk(row.get("buy_order_cost")),
                            utils.isk(row.get("buy_order_profit")),
                            utils.pct(row.get("buy_order_margin"))))
            lines.append("交易量 %s（%s） ｜ 收购理想利润 %s（利润×交易量）"
                         % (utils.compact(row.get("volume")), row.get("volume_source"),
                            utils.isk(row.get("ideal_profit"))))
        if mode != "price" and row.get("active_days") is not None:
            lines.append("30 日窗口内成交天数：%s" % row.get("active_days"))
        self._set_detail("\n".join(lines))
        self._selected_history_type = row.get("type_id")

    # ------------------------------------------------------------------
    # 历史 / 帮助
    # ------------------------------------------------------------------
    def _query_history(self):
        row = self._current_row()
        if not row:
            self.set_status("请先选择一行。")
            return
        region_id = None
        try:
            region_id = int(self._region_name_to_id.get(self.source_region_var.get()) or 0)
        except Exception:
            pass
        if not region_id:
            self.set_status("无法确定当前星域。")
            return
        tid = int(row["type_id"])
        self.set_status("正在拉取 %s 的 30 天历史…" % row.get("name"))

        def work():
            self.market.ensure_history(tid, region_id)
            return self.analyzer.history(tid, region_id, 30)

        def done(rows):
            if not rows:
                self._set_detail(self.detail_text.get("1.0", "end-1c") +
                                 "\n\n本地没有该物品的 30 天成交历史。")
                self.set_status("该物品没有历史成交数据。")
                return
            lines = ["", "近 30 天历史成交（%s）：" % self._region_id_to_name.get(region_id, region_id)]
            for item in rows[:30]:
                lines.append("%s ｜ 均价 %s ｜ 成交量 %s"
                             % (item.get("date"), utils.isk(item.get("average")),
                                utils.compact(item.get("volume"))))
            self._set_detail(self.detail_text.get("1.0", "end-1c") + "\n".join(lines))
            self.set_status("已读取 %d 天历史。" % len(rows))

        self.run_async("读取历史成交…", work, done,
                       on_error=lambda exc: self._analysis_error(exc),
                       on_busy=self._set_busy)

    def show_help(self):
        messagebox.showinfo(
            "商品分析说明",
            "价格：显示当前星域的卖单、买单、调整价、平均价、价差与交易量。\n"
            "倒卖：同星域纯改单，挂买挂卖；理想日利润 = 每件利润 × 交易量 × 0.5。\n"
            "跑商：源星域到目标星域，自动比较“现买挂卖”和“挂买现卖”。\n"
            "制造：使用本地制造利润排行，扣减成品销售税/中介费后计算利润。\n"
            "再生：按当前精炼设置连续计算每单位物品的化矿价值；"
            "产物按“化矿产价”优先估价，缺失时按其它本地价格兜底。\n\n"
            "交易量优先使用最近 30 天有成交记录的日均量；没有历史时使用当前卖单量，"
            "明细中会标明口径。销售税、中介费、ME/TE、分类、搜索、最低量和价格区间"
            "都可以调整。\n\n"
            "盘口需要本地 market_stats 数据。点击“刷新盘口并计算”会按当前筛选范围"
            "刷新前 120 个候选（制造模式由排行榜刷新候选成品）；候选多时可能较慢，"
            "建议先用分类/搜索缩小范围。\n\n"
            "当前尚未迁移原版的置顶窗、关注/自定义过滤、全部计算进度、完整多星域"
            "价格模式，以及详细的角色产线/在售/库存列。",
            parent=self)

    def close(self):
        try:
            self.after_cancel(self._after_id)
        except Exception:
            pass
        super().close()
