"""自定义价格管理：按物品覆盖采购/成品单价。"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk, messagebox

from app import config as cfgmod
from app import utils

from .base import DealerWindow


class CustomPricesWindow(DealerWindow):
    def __init__(self, parent, core, config: dict, initial_character_id=None):
        super().__init__(parent, core, config, "自定义价格 · EVE终极商人助手",
                         initial_character_id=initial_character_id,
                         geometry="1120x720")
        self._search_rows = {}
        self._selected_type_id = None
        self._build_ui()
        self._load_prices()

    def _build_ui(self):
        self.add_status_bar(self)
        ttk.Label(
            self, foreground="#555", wraplength=1060, justify="left",
            text="自定义价格按物品 type_id 覆盖单价，优先于所有价源。"
                 "修改会立即写入当前配置；工业、规划、宏观等模块下次计算时使用新价格。"
        ).pack(anchor="w", padx=8, pady=(8, 4))

        search_row = ttk.Frame(self, padding=(8, 2))
        search_row.pack(fill="x")
        ttk.Label(search_row, text="搜索物品").pack(side="left")
        self.query_var = tk.StringVar()
        self.query_entry = ttk.Entry(search_row, textvariable=self.query_var, width=36)
        self.query_entry.pack(side="left", padx=(4, 6))
        self.query_entry.bind("<Return>", lambda _e: self._search())
        ttk.Button(search_row, text="搜索", command=self._search).pack(side="left")
        ttk.Label(search_row, text="支持中文名、英文名或 type_id；例如 三钛合金 / Tritanium / 34",
                  foreground="#888").pack(side="left", padx=(10, 0))

        container, self.search_tree = self.make_tree(self, [
            ("type_id", "Type ID", 90, "e"),
            ("name", "物品", 300, "w"),
            ("name_en", "英文名", 240, "w"),
        ], height=8)
        container.pack(fill="both", expand=True, padx=8, pady=(4, 2))
        self.search_tree.bind("<<TreeviewSelect>>", lambda _e: self._on_search_select())

        price_row = ttk.Frame(self, padding=(8, 4))
        price_row.pack(fill="x")
        ttk.Label(price_row, text="已选物品").pack(side="left")
        self.selected_var = tk.StringVar(value="（尚未选择）")
        ttk.Label(price_row, textvariable=self.selected_var, foreground="#444",
                  width=44).pack(side="left", padx=(4, 10))
        ttk.Label(price_row, text="单价 ISK").pack(side="left")
        self.price_var = tk.StringVar()
        ttk.Entry(price_row, textvariable=self.price_var, width=18).pack(
            side="left", padx=(4, 6))
        ttk.Button(price_row, text="设置 / 更新", command=self._set_price).pack(side="left")
        ttk.Button(price_row, text="移除所选自定义价", command=self._remove_selected).pack(
            side="left", padx=(4, 0))

        ttk.Label(self, text="当前自定义价格").pack(anchor="w", padx=8, pady=(6, 0))
        container, self.price_tree = self.make_tree(self, [
            ("type_id", "Type ID", 90, "e"),
            ("name", "物品", 360, "w"),
            ("price", "自定义单价 ISK", 180, "e"),
        ], height=10)
        container.pack(fill="both", expand=True, padx=8, pady=(0, 8))

    def _search(self):
        query = self.query_var.get().strip()
        self.search_tree.delete(*self.search_tree.get_children())
        self._search_rows = {}
        if not query:
            self.set_status("请输入物品名称或 type_id。")
            return
        rows = []
        try:
            rows = self.store.search_types(query, limit=80)
            if not rows and query.isdigit():
                row = self.store.type_by_id(int(query))
                if row:
                    rows = [row]
        except Exception as exc:
            self.set_status("搜索失败：%s" % str(exc)[:100])
            return
        for idx, row in enumerate(rows):
            iid = "s%d" % idx
            tid = utils.as_int(row.get("type_id"))
            self._search_rows[iid] = tid
            self.search_tree.insert("", "end", iid=iid, values=(
                tid, row.get("name") or "", row.get("name_en") or ""))
        self.set_status("找到 %d 个物品。" % len(rows))
        if rows:
            self.search_tree.selection_set("s0")
            self.search_tree.focus("s0")
            self._on_search_select()

    def _on_search_select(self):
        selected = self.search_tree.selection()
        if not selected:
            return
        tid = self._search_rows.get(selected[0])
        self._selected_type_id = tid
        row = self.store.type_by_id(tid) if tid else None
        name = (row or {}).get("name") or ("类型 %s" % tid)
        self.selected_var.set("%s (%s)" % (name, tid))
        custom = (self.config.get("custom_prices") or {}).get(str(tid))
        if custom not in (None, ""):
            self.price_var.set(str(custom))

    def _set_price(self):
        tid = self._selected_type_id
        if not tid:
            messagebox.showwarning("未选择物品", "请先从搜索结果中选择一个物品。", parent=self)
            return
        text = self.price_var.get().strip().replace(",", "")
        try:
            price = float(text)
        except Exception:
            messagebox.showwarning("价格无效", "请输入大于 0 的数字。", parent=self)
            return
        if price <= 0:
            messagebox.showwarning("价格无效", "请输入大于 0 的数字。", parent=self)
            return
        prices = self.config.get("custom_prices")
        if not isinstance(prices, dict):
            prices = {}
            self.config["custom_prices"] = prices
        prices[str(tid)] = price
        self._save_config()
        self._load_prices()
        self.set_status("已设置自定义价格：%s = %s ISK" % (tid, utils.isk(price)))

    def _remove_selected(self):
        selected = self.price_tree.selection()
        if not selected:
            messagebox.showinfo("未选择", "请先在下方表格中选择一条自定义价格。", parent=self)
            return
        tid = utils.as_int(selected[0])
        prices = self.config.get("custom_prices")
        if isinstance(prices, dict):
            prices.pop(str(tid), None)
        self._save_config()
        self._load_prices()
        self.set_status("已移除自定义价格：%s" % tid)

    def _save_config(self):
        try:
            cfgmod.save_config(self.config)
            self.set_status("配置已保存到 config.json；新计算立即使用。")
        except Exception as exc:
            self.set_status("写盘失败（本次运行内生效）：%s" % str(exc)[:100])

    def _load_prices(self):
        self.price_tree.delete(*self.price_tree.get_children())
        prices = self.config.get("custom_prices") or {}
        if not isinstance(prices, dict):
            prices = {}
        ids = []
        for key in prices:
            try:
                ids.append(int(key))
            except (TypeError, ValueError):
                continue
        names = self.store.type_names(ids)
        for key in sorted(prices.keys(), key=lambda k: int(k) if str(k).isdigit() else 0):
            try:
                tid = int(key)
            except (TypeError, ValueError):
                continue
            self.price_tree.insert("", "end", iid=str(tid), values=(
                tid, names.get(tid) or ("类型 %s" % tid),
                utils.isk(prices.get(key))))
