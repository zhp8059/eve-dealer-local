"""合同分析窗口：扫描公开蓝图拷贝合同并估算制造成本。"""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk, messagebox

from app import config as cfgmod
from app import utils
from app.dealer.contracts import (
    CATEGORY_ANCIENT,
    CATEGORY_INVENTED,
    CATEGORY_ORIGINAL,
    ContractAnalyzer,
    ContractService,
)

from .base import DealerWindow


CATEGORY_FILTERS = ["全部", CATEGORY_ANCIENT, CATEGORY_INVENTED, CATEGORY_ORIGINAL]


def _fmt_time_short(iso):
    ts = utils.parse_esi_time(iso)
    if not ts:
        return "-"
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(ts))
    except Exception:
        return str(iso)


class ContractWindow(DealerWindow):
    def __init__(self, parent, core, config: dict, initial_character_id=None):
        super().__init__(parent, core, config, "合同分析 · EVE工具集",
                         initial_character_id=initial_character_id, geometry="1380x860")
        self.service = ContractService(self.store, self.esi, self.config)
        self.analyzer = ContractAnalyzer(self.store, self.market, self.config)
        self._analysis_cache = {}
        self._rows = []
        self._visible_rows = []
        self._busy_buttons = []
        self.region_labels = {
            info["name"]: info["id"] for info in cfgmod.REGIONS.values()
        }
        self._build_ui()
        self._after_id = self.after(200, self.refresh_results)

    # ------------------------------------------------------------------
    # 界面
    # ------------------------------------------------------------------
    def _default_region_name(self):
        rid = int(self.config.get("region_id") or 10000002)
        for name, region_id in self.region_labels.items():
            if region_id == rid:
                return name
        names = list(self.region_labels)
        return names[0] if names else ""

    def _price_region_name(self):
        rid = int(self.config.get("region_id") or 10000002)
        for name, region_id in self.region_labels.items():
            if region_id == rid:
                return name
        return str(rid)

    def _build_ui(self):
        self.add_status_bar(self)
        top = ttk.Frame(self, padding=(8, 8, 8, 4))
        top.pack(fill="x")
        ttk.Label(top, text="合同星域").pack(side="left")
        self.region_var = tk.StringVar(value=self._default_region_name())
        self.region_box = ttk.Combobox(
            top, textvariable=self.region_var, values=list(self.region_labels),
            state="readonly", width=31)
        self.region_box.pack(side="left", padx=(4, 10))
        self.region_box.bind("<<ComboboxSelected>>", lambda _e: self.refresh_results())
        self.refresh_btn = ttk.Button(
            top, text="刷新列表并扫描本批", command=self.refresh_list_and_scan)
        self.refresh_btn.pack(side="left", padx=(0, 4))
        self.continue_btn = ttk.Button(
            top, text="继续扫描未处理", command=self.continue_scan)
        self.continue_btn.pack(side="left", padx=(0, 4))
        self.retry_btn = ttk.Button(top, text="重试失败", command=self.retry_failed)
        self.retry_btn.pack(side="left", padx=(0, 4))
        self.reanalyze_btn = ttk.Button(top, text="重新分析", command=self.reanalyze)
        self.reanalyze_btn.pack(side="left", padx=(0, 4))
        self.copy_id_btn = ttk.Button(top, text="复制合同ID", command=self.copy_contract_id)
        self.copy_id_btn.pack(side="left", padx=(0, 4))
        ttk.Button(top, text="说明", command=self.show_help).pack(side="left")
        self._busy_buttons = [self.refresh_btn, self.continue_btn, self.retry_btn,
                              self.reanalyze_btn]

        filt = ttk.Frame(self, padding=(8, 0, 8, 4))
        filt.pack(fill="x")
        ttk.Label(filt, text="类型过滤").pack(side="left")
        self.category_var = tk.StringVar(value="全部")
        self.category_box = ttk.Combobox(
            filt, textvariable=self.category_var, values=CATEGORY_FILTERS,
            state="readonly", width=11)
        self.category_box.pack(side="left", padx=(4, 10))
        self.category_box.bind("<<ComboboxSelected>>", lambda _e: self.apply_filter())
        ttk.Label(filt, text="搜索").pack(side="left")
        self.search_var = tk.StringVar()
        search_entry = ttk.Entry(filt, textvariable=self.search_var, width=36)
        search_entry.pack(side="left", padx=(4, 4))
        search_entry.bind("<Return>", lambda _e: self.apply_filter())
        ttk.Button(filt, text="筛选", command=self.apply_filter).pack(side="left")
        ttk.Label(filt, text="（标题 / 蓝图名 / 合同ID）", foreground="#777"
                  ).pack(side="left", padx=(6, 0))

        summary = ttk.LabelFrame(self, text="扫描状态", padding=(6, 3))
        summary.pack(fill="x", padx=8, pady=(0, 4))
        self.scan_summary_var = tk.StringVar(value="正在读取本地缓存...")
        ttk.Label(summary, textvariable=self.scan_summary_var, justify="left"
                  ).pack(side="left")
        self.price_note_var = tk.StringVar(
            value="参考价格星域：%s（本地物价缓存）" % self._price_region_name())
        ttk.Label(summary, textvariable=self.price_note_var, foreground="#777"
                  ).pack(side="right")

        columns = [
            ("cid", "合同ID", 95, "e"),
            ("title", "合同标题", 200, "w"),
            ("blueprint", "蓝图", 220, "w"),
            ("category", "类型", 80, "w"),
            ("me_te", "ME/TE", 65, "center"),
            ("runs", "总流程", 70, "e"),
            ("price", "合同价", 100, "e"),
            ("materials", "材料成本", 105, "e"),
            ("job", "制造费", 90, "e"),
            ("total", "总成本", 105, "e"),
            ("revenue", "产品价值", 105, "e"),
            ("profit", "利润", 105, "e"),
            ("margin", "利润率", 75, "e"),
            ("comment", "评论", 215, "w"),
            ("expires", "到期", 100, "center"),
        ]
        container, self.tree = self.make_tree(self, columns, height=18)
        container.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        self.tree.tag_configure("profit", foreground="#1a7f37")
        self.tree.tag_configure("loss", foreground="#b42318")
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self.show_selected_detail())
        self.tree.bind("<Double-1>", lambda _e: self.copy_contract_id())

        detail = ttk.LabelFrame(self, text="合同详情", padding=(6, 3))
        detail.pack(fill="x", padx=8, pady=(0, 4))
        self.detail_text = tk.Text(detail, height=7, wrap="word", state="disabled")
        self.detail_text.pack(fill="x")

    # ------------------------------------------------------------------
    # 基本信息
    # ------------------------------------------------------------------
    def _region_id(self):
        return self.region_labels.get(self.region_var.get()) or \
            int(self.config.get("region_id") or 10000002)

    def _update_stats(self):
        region_id = self._region_id()
        stats = self.service.stats(region_id)
        last = stats.get("last_listed_at")
        last_text = ""
        if last:
            try:
                last_text = " ｜ 列表更新 " + time.strftime(
                    "%m-%d %H:%M", time.localtime(int(last)))
            except Exception:
                last_text = ""
        self.scan_summary_var.set(
            "候选 %d ｜ 已扫描 %d ｜ 未处理 %d ｜ 失败 %d ｜ 蓝图合同 %d%s"
            % (stats.get("candidates", 0), stats.get("scanned", 0),
               stats.get("pending", 0), stats.get("failed", 0),
               stats.get("bpc_contracts", 0), last_text))

    def _on_busy(self, busy: bool):
        state = "disabled" if busy else "normal"
        for btn in self._busy_buttons:
            try:
                btn.configure(state=state)
            except tk.TclError:
                pass
        try:
            self.region_box.configure(state="disabled" if busy else "readonly")
        except tk.TclError:
            pass

    def show_help(self):
        batch = max(1, utils.as_int(self.config.get("contract_scan_batch"), 80))
        messagebox.showinfo(
            "合同分析说明",
            "本模块只看公开合同中的蓝图拷贝（BPC）。\n\n"
            "公开合同列表一个星域可能有数万条，因此程序只用标题关键词"
            "（Blueprint、BPC、蓝图、拷贝、复制等）预筛候选合同，再分批拉取"
            "这些合同的物品列表。标题里没有这些关键词的蓝图合同会被漏掉。\n\n"
            "操作：先点「刷新列表并扫描本批」；剩余合同用「继续扫描未处理」"
            "分批完成。每批默认 %d 条，可在 config.json 的 contract_scan_batch 调整。\n\n"
            "分类：\n"
            "• 挖坟任务：势力/死亡空间等，评论为「蓝图成本占总成本比例」；\n"
            "• 发明获得：T2/T3 等，评论为「约发明成本比例」；\n"
            "• 原本拷贝：有原本图的 T1 拷贝，评论为「约原图价比例」。\n\n"
            "价格为本地物价缓存，不自动联网刷新；制造成本会应用设置中的手动"
                 "建筑减免，但不读取具体建筑/改装件。发明成本的评论计 SDE 发明材料"
                 "与费用，并在设置页选择发明解码器时计入其成本/成功率/流程修正；"
                 "仍不含 T1 拷贝成本。\n"
            "本模块使用公开合同接口，不需要新增 ESI scope。" % batch,
            parent=self)

    # ------------------------------------------------------------------
    # 结果读取与分析
    # ------------------------------------------------------------------
    def _cache_key(self, contract):
        return (utils.as_int(contract.get("contract_id")),
                utils.as_int(contract.get("items_scanned_at")),
                utils.num(contract.get("price")))

    def refresh_results(self):
        region_id = self._region_id()
        try:
            stats = self.service.stats(region_id)
            scanned = self.service.list_scanned(region_id)
        except Exception as exc:
            messagebox.showerror("读取合同失败", str(exc), parent=self)
            return
        self._update_stats()
        rows = []
        for entry in scanned:
            contract = entry.get("contract") or {}
            key = self._cache_key(contract)
            if key in self._analysis_cache:
                row = self._analysis_cache[key]
            else:
                try:
                    row = self.analyzer.analyze_contract(contract, entry.get("items") or [])
                except Exception as exc:
                    utils.log("合同分析失败 #%s：%s", contract.get("contract_id"), exc)
                    row = None
                self._analysis_cache[key] = row
            if row:
                rows.append(row)
        rows.sort(key=lambda r: (r.get("profit_rate") is not None,
                                 r.get("profit_rate") if r.get("profit_rate") is not None
                                 else -1e9), reverse=True)
        self._rows = rows
        self.apply_filter()
        if not rows:
            self.set_detail_text(
                "还没有可分析的蓝图拷贝合同。\n"
                "请先点击上方「刷新列表并扫描本批」。首次使用会先抓取所选星域的"
                "公开合同列表，再拉取候选合同的物品列表；The Forge 等大星域首次"
                "刷新可能需要一些时间。")
            self.set_status("本地缓存中没有已扫描的蓝图合同。")
        else:
            self.set_status("已分析 %d 个包含蓝图拷贝的合同。" % len(rows))

    def apply_filter(self):
        category = self.category_var.get()
        query = (self.search_var.get() or "").strip().casefold()
        selected_id = self._selected_contract_id()
        self.tree.delete(*self.tree.get_children())
        visible = []
        for row in self._rows:
            if category and category != "全部" and category not in (row.get("categories") or []):
                continue
            if query:
                haystack = " ".join([
                    str(row.get("title") or ""),
                    str(row.get("blueprint_names") or ""),
                    str(row.get("contract_id") or ""),
                    str(row.get("comment") or ""),
                ]).casefold()
                if query not in haystack:
                    continue
            visible.append(row)
            tags = ()
            if row.get("profit") is not None:
                tags = ("profit",) if row.get("profit") >= 0 else ("loss",)
            self.tree.insert("", "end", iid=str(row.get("contract_id")), tags=tags, values=(
                row.get("contract_id"),
                row.get("title") or "",
                row.get("blueprint_names") or "",
                row.get("category") or "",
                row.get("me_te") or "",
                row.get("runs") or 0,
                utils.compact(row.get("contract_price")),
                utils.compact(row.get("material_cost")),
                utils.compact(row.get("job_cost")),
                utils.compact(row.get("total_cost")),
                utils.compact(row.get("revenue")),
                utils.compact(row.get("profit")),
                (utils.pct(row.get("profit_rate")) if row.get("profit_rate") is not None
                 else "-"),
                row.get("comment") or "",
                _fmt_time_short(row.get("date_expired")),
            ))
        self._visible_rows = visible
        if selected_id is not None and self.tree.exists(str(selected_id)):
            self.tree.selection_set(str(selected_id))
        elif visible:
            # 不自动选中，避免用户还没看列表就被详情框挡住视线；只是保持滚动位置。
            pass
        if not visible:
            self.show_selected_detail()
        self.set_status("显示 %d / %d 个蓝图合同。" % (len(visible), len(self._rows)))

    def _selected_contract_id(self):
        selection = self.tree.selection()
        if not selection:
            return None
        try:
            return int(selection[0])
        except (ValueError, TypeError):
            return None

    def close(self):
        try:
            self.after_cancel(self._after_id)
        except Exception:
            pass
        super().close()

    def _selected_row(self):
        cid = self._selected_contract_id()
        if cid is None:
            return None
        for row in self._visible_rows:
            if int(row.get("contract_id") or 0) == cid:
                return row
        return None

    def show_selected_detail(self):
        row = self._selected_row()
        if not row:
            return
        lines = [
            "合同 #%s ｜ %s" % (row.get("contract_id"), row.get("title") or "(无标题)"),
            "类型：%s ｜ 价格：%s ISK ｜ 到期：%s ｜ 内容：%d 张 BPC / %d 行普通物品"
            % (row.get("type") or "-", utils.isk(row.get("contract_price")),
               row.get("date_expired") or "-", utils.as_int(row.get("bpc_count")),
               utils.as_int(row.get("other_item_count"))),
            "合计：材料 %s ｜ 制造费 %s ｜ 总成本 %s ｜ 产品价值 %s ｜ 利润 %s (%s)"
            % (utils.isk(row.get("material_cost")), utils.isk(row.get("job_cost")),
               utils.isk(row.get("total_cost")), utils.isk(row.get("revenue")),
               utils.isk(row.get("profit")),
               utils.pct(row.get("profit_rate")) if row.get("profit_rate") is not None else "-"),
            "评论：%s" % (row.get("comment") or "-"),
            "",
            "蓝图明细：",
        ]
        for bp in row.get("blueprints") or []:
            lines.append(
                "  • %s ｜ %s ｜ ME %s / TE %s ｜ %d 张 × %d 流程"
                % (bp.get("name"), bp.get("category"), bp.get("me"), bp.get("te"),
                   utils.as_int(bp.get("copies")), utils.as_int(bp.get("runs"))))
            lines.append(
                "      材料 %s ｜ 制造费 %s ｜ 产品价值 %s ｜ 耗时 %s"
                % (utils.isk(bp.get("material_cost")), utils.isk(bp.get("job_cost")),
                   utils.isk(bp.get("revenue")),
                   utils.fmt_duration(bp.get("time_seconds"))))
        if row.get("other_item_count"):
            lines.append("")
            lines.append("提示：该合同还包含普通物品；以上利润只计算了蓝图部分。")
        self.set_detail_text("\n".join(lines))

    def set_detail_text(self, text):
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("1.0", text or "")
        self.detail_text.configure(state="disabled")

    def copy_contract_id(self):
        cid = self._selected_contract_id()
        if cid is None:
            self.set_status("请先选择一条合同。")
            return
        self.copy_text(str(cid))

    # ------------------------------------------------------------------
    # 扫描/分析操作
    # ------------------------------------------------------------------
    def refresh_list_and_scan(self):
        region_id = self._region_id()
        batch = max(1, utils.as_int(self.config.get("contract_scan_batch"), 80))
        region_name = self.region_var.get()

        def progress(done, total, ok, errors, bpc):
            self._ui(lambda d=done, t=total, o=ok, e=errors, b=bpc: self.set_progress(
                d, t, "扫描合同物品 %d/%d（成功 %d，失败 %d，含蓝图 %d）"
                % (d, t, o, e, b)))

        def work():
            refresh = self.service.refresh_region(region_id)
            self._ui(lambda: self.set_status(
                "列表已刷新，共 %d 条公开合同，候选 %d 条；开始扫描物品..."
                % (refresh.get("total", 0), refresh.get("candidates", 0))))
            scan = self.service.scan_pending(region_id, limit=batch, progress=progress)
            return {"refresh": refresh, "scan": scan}

        def done(result):
            self.refresh_results()
            scan = result.get("scan") or {}
            self.set_status(
                "扫描完成：本次 %d 条，成功 %d，失败 %d；未处理 %d 条。"
                % (scan.get("scanned", 0), scan.get("ok", 0),
                   scan.get("errors", 0), scan.get("pending_remaining", 0)))

        self.run_async(
            "正在刷新 %s 的公开合同列表（大星域可能需数十秒）..." % region_name,
            work, done, on_busy=self._on_busy)

    def continue_scan(self):
        region_id = self._region_id()
        batch = max(1, utils.as_int(self.config.get("contract_scan_batch"), 80))
        region_name = self.region_var.get()

        def progress(done, total, ok, errors, bpc):
            self._ui(lambda d=done, t=total, o=ok, e=errors, b=bpc: self.set_progress(
                d, t, "扫描合同物品 %d/%d（成功 %d，失败 %d，含蓝图 %d）"
                % (d, t, o, e, b)))

        def work():
            scan = self.service.scan_pending(region_id, limit=batch, progress=progress)
            return {"scan": scan}

        def done(result):
            self.refresh_results()
            scan = result.get("scan") or {}
            self.set_status(
                "扫描完成：本次 %d 条，成功 %d，失败 %d；未处理 %d 条。"
                % (scan.get("scanned", 0), scan.get("ok", 0),
                   scan.get("errors", 0), scan.get("pending_remaining", 0)))

        self.run_async("正在扫描 %s 未处理的候选合同..." % region_name,
                       work, done, on_busy=self._on_busy)

    def retry_failed(self):
        region_id = self._region_id()
        try:
            count = self.service.retry_failed(region_id)
        except Exception as exc:
            messagebox.showerror("重试失败", str(exc), parent=self)
            return
        self._update_stats()
        self.set_status("已把 %d 条失败合同重新加入待处理列表。" % count)

    def reanalyze(self):
        self._analysis_cache.clear()
        self.analyzer = ContractAnalyzer(self.store, self.market, self.config)
        self.refresh_results()
        self.set_status("已用当前本地物价缓存重新分析。")
