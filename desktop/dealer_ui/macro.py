"""宏观经济窗口：吉他制造市场环境与采购价格指数。"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk, messagebox

from app import utils
from app.dealer import macro as macro_service

from .base import DealerWindow


class MacroWindow(DealerWindow):
    def __init__(self, parent, core, config: dict, initial_character_id=None):
        super().__init__(parent, core, config, "宏观经济 · EVE终极商人助手",
                         initial_character_id=initial_character_id, geometry="1400x890")
        self._indices = None
        self._environment = None
        self._busy_buttons = []
        self._after_id = None
        self._index_cards = {}
        self._index_name_to_key = {}
        self._build_ui()
        self._after_id = self.after(200, self._initial_load)

    # ------------------------------------------------------------------
    # 界面
    # ------------------------------------------------------------------
    def _build_ui(self):
        self.add_status_bar(self)
        top = ttk.Frame(self, padding=(8, 6, 8, 2))
        top.pack(fill="x")
        self.recalc_btn = ttk.Button(top, text="重新计算", command=self._run_local)
        self.recalc_btn.pack(side="left")
        self.price_btn = ttk.Button(top, text="刷新参考价并计算",
                                     command=self._refresh_prices)
        self.price_btn.pack(side="left", padx=(4, 0))
        self.sample_btn = ttk.Button(top, text="刷新指数样本并计算",
                                      command=self._refresh_samples)
        self.sample_btn.pack(side="left", padx=(4, 0))
        self._busy_buttons = [self.recalc_btn, self.price_btn, self.sample_btn]
        ttk.Label(top, text="报告星域：吉他（The Forge） ｜ 使用本地缓存；"
                            "制造环境按原版“一般人标准”的主要参数，组件暂不递归拆解。",
                  foreground="#777").pack(side="left", padx=(12, 0))

        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(2, 4))
        self._build_environment_tab()
        self._build_indices_tab()

    def _build_environment_tab(self):
        tab = ttk.Frame(self.notebook)
        self.env_tab = tab
        self.notebook.add(tab, text="制造市场环境")
        cards = ttk.Frame(tab, padding=(4, 6, 4, 2))
        cards.pack(fill="x")
        self.prosperity_var, self.prosperity_sub = self._metric_card(
            cards, "景气度")
        self.profit_space_var, self.profit_space_sub = self._metric_card(
            cards, "本日利润空间")
        self.line_demand_var, self.line_demand_sub = self._metric_card(
            cards, "本日产线需求")
        self.avg_profit_var, self.avg_profit_sub = self._metric_card(
            cards, "平均单线日利润")
        self.env_data_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self.env_data_var, foreground="#666"
                  ).pack(anchor="w", padx=8, pady=(0, 2))

        paned = ttk.Panedwindow(tab, orient="vertical")
        paned.pack(fill="both", expand=True, padx=4, pady=(0, 2))
        cat_frame = ttk.Frame(paned)
        tech_frame = ttk.Frame(paned)
        paned.add(cat_frame, weight=1)
        paned.add(tech_frame, weight=1)
        ttk.Label(cat_frame, text="按产品类别").pack(anchor="w", padx=4, pady=(2, 1))
        container, self.category_tree = self.make_tree(cat_frame, [
            ("name", "分类", 150, "w"),
            ("products", "产品", 60, "e"),
            ("profitable", "有利润", 65, "e"),
            ("prosperity", "景气度", 75, "e"),
            ("profit_space", "利润空间/天", 105, "e"),
            ("line_demand", "产线需求", 80, "e"),
            ("average", "平均单线利润", 105, "e"),
        ], height=8)
        container.pack(fill="both", expand=True, padx=4, pady=(0, 2))
        ttk.Label(tech_frame, text="按科技等级").pack(anchor="w", padx=4, pady=(2, 1))
        container, self.tech_tree = self.make_tree(tech_frame, [
            ("name", "科技等级", 150, "w"),
            ("products", "产品", 60, "e"),
            ("profitable", "有利润", 65, "e"),
            ("prosperity", "景气度", 75, "e"),
            ("profit_space", "利润空间/天", 105, "e"),
            ("line_demand", "产线需求", 80, "e"),
            ("average", "平均单线利润", 105, "e"),
        ], height=7)
        container.pack(fill="both", expand=True, padx=4, pady=(0, 2))

        notes = ttk.LabelFrame(tab, text="口径与数据说明", padding=(5, 3))
        notes.pack(fill="x", padx=6, pady=(0, 4))
        self.env_notes = tk.Text(notes, height=5, wrap="word", state="disabled")
        self.env_notes.pack(fill="x")

    def _metric_card(self, parent, title):
        frame = ttk.LabelFrame(parent, text=title, padding=(6, 2))
        frame.pack(side="left", fill="x", expand=True, padx=(0, 4))
        value = tk.StringVar(value="—")
        sub = tk.StringVar(value="")
        ttk.Label(frame, textvariable=value, font=("Microsoft YaHei UI", 12, "bold")
                  ).pack(anchor="w")
        ttk.Label(frame, textvariable=sub, foreground="#777").pack(anchor="w")
        return value, sub

    def _build_indices_tab(self):
        tab = ttk.Frame(self.notebook)
        self.index_tab = tab
        self.notebook.add(tab, text="采购价格指数")
        cards = ttk.Frame(tab, padding=(4, 6, 4, 2))
        cards.pack(fill="x")
        for spec in macro_service.PRICE_INDEX_GROUPS:
            value, sub = self._metric_card(cards, spec["name"])
            self._index_cards[spec["key"]] = (value, sub)
            self._index_name_to_key[spec["name"]] = spec["key"]

        bar = ttk.Frame(tab, padding=(6, 2, 6, 2))
        bar.pack(fill="x")
        ttk.Label(bar, text="样本明细").pack(side="left")
        self.index_group_var = tk.StringVar()
        self.index_group_box = ttk.Combobox(
            bar, textvariable=self.index_group_var, state="readonly", width=12,
            values=[spec["name"] for spec in macro_service.PRICE_INDEX_GROUPS])
        self.index_group_box.pack(side="left", padx=(4, 10))
        self.index_group_box.bind("<<ComboboxSelected>>",
                                  lambda _e: self._render_index_group())
        self.index_note_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.index_note_var, foreground="#666"
                  ).pack(side="left")
        container, self.index_sample_tree = self.make_tree(tab, [
            ("name", "物品", 160, "w"),
            ("base", "基础价", 85, "e"),
            ("buy", "买单", 85, "e"),
            ("sell", "卖单", 85, "e"),
            ("mid", "中间价", 85, "e"),
            ("volume", "30日成交量", 100, "e"),
            ("weight", "权重", 70, "e"),
            ("index", "样本指数", 85, "e"),
        ], height=9)
        container.pack(fill="both", expand=True, padx=4, pady=(0, 2))
        chart_box = ttk.LabelFrame(tab, text="历史走势（30 天日均价/成交量估算）",
                                   padding=(4, 2))
        chart_box.pack(fill="x", padx=4, pady=(0, 4))
        self.index_canvas = tk.Canvas(chart_box, height=180, bg="white",
                                      highlightthickness=0)
        self.index_canvas.pack(fill="x")
        ttk.Label(
            tab, foreground="#777", wraplength=1320, justify="left",
            text="指数 = Σ(样本成交额权重 × 样本指数)，样本指数 = 当前买卖中间价 / 基础价 × 100。"
                 "当前快照与本地历史快照用于计算涨跌幅；历史走势图优先使用本地 30 天成交历史。"
                 "燃料块基础价按 1000 计；缺盘口时退回调整价/平均价。"
        ).pack(anchor="w", padx=8, pady=(0, 4))

    # ------------------------------------------------------------------
    # 计算
    # ------------------------------------------------------------------
    def _initial_load(self):
        self._run_analysis(False, False, initial=True)

    def _run_local(self):
        self._run_analysis(False, False)

    def _refresh_prices(self):
        self._run_analysis(True, False)

    def _refresh_samples(self):
        ids = macro_service.all_sample_type_ids()
        if not messagebox.askyesno(
                "刷新指数样本",
                "将按吉他查询 %d 个样本的盘口与 30 天成交历史，"
                "请求可能较多，是否继续？" % len(ids), parent=self):
            return
        self._run_analysis(False, True)

    def _run_analysis(self, refresh_prices=False, refresh_samples=False,
                      initial=False):
        if self.market is None:
            self.set_status("当前没有市场数据对象。")
            return

        def work():
            if refresh_prices:
                self.market.ensure_prices(force=True)
            if refresh_samples:
                ids = macro_service.all_sample_type_ids()
                self.market.ensure_market_stats(ids, region_id=macro_service.MACRO_REGION_ID,
                                                force=True)
                for tid in ids:
                    try:
                        self.market.ensure_history(
                            tid, region_id=macro_service.MACRO_REGION_ID, force=True)
                    except Exception:
                        pass
            indices = macro_service.price_indices(
                self.store, self.market, region_id=macro_service.MACRO_REGION_ID,
                record=True)
            environment = macro_service.manufacturing_environment(
                self.store, self.market, self.config,
                region_id=macro_service.MACRO_REGION_ID)
            return {"indices": indices, "environment": environment}

        self.run_async("正在计算宏观经济报告…", work, self._apply_result,
                       on_busy=self._set_busy,
                       on_error=lambda exc: self._analysis_error(exc))

    def _analysis_error(self, exc):
        self.set_status("宏观经济计算失败：%s" % str(exc)[:120])
        messagebox.showerror("宏观经济计算失败", str(exc), parent=self)

    def _apply_result(self, result):
        self._indices = result.get("indices")
        self._environment = result.get("environment")
        self._render_environment()
        self._render_indices()
        self.set_status("宏观经济报告已更新。")

    def _render_environment(self):
        env = self._environment or {}
        metrics = env.get("metrics") or {}
        self.prosperity_var.set(utils.pct(metrics.get("prosperity", 0)))
        self.profit_space_var.set(
            utils.compact(metrics.get("profit_space", 0)) + " ISK/天")
        self.line_demand_var.set("%.1f 条" % utils.num(metrics.get("line_demand")))
        self.avg_profit_var.set(
            utils.compact(metrics.get("average_profit", 0)) + " ISK/天")
        self.prosperity_sub.set(
            "有利润 %s / 计算 %s" % (
                utils.as_int(metrics.get("profitable")),
                utils.as_int(metrics.get("products"))))
        self.profit_space_sub.set("有利润产品合计")
        self.line_demand_sub.set("单条产线满产")
        self.avg_profit_sub.set("有利润产品平均")
        self.env_data_var.set(
            "候选 %s ｜ 可计算 %s ｜ 缺价/缺配方 %s ｜ 目标利润率 > %.0f%%" % (
                utils.as_int(env.get("candidate_count")),
                utils.as_int(env.get("computed_count")),
                utils.as_int(env.get("missing")),
                utils.num(env.get("parameter", {}).get("target_margin")) * 100.0))
        self._fill_metric_tree(self.category_tree, env.get("by_category") or [])
        self._fill_metric_tree(self.tech_tree, env.get("by_tech") or [])
        self._set_text(self.env_notes, "\n".join(env.get("notes") or []))

    def _fill_metric_tree(self, tree, rows):
        tree.delete(*tree.get_children())
        for row in rows:
            tree.insert("", "end", values=(
                row.get("name") or "", row.get("products", 0),
                row.get("profitable", 0),
                utils.pct(row.get("prosperity", 0)),
                utils.compact(row.get("profit_space", 0)),
                "%.1f" % utils.num(row.get("line_demand")),
                utils.compact(row.get("average_profit", 0)),
            ))

    def _render_indices(self):
        indices = (self._indices or {}).get("groups") or []
        for group in indices:
            card = self._index_cards.get(group.get("key"))
            if not card:
                continue
            value, sub = card
            value.set("—" if group.get("index") is None else "%.2f" % group["index"])
            change = group.get("change_pct")
            if change is None:
                sub.set("前日快照：—")
            else:
                sub.set("前日快照：%+.2f%%" % change)
        names = [spec["name"] for spec in macro_service.PRICE_INDEX_GROUPS]
        self.index_group_box.configure(values=names)
        if self.index_group_var.get() not in names:
            self.index_group_var.set(names[0])
        self._render_index_group()

    def _render_index_group(self):
        groups = (self._indices or {}).get("groups") or []
        key = self._index_name_to_key.get(self.index_group_var.get())
        group = next((g for g in groups if g.get("key") == key), None)
        tree = self.index_sample_tree
        tree.delete(*tree.get_children())
        if not group:
            self.index_note_var.set("")
            self._draw_index_chart([])
            return
        for idx, sample in enumerate(group.get("samples") or []):
            tree.insert("", "end", iid="s%d" % idx, values=(
                sample.get("name") or "",
                utils.isk(sample.get("base_price")),
                utils.isk(sample.get("buy")),
                utils.isk(sample.get("sell")),
                utils.isk(sample.get("mid_price")),
                utils.compact(sample.get("volume")),
                "%.2f%%" % utils.num(sample.get("weight")),
                "—" if sample.get("sample_index") is None else
                "%.2f" % sample["sample_index"],
            ))
        self.index_note_var.set(
            "指数 %s ｜ 30日成交额（本地）合计 %s ｜ 历史 %s" % (
                "—" if group.get("index") is None else "%.2f" % group["index"],
                utils.compact(group.get("total_value", 0)),
                "见下方" if key else "—"))
        try:
            series = macro_service.index_history(self.store, key,
                                                 region_id=macro_service.MACRO_REGION_ID,
                                                 days=30)
        except Exception:
            series = []
        self._draw_index_chart(series)

    def _draw_index_chart(self, series):
        canvas = self.index_canvas
        canvas.delete("all")
        w = max(600, int(canvas.winfo_width() or 1000))
        h = max(150, int(canvas.winfo_height() or 180))
        if not series:
            canvas.create_text(w // 2, h // 2, fill="#777",
                               text="本地没有该指数的 30 天历史成交数据")
            return
        left, right, top, bottom = 58, 22, 28, 30
        values = [utils.num(item.get("index")) for item in series]
        low, high = min(values), max(values)
        if abs(high - low) < 1e-9:
            high = low + 1.0
        span = high - low
        low -= span * 0.08
        high += span * 0.08
        if high <= low:
            high = low + 1.0
        plot_w = max(1, w - left - right)
        plot_h = max(1, h - top - bottom)
        for i in range(5):
            y = top + plot_h * i / 4.0
            value = high - (high - low) * i / 4.0
            canvas.create_line(left, y, w - right, y, fill="#eeeeee")
            canvas.create_text(left - 6, y, text="%.1f" % value, anchor="e",
                               fill="#666", font=("Arial", 8))
        points = []
        for i, item in enumerate(series):
            x = left + (plot_w * i / max(1, len(series) - 1))
            y = top + (high - utils.num(item.get("index"))) / (high - low) * plot_h
            points.extend([x, y])
        if len(points) >= 4:
            canvas.create_line(*points, fill="#2e7d32", width=2, smooth=True)
        for i, item in enumerate(series):
            x = left + (plot_w * i / max(1, len(series) - 1))
            y = top + (high - utils.num(item.get("index"))) / (high - low) * plot_h
            if len(series) <= 40:
                canvas.create_oval(x - 2, y - 2, x + 2, y + 2,
                                   fill="#2e7d32", outline="")
        canvas.create_text(w // 2, 12, text="近 %d 天指数（本地成交历史估算）" % len(series),
                           fill="#444", font=("Microsoft YaHei UI", 9))
        if series:
            canvas.create_text(left, h - 12, text=str(series[0].get("date") or ""),
                               anchor="w", fill="#666", font=("Arial", 8))
            canvas.create_text(w - right, h - 12, text=str(series[-1].get("date") or ""),
                               anchor="e", fill="#666", font=("Arial", 8))

    @staticmethod
    def _set_text(widget, text):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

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
        super().close()
