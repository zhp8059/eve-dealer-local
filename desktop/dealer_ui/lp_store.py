"""忠诚点价值窗口：按军团查看 LP 商店报价并估算 ISK/LP。"""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk, messagebox

from app import config as cfgmod
from app import utils
from app.dealer.lp import LPEvaluator, LPStoreService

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


def _fmt_time(ts):
    if not ts:
        return "-"
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(int(ts)))
    except Exception:
        return "-"


class LPStoreWindow(DealerWindow):
    def __init__(self, parent, core, config: dict, initial_character_id=None):
        super().__init__(parent, core, config, "忠诚点价值 · EVE终极商人助手",
                         initial_character_id=initial_character_id, geometry="1360x860")
        self.service = LPStoreService(self.store, self.esi, self.config)
        self.evaluator = LPEvaluator(self.store, self.market, self.config)
        self._current_corp_id = None
        self._selected_offer_id = None
        self._offers = []
        self._computed_rows = []
        self._visible_rows = []
        self._corp_rows = {}
        self._faction_labels = {}
        self._busy_buttons = []
        self._after_id = None
        self._build_ui()
        self._load_price_settings()
        self._after_id = self.after(150, self._initial_load)

    # ------------------------------------------------------------------
    # 界面
    # ------------------------------------------------------------------
    def _build_ui(self):
        self.add_status_bar(self)
        settings = ttk.LabelFrame(self, text="价格设置", padding=(6, 4))
        settings.pack(fill="x", padx=8, pady=(8, 4))
        row = ttk.Frame(settings)
        row.pack(fill="x")
        ttk.Label(row, text="获得商品").pack(side="left")
        self.output_mode_var = tk.StringVar()
        self.output_mode_box = ttk.Combobox(
            row, textvariable=self.output_mode_var, state="readonly", width=8,
            values=list(PRICE_MODE_LABELS.values()))
        self.output_mode_box.pack(side="left", padx=(4, 10))
        ttk.Label(row, text="所需物品").pack(side="left")
        self.required_mode_var = tk.StringVar()
        self.required_mode_box = ttk.Combobox(
            row, textvariable=self.required_mode_var, state="readonly", width=8,
            values=list(PRICE_MODE_LABELS.values()))
        self.required_mode_box.pack(side="left", padx=(4, 10))
        ttk.Label(row, text="销售税 %").pack(side="left")
        self.sales_tax_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.sales_tax_var, width=6).pack(side="left", padx=(3, 10))
        ttk.Label(row, text="中介费 %").pack(side="left")
        self.broker_fee_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.broker_fee_var, width=6).pack(side="left", padx=(3, 10))
        self.recalc_btn = ttk.Button(row, text="重新计算", command=self.recalculate)
        self.recalc_btn.pack(side="left", padx=(0, 4))
        ttk.Button(row, text="说明", command=self.show_help).pack(side="left")
        ttk.Label(row, text="参考价格星域：%s（本地缓存）" % self._price_region_name(),
                  foreground="#777").pack(side="left", padx=(12, 0))
        self._busy_buttons.append(self.recalc_btn)

        paned = ttk.Panedwindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        left = ttk.Frame(paned)
        right = ttk.Frame(paned)
        paned.add(left, weight=1)
        paned.add(right, weight=3)

        corp_frame = ttk.LabelFrame(left, text="军团（有 LP 商店）", padding=(4, 4))
        corp_frame.pack(fill="both", expand=True)
        controls = ttk.Frame(corp_frame)
        controls.pack(fill="x")
        ttk.Label(controls, text="势力").pack(side="left")
        self.faction_var = tk.StringVar(value="全部势力")
        self.faction_box = ttk.Combobox(
            controls, textvariable=self.faction_var, state="readonly", width=15, values=[])
        self.faction_box.pack(side="left", padx=(4, 0))
        self.faction_box.bind("<<ComboboxSelected>>", lambda _e: self._load_corps())
        search_row = ttk.Frame(corp_frame)
        search_row.pack(fill="x", pady=(4, 4))
        self.corp_search_var = tk.StringVar()
        corp_search = ttk.Entry(search_row, textvariable=self.corp_search_var)
        corp_search.pack(side="left", fill="x", expand=True)
        corp_search.bind("<Return>", lambda _e: self._load_corps())
        corp_search.bind("<KeyRelease>", lambda _e: self._load_corps())
        ttk.Button(search_row, text="筛选", width=5,
                   command=self._load_corps).pack(side="left", padx=(4, 0))
        self.corp_tree_frame, self.corp_tree = self.make_tree(
            corp_frame,
            [("name", "军团", 170, "w"), ("faction", "势力", 100, "w"),
             ("ticker", "代码", 45, "w")],
            height=24)
        self.corp_tree_frame.pack(fill="both", expand=True)
        self.corp_tree.bind("<<TreeviewSelect>>", lambda _e: self._on_corp_selected())
        self.corp_count_var = tk.StringVar(value="")
        ttk.Label(corp_frame, textvariable=self.corp_count_var,
                  foreground="#777").pack(anchor="w", pady=(2, 0))

        top = ttk.Frame(right)
        top.pack(fill="x")
        self.refresh_btn = ttk.Button(top, text="刷新商店", command=self.refresh_store)
        self.refresh_btn.pack(side="left")
        self.current_corp_var = tk.StringVar(value="请选择左侧军团")
        ttk.Label(top, textvariable=self.current_corp_var).pack(side="left", padx=(10, 8))
        self.lp_cap_use_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="LP上限", variable=self.lp_cap_use_var,
                        command=self.apply_filters).pack(side="left")
        self.lp_cap_var = tk.StringVar(value="100000")
        lp_entry = ttk.Entry(top, textvariable=self.lp_cap_var, width=10)
        lp_entry.pack(side="left", padx=(3, 8))
        lp_entry.bind("<Return>", lambda _e: self.apply_filters())
        ttk.Label(top, text="搜索物品名").pack(side="left")
        self.offer_search_var = tk.StringVar()
        offer_search = ttk.Entry(top, textvariable=self.offer_search_var, width=22)
        offer_search.pack(side="left", padx=(3, 4))
        offer_search.bind("<Return>", lambda _e: self.apply_filters())
        ttk.Button(top, text="筛选", command=self.apply_filters).pack(side="left")
        self._busy_buttons.append(self.refresh_btn)

        self.offer_state_var = tk.StringVar(value="尚未选择军团。")
        ttk.Label(right, textvariable=self.offer_state_var, foreground="#666"
                  ).pack(anchor="w", pady=(4, 2))

        columns = [
            ("name", "物品", 220, "w"),
            ("kind", "类型", 80, "w"),
            ("quantity", "数量/流程", 80, "e"),
            ("lp", "LP", 80, "e"),
            ("isk", "ISK", 95, "e"),
            ("reqcost", "需求成本", 95, "e"),
            ("mfg", "制造成本", 95, "e"),
            ("income", "收入", 100, "e"),
            ("profit", "利润", 105, "e"),
            ("ratio", "ISK/LP", 85, "e"),
            ("ak", "AK", 45, "e"),
            ("req", "所需物品", 200, "w"),
        ]
        container, self.offer_tree = self.make_tree(right, columns, height=15)
        container.pack(fill="both", expand=True, pady=(0, 3))
        self.offer_tree.tag_configure("profit", foreground="#1a7f37")
        self.offer_tree.tag_configure("loss", foreground="#b42318")
        self.offer_tree.bind("<<TreeviewSelect>>", lambda _e: self.show_selected_detail())

        detail = ttk.LabelFrame(right, text="兑换详情", padding=(5, 3))
        detail.pack(fill="x")
        detail_head = ttk.Frame(detail)
        detail_head.pack(fill="x")
        self.selected_item_var = tk.StringVar(value="选择的兑换商品：-")
        ttk.Label(detail_head, textvariable=self.selected_item_var).pack(side="left")
        self.rate_var = tk.StringVar(value="兑换比率：-")
        ttk.Label(detail_head, textvariable=self.rate_var).pack(side="right")
        self.detail_text = tk.Text(detail, height=9, wrap="word", state="disabled")
        self.detail_text.pack(fill="x", pady=(2, 2))
        ttk.Button(detail, text="复制所需至剪贴板", command=self.copy_requirements
                   ).pack(anchor="e")

    # ------------------------------------------------------------------
    # 初始数据/筛选
    # ------------------------------------------------------------------
    def _price_region_name(self):
        rid = int(self.config.get("region_id") or 10000002)
        for info in cfgmod.REGIONS.values():
            if int(info.get("id") or 0) == rid:
                return info.get("name") or str(rid)
        return str(rid)

    def _initial_load(self):
        try:
            self.service.ensure_npc_data()
            self._load_npc_data()
        except Exception as exc:
            messagebox.showerror("LP 商店数据", str(exc), parent=self)
            self.set_status("无法加载 NPC 军团/势力数据。")
            return
        self.set_status("请选择左侧军团；首次选择会自动从 ESI 拉取该军团的 LP 商店。")

    def _load_npc_data(self):
        all_corps = self.service.corporations(only_lp=True)
        faction_ids = {r.get("faction_id") for r in all_corps if r.get("faction_id")}
        labels = ["全部势力"]
        self._faction_labels = {"全部势力": None}
        for faction in self.service.factions():
            fid = utils.as_int(faction.get("faction_id"))
            if fid not in faction_ids:
                continue
            name = faction.get("name") or faction.get("name_en") or ("势力 %s" % fid)
            if name in self._faction_labels:
                name = "%s (%s)" % (name, fid)
            labels.append(name)
            self._faction_labels[name] = fid
        if any(not r.get("faction_id") for r in all_corps):
            labels.append("无势力")
            self._faction_labels["无势力"] = 0
        self.faction_box.configure(values=labels)
        if self.faction_var.get() not in self._faction_labels:
            self.faction_var.set("全部势力")
        self._load_corps()

    def _load_corps(self):
        selected = self._current_corp_id
        faction_id = self._faction_labels.get(self.faction_var.get())
        query = self.corp_search_var.get().strip()
        try:
            rows = self.service.corporations(faction_id=faction_id, query=query)
        except Exception as exc:
            messagebox.showerror("军团列表", str(exc), parent=self)
            return
        self.corp_tree.delete(*self.corp_tree.get_children())
        self._corp_rows = {}
        for row in rows:
            cid = utils.as_int(row.get("corporation_id"))
            if not cid:
                continue
            self._corp_rows[cid] = row
            self.corp_tree.insert("", "end", iid=str(cid), values=(
                row.get("name") or "",
                row.get("faction_name") or "",
                row.get("ticker") or "",
            ))
        self.corp_count_var.set("共 %d 个军团" % len(self._corp_rows))
        if selected and self.corp_tree.exists(str(selected)):
            self.corp_tree.selection_set(str(selected))
        elif selected and selected not in self._corp_rows:
            self._current_corp_id = None
            self.current_corp_var.set("请选择左侧军团")
            self._offers = []
            self._computed_rows = []
            self._visible_rows = []
            self._selected_offer_id = None
            self._render_offers()
            self.offer_state_var.set("尚未选择军团。")

    # ------------------------------------------------------------------
    # 价格设置
    # ------------------------------------------------------------------
    @staticmethod
    def _mode_label(mode):
        mode = PRICE_ALIASES.get(str(mode or "").strip().lower(), str(mode or "").strip().lower())
        return PRICE_MODE_LABELS.get(mode, "卖单")

    def _load_price_settings(self):
        self.output_mode_var.set(self._mode_label(self.config.get("lp_output_price_mode")))
        self.required_mode_var.set(self._mode_label(self.config.get("lp_required_price_mode")))
        self.sales_tax_var.set("%.3f" % (utils.num(self.config.get("lp_sales_tax")) * 100.0))
        self.broker_fee_var.set("%.3f" % (utils.num(self.config.get("lp_broker_fee")) * 100.0))

    def _read_price_settings(self) -> dict:
        out_label = self.output_mode_var.get()
        req_label = self.required_mode_var.get()
        output_mode = PRICE_LABEL_TO_MODE.get(out_label)
        required_mode = PRICE_LABEL_TO_MODE.get(req_label)
        if not output_mode:
            raise ValueError("获得商品价格口径无效。")
        if not required_mode:
            raise ValueError("所需物品价格口径无效。")
        try:
            sales_pct = float(str(self.sales_tax_var.get()).replace(",", "").strip() or "0")
            broker_pct = float(str(self.broker_fee_var.get()).replace(",", "").strip() or "0")
        except Exception:
            raise ValueError("销售税和中介费必须是数字（百分数）。")
        if sales_pct < 0 or sales_pct > 100 or broker_pct < 0 or broker_pct > 100:
            raise ValueError("销售税/中介费应在 0 到 100 之间。")
        return {
            "output_mode": output_mode,
            "required_mode": required_mode,
            "sales_tax": sales_pct / 100.0,
            "broker_fee": broker_pct / 100.0,
        }

    def recalculate(self):
        try:
            settings = self._read_price_settings()
        except ValueError as exc:
            messagebox.showerror("价格设置", str(exc), parent=self)
            return
        self.config["lp_output_price_mode"] = settings["output_mode"]
        self.config["lp_required_price_mode"] = settings["required_mode"]
        self.config["lp_sales_tax"] = settings["sales_tax"]
        self.config["lp_broker_fee"] = settings["broker_fee"]
        try:
            cfgmod.save_config(self.config)
        except Exception as exc:
            messagebox.showerror("保存设置失败", str(exc), parent=self)
            return
        self._compute_offers()
        self.set_status("价格设置已保存并使用当前报价重新计算。")

    # ------------------------------------------------------------------
    # 军团选择 / 商店读取
    # ------------------------------------------------------------------
    def _selected_corp_id(self):
        sel = self.corp_tree.selection()
        if not sel:
            return None
        try:
            return int(sel[0])
        except (TypeError, ValueError):
            return None

    def _on_corp_selected(self):
        cid = self._selected_corp_id()
        if cid is None or cid == self._current_corp_id:
            return
        self._current_corp_id = cid
        row = self._corp_rows.get(cid) or {}
        self.current_corp_var.set("当前军团：%s%s" % (
            row.get("name") or cid,
            "（%s）" % row.get("faction_name") if row.get("faction_name") else ""))
        self._selected_offer_id = None
        self._offers = self.service.load_offers(cid)
        state = self.service.cached_state(cid)
        if state:
            self._update_state_label(state)
            self._compute_offers()
        elif self._offers:
            self._update_state_label({})
            self._compute_offers()
        else:
            self._computed_rows = []
            self._render_offers()
            self.offer_state_var.set("该军团尚未缓存 LP 商店，正在从 ESI 获取...")
            self._refresh_store(force=False, auto=True)

    def _update_state_label(self, state):
        if not state:
            self.offer_state_var.set("本地已缓存报价（来源：ESI LP 商店）")
            return
        self.offer_state_var.set("报价 %s 条 ｜ 商店更新于 %s" % (
            utils.as_int(state.get("offer_count")), _fmt_time(state.get("fetched_at"))))

    def refresh_store(self):
        self._refresh_store(force=True, auto=False)

    def _refresh_store(self, force=True, auto=False):
        cid = self._current_corp_id
        if cid is None:
            self.set_status("请先选择一个军团。")
            return
        if getattr(self, "_worker", False):
            if not auto:
                messagebox.showinfo("请稍候", "上一个操作还在进行中。", parent=self)
            return

        def work():
            count = self.service.refresh_offers(cid, force=force)
            return {"cid": cid, "count": count}

        def done(result):
            if self._current_corp_id != result.get("cid"):
                return
            self._offers = self.service.load_offers(result["cid"])
            self.offer_state_var.set("报价 %d 条 ｜ 刚刚刷新" % utils.as_int(result.get("count")))
            self._compute_offers()
            self.set_status("已刷新 LP 商店：%d 条报价。" % utils.as_int(result.get("count")))

        self.run_async("正在读取 LP 商店报价...", work, done, on_busy=self._on_busy)

    def _on_busy(self, busy: bool):
        state = "disabled" if busy else "normal"
        for btn in self._busy_buttons:
            try:
                btn.configure(state=state)
            except tk.TclError:
                pass

    # ------------------------------------------------------------------
    # 估值与显示
    # ------------------------------------------------------------------
    def _compute_offers(self):
        if not self._offers:
            self._computed_rows = []
            self._render_offers()
            return
        try:
            settings = self._read_price_settings()
        except ValueError as exc:
            messagebox.showerror("价格设置", str(exc), parent=self)
            return
        try:
            self._computed_rows = self.evaluator.evaluate(
                self._offers, output_mode=settings["output_mode"],
                required_mode=settings["required_mode"],
                sales_tax=settings["sales_tax"], broker_fee=settings["broker_fee"])
        except Exception as exc:
            messagebox.showerror("LP 估值失败", str(exc), parent=self)
            return
        self.apply_filters()

    def apply_filters(self):
        rows = list(self._computed_rows)
        cap = None
        if self.lp_cap_use_var.get():
            raw = str(self.lp_cap_var.get()).replace(",", "").strip()
            try:
                cap = max(0, int(float(raw)))
            except Exception:
                self.set_status("LP 上限必须是数字。")
                return
        query = (self.offer_search_var.get() or "").strip().casefold()
        out = []
        for row in rows:
            if cap is not None and utils.as_int(row.get("lp_cost")) > cap:
                continue
            if query:
                haystack = [str(row.get("name") or ""), str(row.get("kind") or "")]
                for item in row.get("required_items") or []:
                    haystack.append(str(item.get("name") or ""))
                for item in row.get("bp_materials") or []:
                    haystack.append(str(item.get("name") or ""))
                for item in row.get("bp_products") or []:
                    haystack.append(str(item.get("name") or ""))
                if query not in " ".join(haystack).casefold():
                    continue
            out.append(row)
        self._visible_rows = out
        self._render_offers()

    def _render_offers(self):
        selected = self._selected_offer_id
        self.offer_tree.delete(*self.offer_tree.get_children())
        for row in self._visible_rows:
            oid = str(row.get("offer_id"))
            ratio = row.get("profit_per_lp")
            tags = ()
            if row.get("profit") is not None:
                tags = ("profit",) if row.get("profit") >= 0 else ("loss",)
            req_text = "，".join("%s×%s" % (item.get("name"), utils.as_int(item.get("quantity")))
                                 for item in (row.get("required_items") or []))
            self.offer_tree.insert("", "end", iid=oid, tags=tags, values=(
                row.get("name") or "",
                row.get("kind") or "",
                row.get("quantity_label") or "",
                utils.as_int(row.get("lp_cost")),
                utils.compact(row.get("isk_cost")),
                utils.compact(row.get("required_cost")),
                utils.compact(row.get("manufacturing_cost")),
                utils.compact(row.get("income")),
                utils.compact(row.get("profit")),
                utils.isk(ratio) if ratio is not None else
                ("AK" if utils.as_int(row.get("ak_cost")) > 0 else "无LP"),
                utils.as_int(row.get("ak_cost")) or "",
                req_text,
            ))
        if selected and self.offer_tree.exists(str(selected)):
            self.offer_tree.selection_set(str(selected))
            self.show_selected_detail()
        else:
            self._selected_offer_id = None
            self.selected_item_var.set("选择的兑换商品：-")
            self.rate_var.set("兑换比率：-")
            self.set_detail_text("")
        if self._computed_rows:
            self.set_status("显示 %d / %d 条 LP 报价。" % (
                len(self._visible_rows), len(self._computed_rows)))

    def _selected_row(self):
        sel = self.offer_tree.selection()
        if not sel:
            return None
        try:
            oid = int(sel[0])
        except (TypeError, ValueError):
            return None
        for row in self._visible_rows:
            if utils.as_int(row.get("offer_id")) == oid:
                return row
        return None

    def _on_offer_selected(self):
        self.show_selected_detail()

    def show_selected_detail(self):
        row = self._selected_row()
        if not row:
            return
        self._selected_offer_id = utils.as_int(row.get("offer_id"))
        self.selected_item_var.set("选择的兑换商品：%s" % (row.get("name") or ""))
        ratio = row.get("profit_per_lp")
        if ratio is not None:
            self.rate_var.set("兑换比率：%s ISK/LP" % utils.isk(ratio))
        elif utils.as_int(row.get("ak_cost")) > 0:
            self.rate_var.set("兑换比率：需要 AK，未计算")
        else:
            self.rate_var.set("兑换比率：无 LP")
        lines = [
            "合同 #%s ｜ %s ｜ %s" % (row.get("offer_id"), row.get("name"), row.get("kind")),
            "获得：%s ｜ LP %s ｜ ISK %s%s" % (
                row.get("quantity_label"), utils.isk(row.get("lp_cost")),
                utils.isk(row.get("isk_cost")),
                " ｜ AK %d" % utils.as_int(row.get("ak_cost"))
                if utils.as_int(row.get("ak_cost")) else ""),
            "收入 %s ｜ 制造成本 %s ｜ 需求成本 %s ｜ 利润 %s" % (
                utils.isk(row.get("income")), utils.isk(row.get("manufacturing_cost")),
                utils.isk(row.get("required_cost")), utils.isk(row.get("profit"))),
        ]
        if row.get("valuation_note"):
            lines.append("估值说明：%s" % row["valuation_note"])
        if row.get("missing_prices"):
            lines.append("缺少价格：%s" % "、".join(row["missing_prices"][:12]))
        if row.get("bp_products"):
            lines.append("")
            lines.append("制造产出：")
            for item in row["bp_products"]:
                lines.append("  • %s ×%s ｜ 单价 %s ｜ 价值 %s" % (
                    item["name"], utils.as_int(item["quantity"]),
                    utils.isk(item["unit_price"]), utils.isk(item["value"])))
        if row.get("bp_materials"):
            lines.append("")
            lines.append("制造所需：")
            for item in row["bp_materials"]:
                lines.append("  • %s ×%s ｜ 单价 %s ｜ 成本 %s" % (
                    item["name"], utils.as_int(item["quantity"]),
                    utils.isk(item["unit_price"]), utils.isk(item["cost"])))
        if row.get("required_items"):
            lines.append("")
            lines.append("所需物品：")
            for item in row["required_items"]:
                lines.append("  • %s ×%s ｜ 单价 %s ｜ 成本 %s" % (
                    item["name"], utils.as_int(item["quantity"]),
                    utils.isk(item["unit_price"]), utils.isk(item["cost"])))
        lines.append("")
        lines.append("价格口径：获得商品=%s，所需物品=%s，销售税=%.3f%%，中介费=%.3f%%"
                     % (row.get("output_mode"), row.get("required_mode"),
                        utils.num(row.get("sales_tax")) * 100.0,
                        utils.num(row.get("broker_fee")) * 100.0))
        self.set_detail_text("\n".join(lines))

    def set_detail_text(self, text):
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("1.0", text or "")
        self.detail_text.configure(state="disabled")

    def copy_requirements(self):
        row = self._selected_row()
        if not row:
            self.set_status("请先选择一条 LP 报价。")
            return
        lines = []
        for item in row.get("required_items") or []:
            lines.append("%s\t%s" % (item.get("name"), utils.as_int(item.get("quantity"))))
        for item in row.get("bp_materials") or []:
            lines.append("%s\t%s" % (item.get("name"), utils.as_int(item.get("quantity"))))
        if not lines:
            self.set_status("该报价没有所需物品或制造材料。")
            return
        self.copy_text("\n".join(lines))

    def show_help(self):
        messagebox.showinfo(
            "忠诚点价值说明",
            "本模块使用 ESI 公开 LP 商店接口，不需要额外登录 scope。\n\n"
            "1. 左侧选择军团；首次选择会从 ESI 拉取该军团的 LP 商店报价并缓存。\n"
            "2. 价格设置可分别选择“获得商品”和“所需物品”的价格口径，以及销售税、中介费。\n"
            "3. 蓝图类报价按原版约定把报价中的 quantity 当作流程数：用制造产出的市场"
            "价值减去直接制造材料成本，而不是买蓝图本身。\n"
            "4. 所需物品按“所需物品”价格口径计算；获得商品按“获得商品”口径计算。"
            "按买单买入时加中介费，按卖单出售时扣销售税和中介费。\n"
            "5. 默认口径沿用原版：获得商品按买单、所需物品按卖单；可在价格设置中修改。\n"
            "6. 原版中的 LP 余额/军团战斗类型等过滤目前未实现；这里可用 LP 上限过滤报价。\n"
            "7. 本地报价会缓存；点“刷新商店”可强制从 ESI 更新。价格来自本地缓存，"
            "不自动联网刷新。\n\n"
            "原版“所有军团的可兑换物品”和军团搜索/列表汇总尚未完整迁移。",
            parent=self)

    # ------------------------------------------------------------------
    def close(self):
        try:
            self.after_cancel(self._after_id)
        except Exception:
            pass
        super().close()
