"""资产财富 / 订单窗口。

对应原版 EVE_Dealer 的「资产财富」模块：
- 资产分布（库存/生产/订单/现金/PLEX/蓝图）
- 历史记录（每日快照 + 简易折线图）
- 钱与订单（现金和当前订单统计）
- 订单详情（当前订单，可设置订单成本）
- 供销历史（按订单历史估算）
- 有效成交（按订单历史估算）
"""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

from app import utils
from app.dealer.orders import OrdersData
from app.dealer.wealth import WealthData

from .base import DealerWindow


PRICE_MODES = {
    "平均价": "average",
    "调整价": "adjusted",
    "卖单": "sell",
    "买单": "buy",
}

STATE_LABELS = {
    "active": "当前",
    "expired": "过期",
    "cancelled": "撤销",
    "completed": "完成",
    "failed": "失败",
}


def _fmt_qty(value) -> str:
    try:
        return format(int(value), ",d")
    except Exception:
        return "-"


def _fmt_ts(ts) -> str:
    if not ts:
        return "-"
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(int(ts)))
    except Exception:
        return "-"


def _state_label(state) -> str:
    return STATE_LABELS.get(str(state or ""), str(state or "-"))


class AssetWealthWindow(DealerWindow):
    def __init__(self, parent, core, config: dict, initial_character_id=None):
        super().__init__(parent, core, config, "资产财富 · EVE终极商人助手",
                         initial_character_id=initial_character_id,
                         geometry="1240x780")
        self.orders_data = OrdersData(core.store, core.esi, config)
        self.wealth_data = WealthData(core.store, core.market, config)
        self._chars = {}
        self._order_location_names = {}
        self._history_snapshots = []
        self._valuation = None
        self._order_rows = {}
        self._action_buttons = []
        self._build_ui()
        self._populate_characters()
        self._load_local()

    # ------------------------------------------------------------------
    # 构建界面
    # ------------------------------------------------------------------
    def _build_ui(self):
        top = ttk.Frame(self, padding=(8, 6))
        top.pack(side="top", fill="x")
        row1 = ttk.Frame(top)
        row1.pack(fill="x")
        ttk.Label(row1, text="人物").pack(side="left")
        self.char_var = tk.StringVar(value="（未登录）")
        self.char_box = ttk.Combobox(row1, textvariable=self.char_var,
                                     width=24, state="readonly")
        self.char_box.pack(side="left", padx=(4, 10))
        self.char_box.bind("<<ComboboxSelected>>", lambda _e: self._load_local())
        self.refresh_assets_btn = ttk.Button(row1, text="刷新资产/当前订单",
                                             command=self.refresh_assets)
        self.refresh_assets_btn.pack(side="left", padx=2)
        self.refresh_history_btn = ttk.Button(row1, text="刷新订单历史",
                                              command=self.refresh_order_history)
        self.refresh_history_btn.pack(side="left", padx=2)
        self.cash_btn = ttk.Button(row1, text="设置现金", command=self.set_cash)
        self.cash_btn.pack(side="left", padx=2)
        self._action_buttons = [self.refresh_assets_btn, self.refresh_history_btn,
                                self.cash_btn]

        row2 = ttk.Frame(top)
        row2.pack(fill="x", pady=(5, 0))
        ttk.Label(row2, text="估值价").pack(side="left")
        self.price_mode_var = tk.StringVar(value="平均价")
        self.price_mode_box = ttk.Combobox(row2, textvariable=self.price_mode_var,
                                           values=list(PRICE_MODES), width=8,
                                           state="readonly")
        self.price_mode_box.pack(side="left", padx=(4, 10))
        ttk.Label(row2, text="折扣").pack(side="left")
        self.discount_var = tk.StringVar(value="1.0")
        ttk.Entry(row2, textvariable=self.discount_var, width=6).pack(side="left", padx=(4, 10))
        self.revalue_btn = ttk.Button(row2, text="重新估值", command=self.revalue)
        self.revalue_btn.pack(side="left", padx=2)
        ttk.Label(row2, text="历史窗口").pack(side="left", padx=(14, 0))
        self.days_var = tk.StringVar(value="7")
        self.days_box = ttk.Combobox(row2, textvariable=self.days_var,
                                     values=["7", "30", "90", "全部"],
                                     width=6, state="readonly")
        self.days_box.pack(side="left", padx=(4, 10))
        self.days_box.bind("<<ComboboxSelected>>", lambda _e: self._load_local())
        self._action_buttons.append(self.revalue_btn)

        self.add_status_bar(self)
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(0, 4))

        self._build_assets_tab()
        self._build_history_tab()
        self._build_money_tab()
        self._build_orders_tab()
        self._build_sales_tab()
        self._build_fills_tab()

    def _summary_cards(self, parent, var_map, items):
        grid = ttk.Frame(parent, padding=(6, 4))
        grid.pack(fill="x")
        for idx, (key, label) in enumerate(items):
            r, c = divmod(idx, 4)
            card = ttk.Frame(grid, padding=(8, 4))
            card.grid(row=r, column=c, sticky="nsew", padx=4, pady=3)
            ttk.Label(card, text=label, foreground="#666").pack(anchor="w")
            bold = key == "total"
            ttk.Label(card, textvariable=var_map[key],
                      font=("Microsoft YaHei UI", 11, "bold" if bold else "normal")
                      ).pack(anchor="w")
            grid.columnconfigure(c, weight=1)
        return grid

    def _build_assets_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="资产分布")
        keys = ["cash", "inventory", "orders", "production", "plex", "blueprint", "total"]
        self.asset_summary_vars = {k: tk.StringVar(value="-") for k in keys}
        self._summary_cards(tab, self.asset_summary_vars, [
            ("cash", "现金（手动/导入）"),
            ("inventory", "库存物资"),
            ("orders", "订单（卖单价值）"),
            ("production", "生产物资"),
            ("plex", "金库/PLEX"),
            ("blueprint", "蓝图"),
            ("total", "总资产"),
        ])
        self.asset_note_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self.asset_note_var,
                  foreground="#666").pack(anchor="w", padx=10)
        columns = [
            ("name", "物品", 260, "w"),
            ("qty", "数量", 80, "e"),
            ("price", "单价", 100, "e"),
            ("value", "估值", 130, "e"),
            ("bucket", "分类", 110, "w"),
            ("group", "市场分组", 170, "w"),
            ("category", "类别", 140, "w"),
        ]
        container, self.asset_tree = self.make_tree(tab, columns, height=16)
        container.pack(fill="both", expand=True, padx=8, pady=(2, 8))
        self.asset_tree.bind("<Double-1>", lambda _e: self._copy_tree_name(self.asset_tree))

    def _build_history_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="历史记录")
        bar = ttk.Frame(tab, padding=(8, 4))
        bar.pack(fill="x")
        ttk.Button(bar, text="删除选中日期", command=self.delete_selected_snapshot
                   ).pack(side="left")
        self.history_info_var = tk.StringVar(value="每天保留最新一次资产快照。")
        ttk.Label(bar, textvariable=self.history_info_var,
                  foreground="#666").pack(side="left", padx=10)
        self.history_canvas = tk.Canvas(tab, height=180, background="#ffffff",
                                        highlightthickness=1, highlightbackground="#ccc")
        self.history_canvas.pack(fill="x", padx=8, pady=(2, 4))
        self.history_canvas.bind("<Configure>", lambda _e: self._draw_history_chart())
        columns = [
            ("date", "日期", 100, "w"),
            ("total", "总资产", 120, "e"),
            ("inventory", "库存", 110, "e"),
            ("production", "生产", 110, "e"),
            ("orders", "订单", 110, "e"),
            ("cash", "现金", 110, "e"),
            ("plex", "PLEX", 110, "e"),
            ("blueprint", "蓝图", 110, "e"),
        ]
        container, self.history_tree = self.make_tree(tab, columns, height=10)
        container.pack(fill="both", expand=True, padx=8, pady=(0, 8))

    def _build_money_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="钱与订单")
        keys = ["cash", "sell", "buy", "count"]
        self.money_vars = {k: tk.StringVar(value="-") for k in keys}
        self._summary_cards(tab, self.money_vars, [
            ("cash", "现金"), ("sell", "当前卖单价值"),
            ("buy", "当前买单占用"), ("count", "当前订单数"),
        ])
        self.money_note_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self.money_note_var,
                  foreground="#666").pack(anchor="w", padx=10)
        columns = [
            ("name", "物品", 270, "w"),
            ("sell_qty", "卖单数量", 100, "e"),
            ("sell_value", "卖单价值", 140, "e"),
            ("buy_qty", "买单数量", 100, "e"),
            ("buy_value", "买单价值", 140, "e"),
            ("count", "订单数", 80, "e"),
        ]
        container, self.money_tree = self.make_tree(tab, columns, height=16)
        container.pack(fill="both", expand=True, padx=8, pady=(2, 8))
        self.money_tree.bind("<Double-1>", lambda _e: self._copy_tree_name(self.money_tree))

    def _build_orders_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="订单详情")
        bar = ttk.Frame(tab, padding=(8, 4))
        bar.pack(fill="x")
        ttk.Button(bar, text="设置选中订单成本", command=self.set_selected_order_cost
                   ).pack(side="left")
        self.orders_info_var = tk.StringVar(value="成本按订单号保存；刷新订单不会丢失。")
        ttk.Label(bar, textvariable=self.orders_info_var,
                  foreground="#666").pack(side="left", padx=10)
        columns = [
            ("name", "物品", 240, "w"),
            ("side", "方向", 60, "w"),
            ("price", "价格", 90, "e"),
            ("total", "总量", 70, "e"),
            ("remain", "剩余", 70, "e"),
            ("location", "地点", 200, "w"),
            ("expires", "到期", 130, "w"),
            ("cost", "成本", 90, "e"),
            ("margin", "利润率", 80, "e"),
            ("state", "状态", 70, "w"),
        ]
        container, self.order_tree = self.make_tree(tab, columns, height=18)
        container.pack(fill="both", expand=True, padx=8, pady=(2, 8))
        self.order_tree.tag_configure("profit", foreground="#1a7f37")
        self.order_tree.tag_configure("loss", foreground="#b42318")
        self.order_tree.bind("<Double-1>", lambda _e: self._copy_tree_name(self.order_tree))

    def _build_sales_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="供销历史")
        self.sales_note_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self.sales_note_var,
                  foreground="#666").pack(anchor="w", padx=10, pady=(6, 0))
        columns = [
            ("name", "物品", 280, "w"),
            ("qty", "估算成交数量", 120, "e"),
            ("revenue", "成交额", 130, "e"),
            ("cost", "成本", 130, "e"),
            ("profit", "利润", 130, "e"),
            ("orders", "订单数", 80, "e"),
        ]
        container, self.sales_tree = self.make_tree(tab, columns, height=18)
        container.pack(fill="both", expand=True, padx=8, pady=(2, 8))
        self.sales_tree.bind("<Double-1>", lambda _e: self._copy_tree_name(self.sales_tree))

    def _build_fills_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="有效成交")
        self.fills_note_var = tk.StringVar(value="按订单历史的 volume_total-volume_remain 估算卖出数量。")
        ttk.Label(tab, textvariable=self.fills_note_var,
                  foreground="#666").pack(anchor="w", padx=10, pady=(6, 0))
        columns = [
            ("name", "物品", 240, "w"),
            ("state", "状态", 70, "w"),
            ("total", "总量", 70, "e"),
            ("remain", "剩余", 70, "e"),
            ("sold", "估算成交", 80, "e"),
            ("price", "价格", 90, "e"),
            ("amount", "金额", 120, "e"),
            ("issued", "发出时间", 130, "w"),
            ("cost", "成本", 90, "e"),
        ]
        container, self.fills_tree = self.make_tree(tab, columns, height=18)
        container.pack(fill="both", expand=True, padx=8, pady=(2, 8))

    # ------------------------------------------------------------------
    # 人物
    # ------------------------------------------------------------------
    def _populate_characters(self):
        chars = self.store.public_characters()
        self._chars = {}
        labels = []
        initial = self.initial_character_id
        if not initial:
            active = self.store.active_character()
            if active:
                initial = active["character_id"]
        selected = None
        for row in chars:
            label = row.get("name") or "角色 %s" % row.get("character_id")
            if label in self._chars:
                label = "%s [%s]" % (label, row.get("character_id"))
            self._chars[label] = row
            labels.append(label)
            if row.get("character_id") == initial:
                selected = label
        if selected is None and labels:
            selected = labels[0]
        self.char_box["values"] = labels
        self.char_var.set(selected or "（未登录）")
        if not labels:
            self.set_status("请先在主窗口「登录 EVE」授权角色，再回到这里刷新资产。")
        self._set_action_state(bool(labels))

    def _selected_character_id(self):
        row = self._chars.get(self.char_var.get())
        return row.get("character_id") if row else None

    @staticmethod
    def _scope(character_id):
        return "char:%s" % int(character_id)

    def _set_action_state(self, enabled: bool):
        state = "normal" if enabled and not self._worker else "disabled"
        for btn in self._action_buttons:
            try:
                btn.configure(state=state)
            except tk.TclError:
                pass

    def _on_busy(self, busy: bool):
        for btn in getattr(self, "_action_buttons", []):
            try:
                btn.configure(state="disabled" if busy else "normal")
            except tk.TclError:
                pass

    # ------------------------------------------------------------------
    # 读取本地数据并刷新界面
    # ------------------------------------------------------------------
    def _price_mode(self):
        return PRICE_MODES.get(self.price_mode_var.get(), "average")

    def _discount(self):
        try:
            value = float(self.discount_var.get().strip() or "1")
        except Exception:
            value = 1.0
        return utils.clamp(value, 0.0, 10.0)

    def _days(self):
        raw = self.days_var.get()
        if raw == "全部":
            return None
        try:
            return int(raw)
        except Exception:
            return 7

    def _loc_name(self, location_id):
        lid = int(location_id or 0)
        return (self._order_location_names.get(lid)
                or self._order_location_names.get(str(lid))
                or "地点 %s" % lid)

    def _load_local(self):
        cid = self._selected_character_id()
        if cid is None:
            self._clear_views()
            return
        scope = self._scope(cid)
        try:
            valuation = self.wealth_data.valuation(scope, self._price_mode(), self._discount())
        except Exception as exc:
            self.set_status("重算资产失败：%s" % exc)
            return
        self._valuation = valuation
        self._refresh_asset_view(valuation)
        self._refresh_history_view()
        self._refresh_money_view(cid, valuation)
        self._refresh_orders_view(cid)
        self._refresh_sales_view(cid)
        self._refresh_fills_view(cid)

    def _clear_views(self):
        for tree in (self.asset_tree, self.history_tree, self.money_tree,
                     self.order_tree, self.sales_tree, self.fills_tree):
            try:
                tree.delete(*tree.get_children())
            except tk.TclError:
                pass
        for var in list(self.asset_summary_vars.values()) + list(self.money_vars.values()):
            var.set("-")
        for var in (self.asset_note_var, self.money_note_var, self.sales_note_var,
                    self.fills_note_var, self.history_info_var, self.orders_info_var):
            var.set("")
        self._history_snapshots = []
        try:
            self.history_canvas.delete("all")
            self._draw_history_chart()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 资产分布
    # ------------------------------------------------------------------
    def _refresh_asset_view(self, valuation):
        s = valuation.get("summary") or {}
        self.asset_summary_vars["cash"].set(utils.compact(s.get("cash")))
        self.asset_summary_vars["inventory"].set(utils.compact(s.get("inventory_value")))
        self.asset_summary_vars["orders"].set(utils.compact(s.get("orders_value")))
        self.asset_summary_vars["production"].set(utils.compact(s.get("production_value")))
        self.asset_summary_vars["plex"].set(utils.compact(s.get("plex_value")))
        self.asset_summary_vars["blueprint"].set(utils.compact(s.get("blueprint_value")))
        self.asset_summary_vars["total"].set(utils.compact(s.get("total_value")))
        mode_label = self.price_mode_var.get()
        note = valuation.get("price_note") or ""
        if s.get("cash_source"):
            note += "  现金来源：%s" % s.get("cash_source")
        self.asset_note_var.set("按「%s」估值，折扣 %.2f。%s" % (
            mode_label, valuation.get("discount", 1.0), note))
        tree = self.asset_tree
        tree.delete(*tree.get_children())
        rows = valuation.get("rows") or []
        for idx, row in enumerate(rows[:2000]):
            tree.insert("", "end", iid="asset-%s-%s" % (row.get("type_id"), idx), values=(
                row.get("name") or "",
                _fmt_qty(row.get("quantity")),
                utils.isk(row.get("unit_price")),
                utils.isk(row.get("value")),
                row.get("bucket_label") or row.get("bucket") or "",
                row.get("group_name") or "",
                row.get("category_name") or "",
            ))

    # ------------------------------------------------------------------
    # 历史记录
    # ------------------------------------------------------------------
    def _refresh_history_view(self):
        cid = self._selected_character_id()
        if cid is None:
            return
        self._history_snapshots = self.wealth_data.history(self._scope(cid))
        tree = self.history_tree
        tree.delete(*tree.get_children())
        for snap in self._history_snapshots:
            tree.insert("", "end", iid=snap.get("snapshot_date"),
                        values=(
                            snap.get("snapshot_date") or "",
                            utils.compact(snap.get("total_value")),
                            utils.compact(snap.get("inventory_value")),
                            utils.compact(snap.get("production_value")),
                            utils.compact(snap.get("orders_value")),
                            utils.compact(snap.get("cash")),
                            utils.compact(snap.get("plex_value")),
                            utils.compact(snap.get("blueprint_value")),
                        ))
        self.history_info_var.set("每天保留最新一次资产快照；共 %d 天。" % len(self._history_snapshots))
        self._draw_history_chart()

    def _draw_history_chart(self):
        canvas = getattr(self, "history_canvas", None)
        if canvas is None:
            return
        try:
            canvas.delete("all")
            w = max(canvas.winfo_width(), 600)
            h = max(canvas.winfo_height(), 160)
            snaps = self._history_snapshots
            if not snaps:
                canvas.create_text(w / 2, h / 2, text="暂无历史快照",
                                   fill="#777", font=("Microsoft YaHei UI", 10))
                return
            values = [utils.num(s.get("total_value")) for s in snaps]
            labels = [s.get("snapshot_date") or "" for s in snaps]
            lo = min(values)
            hi = max(values)
            if hi == lo:
                hi = lo + 1
            left, right, top, bottom = 64, 18, 14, 26
            plot_w = max(10, w - left - right)
            plot_h = max(10, h - top - bottom)
            def xy(i, v):
                x = left if len(values) == 1 else left + plot_w * i / (len(values) - 1)
                y = top + plot_h * (1 - (v - lo) / (hi - lo))
                return x, y
            canvas.create_line(left, top + plot_h, left + plot_w, top + plot_h, fill="#999")
            points = []
            for i, v in enumerate(values):
                points.extend(xy(i, v))
            canvas.create_line(*points, fill="#2f7ed8", width=2, smooth=False)
            for i, v in enumerate(values):
                x, y = xy(i, v)
                canvas.create_oval(x - 2, y - 2, x + 2, y + 2, fill="#2f7ed8", outline="")
            canvas.create_text(left - 6, top, text=utils.compact(hi), anchor="e", fill="#555")
            canvas.create_text(left - 6, top + plot_h, text=utils.compact(lo),
                               anchor="e", fill="#555")
            if labels:
                canvas.create_text(left, h - 8, text=labels[0], anchor="w", fill="#555")
                if len(labels) > 1:
                    canvas.create_text(left + plot_w, h - 8, text=labels[-1],
                                       anchor="e", fill="#555")
        except tk.TclError:
            pass

    def delete_selected_snapshot(self):
        cid = self._selected_character_id()
        if cid is None:
            return
        sel = self.history_tree.selection()
        if not sel:
            messagebox.showinfo("删除历史", "请先在历史记录表里选择日期。", parent=self)
            return
        date = str(sel[0])
        if not messagebox.askyesno("删除历史", "删除 %s 的资产快照？" % date, parent=self):
            return
        self.store.delete_asset_snapshot(self._scope(cid), date)
        self._load_local()

    # ------------------------------------------------------------------
    # 钱与订单
    # ------------------------------------------------------------------
    def _refresh_money_view(self, cid, valuation):
        s = valuation.get("summary") or {}
        os_ = self.orders_data.summary(cid)
        self.money_vars["cash"].set(utils.compact(s.get("cash")))
        self.money_vars["sell"].set(utils.compact(os_.get("sell_value")))
        self.money_vars["buy"].set(utils.compact(os_.get("buy_value")))
        self.money_vars["count"].set(str(os_.get("count") or 0))
        self.money_note_var.set("现金来源：%s；订单统计来自 ESI 当前订单。" % (
            s.get("cash_source") or "未设置"))
        merged = {}
        for side, rows in (("sell", os_.get("sell_by_type") or []),
                           ("buy", os_.get("buy_by_type") or [])):
            for row in rows:
                key = row.get("type_id")
                item = merged.setdefault(key, {
                    "type_id": key, "name": row.get("name"), "sell_qty": 0,
                    "sell_value": 0.0, "buy_qty": 0, "buy_value": 0.0, "count": 0,
                })
                if side == "sell":
                    item["sell_qty"] += utils.as_int(row.get("volume"))
                    item["sell_value"] += utils.num(row.get("value"))
                else:
                    item["buy_qty"] += utils.as_int(row.get("volume"))
                    item["buy_value"] += utils.num(row.get("value"))
                item["count"] += utils.as_int(row.get("count"))
        tree = self.money_tree
        tree.delete(*tree.get_children())
        for idx, row in enumerate(sorted(merged.values(),
                                         key=lambda r: -(r["sell_value"] + r["buy_value"]))):
            tree.insert("", "end", iid="money-%s-%s" % (row.get("type_id"), idx), values=(
                row.get("name") or "",
                _fmt_qty(row.get("sell_qty")),
                utils.isk(row.get("sell_value")),
                _fmt_qty(row.get("buy_qty")),
                utils.isk(row.get("buy_value")),
                str(row.get("count") or 0),
            ))

    # ------------------------------------------------------------------
    # 订单详情
    # ------------------------------------------------------------------
    def _refresh_orders_view(self, cid):
        rows = self.orders_data.list_orders(cid, active=True)
        if rows:
            ids = [r.get("location_id") for r in rows if r.get("location_id")]
            try:
                self._order_location_names.update(self.store.location_names(ids))
            except Exception:
                pass
        self._order_rows = {utils.as_int(r.get("order_id")): r for r in rows}
        tree = self.order_tree
        tree.delete(*tree.get_children())
        for row in rows:
            order_id = utils.as_int(row.get("order_id"))
            price = utils.num(row.get("price"))
            cost = row.get("cost")
            margin = None
            tags = ()
            if cost is not None:
                cost = utils.num(cost)
                if cost > 0:
                    margin = (price - cost) / cost
                    tags = ("profit",) if margin >= 0 else ("loss",)
            tree.insert("", "end", iid=str(order_id), tags=tags, values=(
                row.get("name") or "",
                "买单" if row.get("is_buy_order") else "卖单",
                utils.isk(price),
                _fmt_qty(row.get("volume_total")),
                _fmt_qty(row.get("volume_remain")),
                self._loc_name(row.get("location_id")),
                _fmt_ts(row.get("expires_ts")),
                utils.isk(cost) if cost is not None else "",
                utils.pct(margin) if margin is not None else "",
                _state_label(row.get("state")),
            ))
        self.orders_info_var.set("当前订单 %d 条。成本按订单号保存；刷新订单不会丢失。" % len(rows))

    # ------------------------------------------------------------------
    # 供销历史 / 有效成交
    # ------------------------------------------------------------------
    def _refresh_sales_view(self, cid):
        days = self._days()
        summary = self.orders_data.sales_summary(cid, days=days)
        self.sales_note_var.set("历史窗口：%s。%s" % (
            "全部" if days is None else "%d 天" % days, summary.get("note") or ""))
        tree = self.sales_tree
        tree.delete(*tree.get_children())
        for idx, row in enumerate(summary.get("rows") or []):
            profit = row.get("profit")
            tree.insert("", "end", iid="sale-%s-%s" % (row.get("type_id"), idx), values=(
                row.get("name") or "",
                _fmt_qty(row.get("quantity")),
                utils.isk(row.get("revenue")),
                utils.isk(row.get("cost")) if row.get("cost_known") else "-",
                utils.isk(profit) if profit is not None else "-",
                str(row.get("order_count") or 0),
            ))

    def _refresh_fills_view(self, cid):
        days = self._days()
        rows = self.orders_data.list_order_history(cid, days=days)
        rows = [r for r in rows if not r.get("is_buy_order")]
        self.fills_note_var.set(
            "历史窗口：%s；只显示卖单，估算成交 = volume_total - volume_remain。"
            % ("全部" if days is None else "%d 天" % days))
        tree = self.fills_tree
        tree.delete(*tree.get_children())
        shown = 0
        for row in rows:
            sold = max(0, utils.as_int(row.get("volume_total"))
                       - utils.as_int(row.get("volume_remain")))
            if sold <= 0:
                continue
            tree.insert("", "end", iid="fill-%s" % row.get("order_id"), values=(
                row.get("name") or "",
                _state_label(row.get("state")),
                _fmt_qty(row.get("volume_total")),
                _fmt_qty(row.get("volume_remain")),
                _fmt_qty(sold),
                utils.isk(row.get("price")),
                utils.isk(utils.num(row.get("price")) * sold),
                _fmt_ts(row.get("issued_ts")),
                utils.isk(row.get("cost")) if row.get("cost") is not None else "",
            ))
            shown += 1
            if shown >= 2000:
                break

    # ------------------------------------------------------------------
    # 操作
    # ------------------------------------------------------------------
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

    def _resolve_order_locations(self, cid):
        locs = []
        for row in self.store.character_orders(cid):
            if row.get("location_id"):
                locs.append(int(row["location_id"]))
        locs = sorted(set(locs))
        if not locs:
            return {}
        names = {}
        try:
            names.update(self.data.location_names(locs))
        except Exception:
            pass
        try:
            names.update(self.store.location_names(locs))
        except Exception:
            pass
        structs = [i for i in locs if i >= 1_000_000_000_000 and i not in names]
        if structs:
            try:
                names.update(self.data.resolve_structures(structs, character_id=cid))
            except Exception:
                pass
        return names

    def refresh_assets(self):
        cid = self._selected_character_id()
        if cid is None:
            messagebox.showinfo("未登录", "请先在主窗口登录 EVE。", parent=self)
            return
        mode = self._price_mode()
        discount = self._discount()
        scope = self._scope(cid)

        def work():
            errors = []
            try:
                price_result = self.market.ensure_prices()
                if not price_result.get("ok"):
                    errors.append("物价更新：%s" % price_result.get("message"))
            except Exception as exc:
                errors.append("物价更新：%s" % exc)
            asset_ok = order_ok = False
            try:
                asset_result = self.data.fetch_character_assets(cid)
                asset_ok = True
            except Exception as exc:
                asset_result = None
                errors.append("资产刷新：%s" % exc)
            try:
                order_result = self.orders_data.fetch_character_orders(cid)
                order_ok = True
            except Exception as exc:
                order_result = None
                errors.append("当前订单刷新：%s" % exc)
            try:
                location_names = self._resolve_order_locations(cid)
            except Exception:
                location_names = {}
            valuation = self.wealth_data.valuation(scope, mode, discount)
            saved = False
            if asset_ok and order_ok:
                self.wealth_data.save_snapshot(scope, valuation=valuation)
                saved = True
            return {"errors": errors, "assets": asset_result, "orders": order_result,
                    "valuation": valuation, "location_names": location_names,
                    "saved": saved}

        self.run_async("正在刷新资产、当前订单与物价...", work,
                       self._after_refresh_assets, on_busy=self._on_busy)

    def _after_refresh_assets(self, result):
        self._order_location_names.update(result.get("location_names") or {})
        text = "刷新完成。"
        if result.get("assets") is not None:
            text += " 资产 %d 件；" % utils.as_int(result["assets"].get("count"))
        if result.get("orders") is not None:
            text += " 当前订单 %d 条；" % utils.as_int(result["orders"].get("count"))
        if result.get("saved"):
            text += " 已记录今日资产快照。"
        self.set_status(text)
        self._load_local()
        if result.get("errors"):
            messagebox.showwarning(
                "部分数据未刷新",
                "\n".join(result["errors"]),
                parent=self)

    def refresh_order_history(self):
        cid = self._selected_character_id()
        if cid is None:
            messagebox.showinfo("未登录", "请先在主窗口登录 EVE。", parent=self)
            return
        def work():
            return self.orders_data.fetch_order_history(cid)
        def done(result):
            self.set_status("订单历史刷新完成：%d 条。" % utils.as_int(result.get("count")))
            self._load_local()
        self.run_async("正在刷新订单历史...", work, done, on_busy=self._on_busy)

    def revalue(self):
        self._load_local()
        self.set_status("已按当前估值模式重新计算。")

    def set_cash(self):
        cid = self._selected_character_id()
        if cid is None:
            return
        scope = self._scope(cid)
        current = self.wealth_data.cash(scope).get("cash") or 0
        raw = simpledialog.askstring(
            "设置现金", "输入当前现金（ISK），留空清除：", parent=self,
            initialvalue=("" if not current else str(int(current))))
        if raw is None:
            return
        raw = raw.strip()
        try:
            value = 0.0 if raw == "" else float(raw.replace(",", ""))
        except Exception:
            messagebox.showerror("输入错误", "请输入数字。", parent=self)
            return
        self.wealth_data.set_cash(scope, value, source="manual")
        self._load_local()
        self.set_status("已设置现金：%s" % utils.isk(value))

    def set_selected_order_cost(self):
        sel = self.order_tree.selection()
        if not sel:
            messagebox.showinfo("订单成本", "请先选择一条当前订单。", parent=self)
            return
        order_id = int(sel[0])
        row = self._order_rows.get(order_id) or {}
        current = row.get("cost")
        cur_text = "" if current is None else str(int(utils.num(current)))
        raw = simpledialog.askstring(
            "订单成本",
            "物品：%s\n输入每单位成本（ISK），留空清除：" % (row.get("name") or ""),
            parent=self, initialvalue=cur_text)
        if raw is None:
            return
        raw = raw.strip()
        try:
            cost = None if raw == "" else float(raw.replace(",", ""))
        except Exception:
            messagebox.showerror("输入错误", "请输入数字。", parent=self)
            return
        self.store.set_order_cost(order_id, cost)
        self._load_local()
        self.set_status("订单成本已更新。")
