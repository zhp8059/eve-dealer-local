"""军团总监窗口：军团工业、建筑燃料、月矿与军团钱包。"""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk, messagebox

from app import utils
from app.dealer import corp as corp_service
from app.inventory import JOB_STATUS_LABELS

from .base import DealerWindow


class CorpDirectorWindow(DealerWindow):
    MINING_SCOPE = "esi-industry.read_corporation_mining.v1"
    WALLET_SCOPE = "esi-wallet.read_corporation_wallets.v1"
    MINING_SCOPES = (MINING_SCOPE, WALLET_SCOPE)

    def __init__(self, parent, core, config: dict, initial_character_id=None):
        super().__init__(parent, core, config, "军团总监 · EVE终极商人助手",
                         initial_character_id=initial_character_id, geometry="1400x880")
        self._corp_options = []
        self._corp_by_label = {}
        self._corp_by_id = {}
        self._corp_id = None
        self._viewer_character_id = None
        self._viewer_by_label = {}
        self._fuel_types = []
        self._fuel_by_label = {}
        self._structure_rows = {}
        self._viewer_scopes = set()
        self._mining_data = {}
        self._mining_observers = {}
        self._wallet_balances = []
        self._wallet_data = {}
        self._loading = True
        self._busy_buttons = []
        self._after_id = None
        self._build_ui()
        self._after_id = self.after(150, self._initial_load)

    # ------------------------------------------------------------------
    # 界面
    # ------------------------------------------------------------------
    def _build_ui(self):
        self.add_status_bar(self)
        top = ttk.Frame(self, padding=(8, 6, 8, 2))
        top.pack(fill="x")
        ttk.Label(top, text="军团").pack(side="left")
        self.corp_var = tk.StringVar()
        self.corp_box = ttk.Combobox(
            top, textvariable=self.corp_var, state="readonly", width=32)
        self.corp_box.pack(side="left", padx=(4, 10))
        self.corp_box.bind("<<ComboboxSelected>>", self._on_corp_selected)
        ttk.Label(top, text="读取角色").pack(side="left")
        self.viewer_var = tk.StringVar()
        self.viewer_box = ttk.Combobox(
            top, textvariable=self.viewer_var, state="readonly", width=20)
        self.viewer_box.pack(side="left", padx=(4, 10))
        self.viewer_box.bind("<<ComboboxSelected>>", self._on_viewer_selected)
        self.refresh_btn = ttk.Button(
            top, text="刷新军团数据", command=self._refresh_corp_data)
        self.refresh_btn.pack(side="left")
        ttk.Label(top, text="（项目 / 蓝图 / 库存 / 建筑）", foreground="#777"
                  ).pack(side="left", padx=(6, 0))
        self._busy_buttons = [self.refresh_btn]

        self.overview_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.overview_var, foreground="#555",
                  wraplength=1360, justify="left").pack(anchor="w", padx=10)

        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(2, 4))
        self._build_jobs_tab()
        self._build_structures_tab()
        self._build_mining_tab()
        self._build_wallet_tab()
        self._build_extra_tab()

    def _build_jobs_tab(self):
        tab = ttk.Frame(self.notebook)
        self.jobs_tab = tab
        self.notebook.add(tab, text="产线占用")
        self.jobs_summary_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self.jobs_summary_var, foreground="#555"
                  ).pack(anchor="w", padx=6, pady=(4, 2))
        paned = ttk.Panedwindow(tab, orient="vertical")
        paned.pack(fill="both", expand=True)
        top = ttk.Frame(paned)
        bottom = ttk.Frame(paned)
        paned.add(top, weight=1)
        paned.add(bottom, weight=2)
        ttk.Label(top, text="设施汇总").pack(anchor="w", padx=4, pady=(2, 0))
        container, self.facility_tree = self.make_tree(top, [
            ("facility", "设施", 260, "w"),
            ("jobs", "项目", 60, "e"),
            ("runs", "总流程", 75, "e"),
            ("activities", "活动", 150, "w"),
            ("statuses", "状态", 150, "w"),
        ], height=7)
        container.pack(fill="both", expand=True, padx=4, pady=(0, 2))
        ttk.Label(bottom, text="项目明细").pack(anchor="w", padx=4, pady=(2, 0))
        container, self.job_tree = self.make_tree(bottom, [
            ("status", "状态", 65, "center"),
            ("activity", "活动", 75, "w"),
            ("product", "产品", 170, "w"),
            ("blueprint", "蓝图", 170, "w"),
            ("runs", "流程", 65, "e"),
            ("facility", "设施", 220, "w"),
            ("remaining", "剩余", 85, "e"),
            ("end", "完成时间", 120, "w"),
        ], height=12)
        container.pack(fill="both", expand=True, padx=4, pady=(0, 2))

    def _build_structures_tab(self):
        tab = ttk.Frame(self.notebook)
        self.structures_tab = tab
        self.notebook.add(tab, text="建筑燃料")
        bar = ttk.Frame(tab, padding=(4, 4, 4, 2))
        bar.pack(fill="x")
        ttk.Label(bar, text="燃料块").pack(side="left")
        self.fuel_var = tk.StringVar()
        self.fuel_box = ttk.Combobox(
            bar, textvariable=self.fuel_var, state="readonly", width=24)
        self.fuel_box.pack(side="left", padx=(4, 10))
        self.fuel_box.bind("<<ComboboxSelected>>", lambda _e: self._load_structures())
        self.fuel_summary_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.fuel_summary_var, foreground="#555"
                  ).pack(side="left")
        container, self.structure_tree = self.make_tree(tab, [
            ("name", "建筑", 175, "w"),
            ("type", "类型", 120, "w"),
            ("system", "星系", 90, "w"),
            ("state", "状态", 65, "center"),
            ("expires", "燃料到期", 130, "w"),
            ("remaining", "剩余", 85, "e"),
            ("services", "在线服务", 75, "center"),
            ("fuel", "燃料/天", 85, "e"),
            ("cost", "费用/天", 95, "e"),
        ], height=10)
        container.pack(fill="both", expand=True, padx=4, pady=(2, 2))
        self.structure_tree.bind("<<TreeviewSelect>>", lambda _e: self._show_structure_detail())
        detail = ttk.LabelFrame(tab, text="建筑详情", padding=(5, 3))
        detail.pack(fill="x", padx=4, pady=(0, 4))
        self.structure_detail = tk.Text(detail, height=10, wrap="word", state="disabled")
        self.structure_detail.pack(fill="x")

    def _build_mining_tab(self):
        tab = ttk.Frame(self.notebook)
        self.mining_tab = tab
        self.notebook.add(tab, text="月矿周期")
        bar = ttk.Frame(tab, padding=(4, 4, 4, 2))
        bar.pack(fill="x")
        self.mining_summary_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.mining_summary_var, foreground="#555"
                  ).pack(side="left")
        self.mining_refresh_btn = ttk.Button(
            bar, text="刷新月矿", command=self._refresh_mining)
        self.mining_refresh_btn.pack(side="right")
        self._busy_buttons.append(self.mining_refresh_btn)
        self.mining_scope_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self.mining_scope_var, foreground="#777"
                  ).pack(anchor="w", padx=6)
        paned = ttk.Panedwindow(tab, orient="vertical")
        paned.pack(fill="both", expand=True, padx=4, pady=(2, 2))
        top = ttk.Frame(paned)
        bottom = ttk.Frame(paned)
        paned.add(top, weight=1)
        paned.add(bottom, weight=2)
        ttk.Label(top, text="提取周期").pack(anchor="w", padx=4, pady=(1, 0))
        container, self.mining_extraction_tree = self.make_tree(top, [
            ("structure", "建筑", 170, "w"),
            ("moon", "卫星", 120, "w"),
            ("start", "提取开始", 125, "w"),
            ("chunk", "到达时间", 125, "w"),
            ("decay", "自然衰减", 125, "w"),
            ("remaining", "剩余", 85, "e"),
            ("size", "块大小", 90, "e"),
        ], height=7)
        container.pack(fill="both", expand=True, padx=4, pady=(0, 2))
        ttk.Label(bottom, text="观察者 / 开采明细").pack(anchor="w", padx=4, pady=(1, 0))
        container, self.mining_observer_tree = self.make_tree(bottom, [
            ("observer", "观察者", 115, "w"),
            ("structure", "建筑", 170, "w"),
            ("type", "类型", 80, "w"),
            ("updated", "最近更新", 125, "w"),
            ("rows", "明细行", 65, "e"),
            ("quantity", "开采数量", 95, "e"),
        ], height=6)
        container.pack(fill="both", expand=True, padx=4, pady=(0, 2))
        self.mining_observer_tree.bind(
            "<<TreeviewSelect>>", lambda _e: self._show_mining_detail())
        self.mining_detail = tk.Text(bottom, height=6, wrap="word", state="disabled")
        self.mining_detail.pack(fill="x", padx=4, pady=(0, 3))

    def _build_wallet_tab(self):
        tab = ttk.Frame(self.notebook)
        self.wallet_tab = tab
        self.notebook.add(tab, text="军团钱包")
        bar = ttk.Frame(tab, padding=(4, 4, 4, 2))
        bar.pack(fill="x")
        ttk.Label(bar, text="钱包分区").pack(side="left")
        self.wallet_division_var = tk.StringVar(value="1")
        self.wallet_division_box = ttk.Combobox(
            bar, textvariable=self.wallet_division_var, state="readonly",
            width=8, values=tuple(str(i) for i in range(1, 8)))
        self.wallet_division_box.pack(side="left", padx=(4, 10))
        self.wallet_division_box.bind(
            "<<ComboboxSelected>>", lambda _e: self._load_wallet_division())
        self.wallet_refresh_btn = ttk.Button(
            bar, text="刷新钱包", command=self._refresh_wallet)
        self.wallet_refresh_btn.pack(side="right")
        self._busy_buttons.append(self.wallet_refresh_btn)
        self.wallet_summary_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.wallet_summary_var, foreground="#555"
                  ).pack(side="left", padx=(6, 0))
        self.wallet_scope_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self.wallet_scope_var, foreground="#777"
                  ).pack(anchor="w", padx=6)
        ttk.Label(tab, text="余额").pack(anchor="w", padx=4, pady=(2, 0))
        container, self.wallet_balance_tree = self.make_tree(tab, [
            ("division", "分区", 80, "center"),
            ("balance", "余额", 180, "e"),
        ], height=4)
        container.pack(fill="x", padx=4, pady=(0, 2))
        ttk.Label(tab, text="日志").pack(anchor="w", padx=4, pady=(2, 0))
        container, self.wallet_journal_tree = self.make_tree(tab, [
            ("date", "时间", 125, "w"),
            ("type", "类型", 120, "w"),
            ("amount", "金额", 110, "e"),
            ("balance", "余额", 115, "e"),
            ("description", "说明", 420, "w"),
        ], height=6)
        container.pack(fill="both", expand=True, padx=4, pady=(0, 2))
        ttk.Label(tab, text="交易").pack(anchor="w", padx=4, pady=(2, 0))
        container, self.wallet_transaction_tree = self.make_tree(tab, [
            ("date", "时间", 125, "w"),
            ("type", "物品", 180, "w"),
            ("quantity", "数量", 75, "e"),
            ("side", "买/卖", 55, "center"),
            ("unit", "单价", 95, "e"),
            ("total", "总额", 115, "e"),
        ], height=6)
        container.pack(fill="both", expand=True, padx=4, pady=(0, 2))

    def _build_extra_tab(self):
        tab = ttk.Frame(self.notebook)
        self.extra_tab = tab
        self.notebook.add(tab, text="扩展授权")
        ttk.Label(
            tab, justify="left", wraplength=1320, foreground="#444",
            text="当前内置登录档位包含 13 个只读 scope，已覆盖军团工业项目、蓝图、资产、"
                 "建筑与部门；军团月矿周期/开采明细和军团钱包日志需要额外只读 scope，"
                 "本窗口已在「月矿周期」和「军团钱包」页接入读取；但必须选择"
                 "「个人 + 军团 + 月矿/钱包」扩展授权档位并重新登录。\n\n"
                 "需要的额外 scope：\n"
                 "  • esi-industry.read_corporation_mining.v1（月矿提取周期、观察者、开采明细）\n"
                 "  • esi-wallet.read_corporation_wallets.v1（军团钱包日志/余额）\n\n"
                 "要读取这些数据，需要使用在 EVE 开发者门户登记过对应 scope 的自定义 Client ID，"
                 "并在设置中选择扩展授权档位、重新登录。内置 Client ID 不保证支持这些额外 "
                 "scope；使用前请先在 EVE 开发者门户确认。\n\n"
                 "月矿页会读取提取周期、观察者及各观察者的开采明细；钱包页会读取分区余额、"
                 "指定分区的日志和交易。军团职位/角色权限仍然有效，缺少军职或只读权限时会提示。"
        ).pack(anchor="w", padx=12, pady=(12, 8))
        self.extra_state_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self.extra_state_var, foreground="#555",
                  wraplength=1320, justify="left").pack(anchor="w", padx=12, pady=(0, 6))
        ttk.Button(tab, text="复制所需 scope 列表",
                   command=self._copy_extra_scopes).pack(anchor="w", padx=12)

    # ------------------------------------------------------------------
    # 初始化与选择
    # ------------------------------------------------------------------
    def _initial_load(self):
        try:
            self._corp_options = corp_service.corporation_options(self.store)
            self._fuel_types = self._load_fuel_types()
        except Exception as exc:
            self.set_status("读取军团/燃料列表失败：%s" % str(exc)[:100])
            self._corp_options = []
            self._fuel_types = []
        self._corp_by_label = {}
        self._corp_by_id = {}
        labels = []
        for entry in self._corp_options:
            label = "%s（%s）" % (entry["name"], entry["corporation_id"])
            if label in self._corp_by_label:
                label += " #%s" % entry["corporation_id"]
            self._corp_by_label[label] = entry
            self._corp_by_id[int(entry["corporation_id"])] = entry
            labels.append(label)
        self.corp_box.configure(values=labels)
        self._fuel_by_label = {}
        for item in self._fuel_types:
            self._fuel_by_label[item.get("name") or str(item.get("type_id"))] = item
        self.fuel_box.configure(values=list(self._fuel_by_label))
        if self._fuel_types:
            default_id = 4051
            picked = next((i for i in self._fuel_types if int(i.get("type_id") or 0) == default_id),
                          self._fuel_types[0])
            self.fuel_var.set(picked.get("name") or str(picked.get("type_id")))
        self._loading = False
        if not labels:
            self.corp_var.set("（未加入军团）")
            self.overview_var.set("当前没有登录角色属于军团。请先在主界面登录并刷新角色/军团数据。")
            self.set_status("没有可用军团。")
            self._load_overview()
            self._load_jobs()
            self._load_structures()
            self._load_mining()
            self._load_wallet()
            self._update_scope_hints()
            return

        preferred = None
        initial = self.initial_character_id
        if initial:
            for corp_id, entry in self._corp_by_id.items():
                if any(int(c["character_id"]) == int(initial) for c in entry["characters"]):
                    preferred = corp_id
                    break
        if not preferred:
            active = self.store.active_character()
            if active:
                preferred = active.get("corporation_id")
        try:
            preferred = int(preferred) if preferred else None
        except (TypeError, ValueError):
            preferred = None
        if preferred not in self._corp_by_id:
            preferred = int(self._corp_options[0]["corporation_id"])
        label = next((lbl for lbl, entry in self._corp_by_label.items()
                      if int(entry["corporation_id"]) == int(preferred)), labels[0])
        self._loading = True
        self.corp_var.set(label)
        self._loading = False
        self._select_corp(label, preferred)

    def _load_fuel_types(self):
        try:
            from app import industry
            return industry.fuel_types(self.store) or []
        except Exception:
            return []

    def _on_corp_selected(self, _event=None):
        if self._loading:
            return
        entry = self._corp_by_label.get(self.corp_var.get())
        if not entry:
            return
        self._select_corp(self.corp_var.get(), int(entry["corporation_id"]))

    def _select_corp(self, label, corp_id):
        entry = self._corp_by_id.get(int(corp_id))
        if not entry:
            return
        self._corp_id = int(corp_id)
        chars = entry.get("characters") or []
        order = []
        active = self.store.active_character()
        active_id = int(active["character_id"]) if active else None
        initial = int(self.initial_character_id) if self.initial_character_id else None
        preferred_char = None
        if initial and any(int(c["character_id"]) == initial for c in chars):
            preferred_char = initial
        elif active_id and any(int(c["character_id"]) == active_id for c in chars):
            preferred_char = active_id
        labels = []
        self._viewer_by_label = {}
        for char in chars:
            name = char.get("name") or str(char["character_id"])
            if name in self._viewer_by_label:
                name += " #%s" % char["character_id"]
            self._viewer_by_label[name] = char
            labels.append(name)
        self.viewer_box.configure(values=labels)
        if preferred_char:
            selected = next((lbl for lbl, char in self._viewer_by_label.items()
                             if int(char["character_id"]) == preferred_char), labels[0])
        else:
            selected = labels[0] if labels else ""
        self._loading = True
        self.viewer_var.set(selected)
        self._loading = False
        self._on_viewer_selected()
        self._load_overview()
        self._load_jobs()
        self._load_structures()
        self._load_mining()
        self._load_wallet()

    def _on_viewer_selected(self, _event=None):
        if self._loading:
            return
        char = self._viewer_by_label.get(self.viewer_var.get())
        if char:
            self._viewer_character_id = int(char["character_id"])
            self._viewer_scopes = set(char.get("scopes") or [])
            self._update_scope_hints()
        else:
            self._viewer_character_id = None
            self._viewer_scopes = set()
            self._update_scope_hints()

    def _update_scope_hints(self):
        have_mining = self.MINING_SCOPE in self._viewer_scopes
        have_wallet = self.WALLET_SCOPE in self._viewer_scopes
        self.mining_scope_var.set(
            "月矿 scope：%s" % ("已授权" if have_mining else
                               "未授权（需要扩展档位并重新登录）"))
        self.wallet_scope_var.set(
            "钱包 scope：%s" % ("已授权" if have_wallet else
                               "未授权（需要扩展档位并重新登录）"))
        if not have_mining and not have_wallet:
            state = ("当前读取角色没有月矿/军团钱包扩展 scope。"
                     "请在设置里选择扩展授权档位并使用自定义 Client ID 重新登录。")
        elif have_mining and have_wallet:
            state = "当前读取角色已具备月矿和军团钱包扩展 scope，可在对应页刷新。"
        else:
            state = "当前读取角色只有部分扩展 scope：月矿=%s，钱包=%s。" % (
                "有" if have_mining else "无", "有" if have_wallet else "无")
        self.extra_state_var.set(state)

    # ------------------------------------------------------------------
    # 数据展示
    # ------------------------------------------------------------------
    def _load_overview(self):
        if not self._corp_id:
            self.overview_var.set("")
            return
        info = corp_service.corp_overview(self.store, self._corp_id)
        label = ""
        entry = self._corp_by_id.get(self._corp_id) or {}
        label += "军团：%s ｜ 工业项目 %d（更新 %s） ｜ 蓝图 %d ｜ 库存 %d ｜ 建筑 %d" % (
            entry.get("name") or self._corp_id,
            utils.as_int(info["jobs"].get("entries")),
            _fmt_ts(info["jobs"].get("fetched_at")),
            utils.as_int(info["blueprints"].get("entries")),
            utils.as_int(info["assets"].get("entries")),
            utils.as_int(info.get("structures")),
        )
        self.overview_var.set(label)
        self._set_status_prefix = label

    def _job_rows(self):
        if not self._corp_id:
            return []
        scope = "corp:%d" % self._corp_id
        raw = self.store.jobs_of(scope)
        names = self.store.type_names(
            [j.get("blueprint_type_id") for j in raw if j.get("blueprint_type_id")] +
            [j.get("product_type_id") for j in raw if j.get("product_type_id")])
        locations = self.store.location_names(
            [j.get("facility_id") or j.get("station_id") for j in raw
             if j.get("facility_id") or j.get("station_id")])
        now = utils.now()
        out = []
        for job in raw:
            end_ts = utils.parse_esi_time(job.get("end_date"))
            remaining = (end_ts - now) if end_ts else None
            activity = job.get("activity") or ""
            out.append({
                **job,
                "blueprint_name": names.get(job.get("blueprint_type_id")) or "",
                "product_name": names.get(job.get("product_type_id")) or "",
                "facility_name": locations.get(job.get("facility_id"))
                or locations.get(job.get("station_id"))
                or ("建筑 %s（未解析）" % (job.get("facility_id") or job.get("station_id"))),
                "facility_id": job.get("facility_id") or job.get("station_id"),
                "remaining_seconds": remaining,
                "remaining_text": (utils.fmt_duration(remaining)
                                   if remaining is not None and remaining > 0 else
                                   ("已到时间" if remaining is not None else "-")),
                "status_label": JOB_STATUS_LABELS.get(
                    (job.get("status") or "").lower(), job.get("status") or ""),
                "activity_name": from_activities(activity),
            })
        out.sort(key=lambda j: (j.get("end_date") or ""))
        return out

    def _load_jobs(self):
        if not self._corp_id:
            self.jobs_summary_var.set("")
            self.facility_tree.delete(*self.facility_tree.get_children())
            self.job_tree.delete(*self.job_tree.get_children())
            return
        jobs = self._job_rows()
        self.facility_tree.delete(*self.facility_tree.get_children())
        self.job_tree.delete(*self.job_tree.get_children())
        summary = corp_service.facility_summary(jobs)
        for idx, row in enumerate(summary):
            self.facility_tree.insert("", "end", iid="f%d" % idx, values=(
                row["facility_name"], row["jobs"], row["runs"],
                row["activities"], row["statuses"]))
        for idx, job in enumerate(jobs):
            end_ts = utils.parse_esi_time(job.get("end_date"))
            self.job_tree.insert("", "end", iid="j%d" % idx, values=(
                job.get("status_label") or "", job.get("activity_name") or "",
                job.get("product_name") or "", job.get("blueprint_name") or "",
                utils.as_int(job.get("runs")), job.get("facility_name") or "",
                job.get("remaining_text") or "-", _fmt_when(end_ts)))
        runs = sum(utils.as_int(j.get("runs")) for j in jobs)
        statuses = {}
        for job in jobs:
            st = job.get("status_label") or job.get("status") or "未知"
            statuses[st] = statuses.get(st, 0) + 1
        self.jobs_summary_var.set(
            "项目 %d 个 ｜ 设施 %d 个 ｜ 总流程 %d ｜ %s" % (
                len(jobs), len(summary), runs,
                "、".join("%s×%s" % (k, v) for k, v in statuses.items()) or "无项目"))

    def _load_structures(self):
        if not self._corp_id:
            self.fuel_summary_var.set("")
            self.structure_tree.delete(*self.structure_tree.get_children())
            self._set_text(self.structure_detail, "")
            return
        fuel = (self._fuel_by_label.get(self.fuel_var.get()) or {})
        fuel_id = utils.as_int(fuel.get("type_id")) or None
        result = corp_service.structure_view(self.store, self._corp_id, fuel_type_id=fuel_id)
        self._structure_rows = {str(r["structure_id"]): r for r in result["rows"]}
        self.structure_tree.delete(*self.structure_tree.get_children())
        for row in result["rows"]:
            iid = str(row["structure_id"])
            self.structure_tree.insert("", "end", iid=iid, values=(
                row.get("name") or "", row.get("type_name") or "",
                row.get("system_name") or "", row.get("state") or "",
                _fmt_when(utils.parse_esi_time(row.get("fuel_expires"))),
                row.get("remaining_text") or "-",
                "%s/%s" % (row.get("online_service_count", 0),
                           row.get("service_count", 0)),
                utils.compact(row.get("fuel_per_day") or 0),
                utils.compact(row.get("cost_per_day") or 0),
            ))
        totals = result["totals"]
        self.fuel_summary_var.set(
            "%s ｜ 建筑 %d ｜ 合计燃料 %s/天 ｜ 估算费用 %s/天" % (
                totals.get("fuel_type_name") or "燃料块",
                totals.get("structures", 0),
                utils.compact(totals.get("fuel_per_day") or 0),
                utils.compact(totals.get("cost_per_day") or 0)))
        if result["rows"]:
            first = str(result["rows"][0]["structure_id"])
            if self.structure_tree.exists(first):
                self.structure_tree.selection_set(first)
        else:
            self._set_text(self.structure_detail, "当前军团没有缓存的建筑数据。"
                                                   "点击“刷新军团数据”读取军团建筑。")

    def _show_structure_detail(self):
        sel = self.structure_tree.selection()
        if not sel:
            return
        row = self._structure_rows.get(sel[0])
        if not row:
            return
        lines = [
            "%s ｜ %s ｜ %s ｜ 状态：%s" % (
                row.get("name"), row.get("type_name") or "-",
                row.get("system_name") or "-", row.get("state") or "-"),
            "燃料到期：%s ｜ 剩余：%s" % (
                _fmt_when(utils.parse_esi_time(row.get("fuel_expires"))),
                row.get("remaining_text") or "-"),
            "在线服务：%s/%s ｜ 燃料：%s/天 ｜ 费用：%s/天（%s）" % (
                row.get("online_service_count"), row.get("service_count"),
                utils.compact(row.get("fuel_per_day") or 0),
                utils.compact(row.get("cost_per_day") or 0),
                row.get("fuel_type_name") or "燃料块"),
        ]
        if row.get("fuel_error"):
            lines.append("燃料计算失败：%s" % row["fuel_error"])
        if row.get("services"):
            lines.append("服务装备：")
            for svc in row["services"]:
                lines.append("  • %s ｜ %s" % (svc.get("name") or "未知服务",
                                               svc.get("state") or "未知"))
        else:
            lines.append("没有记录到服务装备。")
        self._set_text(self.structure_detail, "\n".join(lines))

    def _load_mining(self):
        self._mining_data = {}
        self._mining_observers = {}
        self.mining_extraction_tree.delete(*self.mining_extraction_tree.get_children())
        self.mining_observer_tree.delete(*self.mining_observer_tree.get_children())
        if not self._corp_id:
            self.mining_summary_var.set("")
            self._set_text(self.mining_detail, "")
            return
        data = self.store.kv_get("corp_mining:%d" % self._corp_id, {}) or {}
        if not isinstance(data, dict):
            data = {}
        self._mining_data = data
        extractions = list(data.get("extractions") or [])
        observers = list(data.get("observers") or [])
        ledger = data.get("ledger") or {}
        errors = data.get("errors") or {}
        structure_ids = [item.get("structure_id") for item in extractions]
        structure_ids += [item.get("structure_id") for item in observers]
        locations = self.store.location_names([i for i in structure_ids if i])
        moon_ids = [item.get("moon_id") for item in extractions if item.get("moon_id")]
        moon_names = self.store.type_names(moon_ids)
        now = utils.now()
        extractions.sort(key=lambda item: str(item.get("chunk_arrival_time") or ""))
        for idx, item in enumerate(extractions):
            chunk_ts = utils.parse_esi_time(item.get("chunk_arrival_time"))
            remaining = (chunk_ts - now) if chunk_ts else None
            if remaining is None:
                remaining_text = "-"
            elif remaining > 0:
                remaining_text = utils.fmt_duration(remaining)
            else:
                remaining_text = "已到达"
            sid = item.get("structure_id")
            mid = item.get("moon_id")
            self.mining_extraction_tree.insert("", "end", iid="e%d" % idx, values=(
                locations.get(sid) or ("建筑 %s" % sid if sid else "-"),
                moon_names.get(mid) or ("卫星 %s" % mid if mid else "-"),
                _fmt_when(utils.parse_esi_time(item.get("extraction_start_time"))),
                _fmt_when(chunk_ts),
                _fmt_when(utils.parse_esi_time(item.get("natural_decay_time"))),
                remaining_text,
                utils.isk(item.get("chunk_size"), 0),
            ))
        observers.sort(key=lambda item: utils.as_int(item.get("observer_id")))
        for idx, item in enumerate(observers):
            oid = utils.as_int(item.get("observer_id"))
            iid = "o%d" % idx
            self._mining_observers[iid] = oid
            rows = ledger.get(str(oid)) or []
            quantity = sum(utils.as_int(row.get("quantity")) for row in rows)
            sid = item.get("structure_id")
            self.mining_observer_tree.insert("", "end", iid=iid, values=(
                oid, locations.get(sid) or ("建筑 %s" % sid if sid else "-"),
                "建筑" if item.get("observer_type") == "structure"
                else (item.get("observer_type") or "-"),
                _fmt_when(utils.parse_esi_time(item.get("last_updated"))),
                len(rows), utils.isk(quantity, 0),
            ))
        self.mining_summary_var.set(
            "提取周期 %d ｜ 观察者 %d ｜ 更新 %s ｜ 读取错误 %d" % (
                len(extractions), len(observers),
                _fmt_ts(data.get("fetched_at")), len(errors)))
        if observers:
            self.mining_observer_tree.selection_set("o0")
            self._show_mining_detail()
        else:
            self._set_text(self.mining_detail,
                           "当前军团没有缓存的月矿观察者。"
                           "请选择扩展授权角色后点击“刷新月矿”。")

    def _show_mining_detail(self):
        selected = self.mining_observer_tree.selection()
        if not selected:
            return
        oid = self._mining_observers.get(selected[0])
        if oid is None:
            return
        data = self._mining_data or {}
        ledger = (data.get("ledger") or {}).get(str(oid)) or []
        error = (data.get("errors") or {}).get(str(oid))
        chars = {}
        try:
            chars = {int(row["character_id"]): row.get("name")
                     for row in self.store.public_characters()}
        except Exception:
            chars = {}
        names = self.store.type_names(
            [row.get("type_id") for row in ledger if row.get("type_id")])
        sums = {}
        for row in ledger:
            key = (utils.as_int(row.get("character_id")),
                   utils.as_int(row.get("type_id")))
            sums[key] = sums.get(key, 0) + utils.as_int(row.get("quantity"))
        lines = ["观察者 %s ｜ 明细 %d 行 ｜ 合计 %s" % (
            oid, len(ledger),
            utils.isk(sum(sums.values()), 0))]
        if error:
            lines.append("明细读取失败：%s" % error)
        if not sums:
            lines.append("没有这条观察者的开采明细。")
        for (char_id, type_id), quantity in sorted(
                sums.items(), key=lambda item: -item[1]):
            lines.append("  • %s ｜ %s ｜ %s" % (
                chars.get(char_id) or ("角色 %s" % char_id),
                names.get(type_id) or ("物品 %s" % type_id),
                utils.isk(quantity, 0)))
        self._set_text(self.mining_detail, "\n".join(lines))

    def _load_wallet(self):
        self._wallet_balances = []
        self._wallet_data = {}
        self.wallet_balance_tree.delete(*self.wallet_balance_tree.get_children())
        if not self._corp_id:
            self.wallet_summary_var.set("")
            self.wallet_journal_tree.delete(*self.wallet_journal_tree.get_children())
            self.wallet_transaction_tree.delete(
                *self.wallet_transaction_tree.get_children())
            return
        balances = self.store.kv_get(
            "corp_wallet_balances:%d" % self._corp_id, []) or []
        if not isinstance(balances, list):
            balances = []
        self._wallet_balances = balances
        for idx, balance in enumerate(balances):
            self.wallet_balance_tree.insert("", "end", iid="b%d" % idx, values=(
                balance.get("division", ""),
                utils.isk(balance.get("balance")),
            ))
        self._load_wallet_division()

    def _load_wallet_division(self):
        if not self._corp_id:
            return
        division = max(1, min(7, utils.as_int(self.wallet_division_var.get(), 1)))
        data = self.store.kv_get(
            "corp_wallet:%d:%d" % (self._corp_id, division), {}) or {}
        if not isinstance(data, dict):
            data = {}
        self._wallet_data = data
        journal = data.get("journal") or []
        transactions = data.get("transactions") or []
        names = self.store.type_names(
            [item.get("type_id") for item in transactions if item.get("type_id")])
        self.wallet_journal_tree.delete(*self.wallet_journal_tree.get_children())
        self.wallet_transaction_tree.delete(
            *self.wallet_transaction_tree.get_children())
        for idx, item in enumerate(journal):
            self.wallet_journal_tree.insert("", "end", iid="wj%d" % idx, values=(
                _fmt_when(utils.parse_esi_time(item.get("date"))),
                item.get("ref_type") or "", utils.isk(item.get("amount")),
                utils.isk(item.get("balance")),
                str(item.get("description") or "")[:80],
            ))
        for idx, item in enumerate(transactions):
            self.wallet_transaction_tree.insert("", "end", iid="wt%d" % idx, values=(
                _fmt_when(utils.parse_esi_time(item.get("date"))),
                names.get(item.get("type_id")) or ("物品 %s" % item.get("type_id")),
                utils.isk(item.get("quantity"), 0),
                "买入" if item.get("is_buy") else "卖出",
                utils.isk(item.get("unit_price")),
                utils.isk(item.get("total")),
            ))
        total = sum(utils.num(item.get("balance")) for item in self._wallet_balances)
        self.wallet_summary_var.set(
            "总余额 %s ISK ｜ 分区 %d ｜ 日志 %d ｜ 交易 %d ｜ 更新 %s" % (
                utils.compact(total), division, len(journal), len(transactions),
                _fmt_ts(data.get("fetched_at"))))

    # ------------------------------------------------------------------
    # 刷新 / 小工具
    # ------------------------------------------------------------------
    def _refresh_corp_data(self):
        if not self._corp_id or not self._viewer_character_id:
            self.set_status("请先选择军团和用于读取的角色。")
            return
        if self.data is None:
            self.set_status("当前没有 ESI 数据对象。")
            return
        corp_id = int(self._corp_id)
        char_id = int(self._viewer_character_id)
        if not messagebox.askyesno(
                "刷新军团数据",
                "将读取军团工业项目、蓝图、库存和建筑（需要对应的军团职位/scope）。\n"
                "库存较大时可能需要一些时间。是否继续？",
                parent=self):
            return

        def work():
            results = []
            for label, fn in (
                ("军团工业项目", lambda: self.data.fetch_corporation_jobs(corp_id, char_id)),
                ("军团蓝图", lambda: self.data.fetch_corporation_blueprints(corp_id, char_id)),
                ("军团库存", lambda: self.data.fetch_corporation_assets(corp_id, char_id)),
                ("军团建筑", lambda: self.data.refresh_corp_structures(corp_id, char_id)),
            ):
                try:
                    fn()
                    results.append({"name": label, "ok": True})
                except Exception as exc:
                    results.append({"name": label, "ok": False, "error": str(exc)})
            return results

        def done(results):
            self._load_overview()
            self._load_jobs()
            self._load_structures()
            failed = [r for r in results if not r.get("ok")]
            if failed:
                text = "；".join("%s：%s" % (r["name"], str(r.get("error"))[:80])
                                for r in failed[:4])
                self.set_status("军团刷新完成，但有 %d 步失败。" % len(failed))
                messagebox.showwarning("部分军团数据刷新失败", text, parent=self)
            else:
                self.set_status("军团数据刷新完成。")

        self.run_async("正在刷新军团数据…", work, done, on_busy=self._set_busy)

    def _refresh_mining(self):
        if not self._corp_id or not self._viewer_character_id:
            self.set_status("请先选择军团和用于读取的角色。")
            return
        if self.MINING_SCOPE not in self._viewer_scopes:
            messagebox.showwarning(
                "缺少月矿授权",
                "当前角色没有 %s。\n请在设置里选择扩展授权档位，"
                "使用已登记该 scope 的 Client ID 重新登录。" % self.MINING_SCOPE,
                parent=self)
            return
        if self.data is None:
            self.set_status("当前没有 ESI 数据对象。")
            return
        if not messagebox.askyesno(
                "刷新军团月矿",
                "将读取提取周期、观察者及每个观察者的开采明细，"
                "请求数量取决于观察者数量。是否继续？", parent=self):
            return
        corp_id = int(self._corp_id)
        char_id = int(self._viewer_character_id)

        def work():
            return self.data.fetch_corporation_mining(corp_id, char_id)

        def done(result):
            self._load_mining()
            errors = utils.as_int(result.get("errors"))
            if errors:
                self.set_status("月矿已刷新，但有 %d 个观察者明细失败。" % errors)
                messagebox.showwarning(
                    "部分月矿明细读取失败",
                    "提取周期和观察者已读取，但有 %d 个观察者的开采明细读取失败；"
                    "请查看月矿页的明细提示。" % errors, parent=self)
            else:
                self.set_status(
                    "月矿已刷新：%d 个提取周期、%d 个观察者。" % (
                        utils.as_int(result.get("extractions")),
                        utils.as_int(result.get("observers"))))

        self.run_async("正在刷新军团月矿…", work, done, on_busy=self._set_busy)

    def _refresh_wallet(self):
        if not self._corp_id or not self._viewer_character_id:
            self.set_status("请先选择军团和用于读取的角色。")
            return
        if self.WALLET_SCOPE not in self._viewer_scopes:
            messagebox.showwarning(
                "缺少军团钱包授权",
                "当前角色没有 %s。\n请在设置里选择扩展授权档位，"
                "使用已登记该 scope 的 Client ID 重新登录。" % self.WALLET_SCOPE,
                parent=self)
            return
        if self.data is None:
            self.set_status("当前没有 ESI 数据对象。")
            return
        corp_id = int(self._corp_id)
        char_id = int(self._viewer_character_id)
        division = max(1, min(7, utils.as_int(self.wallet_division_var.get(), 1)))

        def work():
            return self.data.fetch_corporation_wallet(corp_id, char_id, division)

        def done(result):
            self._load_wallet()
            self.set_status(
                "军团钱包已刷新：分区 %d，%d 条日志、%d 条交易。" % (
                    division, utils.as_int(result.get("journal")),
                    utils.as_int(result.get("transactions"))))

        self.run_async("正在刷新军团钱包…", work, done, on_busy=self._set_busy)

    def _copy_extra_scopes(self):
        self.copy_text("\n".join(self.MINING_SCOPES))

    def _set_busy(self, busy):
        state = "disabled" if busy else "normal"
        for button in self._busy_buttons:
            try:
                button.configure(state=state)
            except Exception:
                pass

    @staticmethod
    def _set_text(widget, text):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def close(self):
        try:
            self.after_cancel(self._after_id)
        except Exception:
            pass
        super().close()


def from_activities(activity):
    """把工业活动代码转成中文（避免模块循环导入）。"""
    from app import config as cfgmod
    return cfgmod.ACTIVITIES.get(activity, activity or "未知")


def _fmt_ts(ts):
    if not ts:
        return "-"
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(float(ts)))
    except Exception:
        return "-"


def _fmt_when(ts):
    if ts is None:
        return "-"
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(float(ts)))
    except Exception:
        return "-"
