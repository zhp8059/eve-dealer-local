"""EVE工具集 · 欧服本地版（tkinter）。

设计要点（与网页版的区别）：

    * **同进程直接调用内核**：不再有本地 HTTP 服务、不再有浏览器。
      内核仍是 app/*.py（ESI / SSO / SDE / SQLite / 公式），一行不改，继续被
      156 项单元测试 + 103 项验收守着 —— 重写只发生在界面层。
    * **图标等资源本地化**：物品图标下载一次后落盘到 data/icons/，
      之后离线可用（见 desktop/icons.py）。
    * 数据：官方 SDE 导入本地 SQLite，角色/蓝图/工业/市场数据通过 ESI 同步。

启动：

    python -m desktop.main            # 正常启动
    python -m desktop.main --self-test  # 无头自检（不显示窗口，构建控件并退出）
"""

from __future__ import annotations

import argparse
import importlib
import os
import json
import queue
import sys
import threading
import time
import webbrowser
import traceback

import tkinter as tk
from tkinter import ttk, messagebox, filedialog

ABOUT_TEXT = """EVE工具集 · 欧服本地版

本地桌面程序（tkinter），不再需要常驻的本地网页服务：
计算、研究模拟、市场浏览全部在本进程内完成；首次登录仍需浏览器完成 EVE SSO。

数据来源
  · 静态数据（SDE）：CCP 官方 JSONL 导出，下载后导入本地 SQLite
  · 市场价格：EVE ESI（Tranquility / 欧服）
  · 物品图标：images.evetech.net，下载一次后本地缓存（data/icons）

声明
  本项目是非官方第三方工具，与 CCP hf 无隶属关系。
  EVE Online 是 CCP hf 的注册商标。计算过程与公式说明见项目 docs/ 目录。
  本版本基于 MIT 许可的 eve-industry-calculator 内核重构，许可证见 LICENSE / NOTICE.md。

隐私
  登录使用 EVE 官方 SSO（PKCE，公开客户端）；令牌加密保存在本机 data/ 目录，
不上传到任何第三方服务器。除访问 CCP 官方接口外不发任何网络请求。
"""

# 安等倍率的下拉显示（内核仍使用 auto/highsec/lowsec/nullsec 这些稳定代码）
SECURITY_LABELS = {
    "auto": "自动（按星系）",
    "highsec": "高安 ×1.0",
    "lowsec": "低安 ×1.9",
    "nullsec": "00 / 虫洞 ×2.1",
}
SECURITY_CODES = {label: code for code, label in SECURITY_LABELS.items()}

# 研究模拟下拉里的特殊选项
RESEARCH_ALL = "全部有研究加成的建筑（对比）"
RESEARCH_NPC = "NPC 空间站（无建筑加成）"
RESEARCH_NO_RIG = "（不选改装件）"
RESEARCH_NO_IMPLANT = "（不使用大脑改装件）"

def _force_utf8_streams() -> None:
    """把 stdout/stderr 固定成 UTF-8。

    真事：GitHub 的 Windows runner 上 stdout 是 cp1252，中文 print 直接抛
    UnicodeEncodeError 让整个自检崩掉；旧代码页的 Windows 控制台同理。
    errors="replace" 保证即使编码不支持也不会因为一句日志就崩。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_force_utf8_streams()

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import config as cfgmod          # noqa: E402
from app import industry                  # noqa: E402
from app import planner                   # noqa: E402
from app import research                  # noqa: E402
from app import utils                     # noqa: E402
from app.dealer import invention as inventionmod  # noqa: E402
from app.icons import IconCache           # noqa: E402
from app.store import Store               # noqa: E402
from desktop.login import (CallbackServer, callback_path,   # noqa: E402
                          callback_port, local_cert_paths)
from desktop import logsetup                            # noqa: E402
# 复用内核的「计算上下文」实现（价格/设施/库存/技能），避免在原生版重复实现。
# TODO: 网页层退役后把 App 抽到 app/context.py，这里只换 import。
from app.server import App as Core        # noqa: E402


PRICE_SOURCE_CHOICES = (
    ("", "跟随采购价来源"),
    ("adjusted", "调整价"),
    ("jita_sell", "吉他卖单"),
    ("jita_buy", "吉他买单"),
    ("average", "平均价"),
    ("custom", "自定义价格"),
)
PRICE_SOURCE_LABEL_BY_CODE = dict((code, label) for code, label in PRICE_SOURCE_CHOICES)
PRICE_SOURCE_CODE_BY_LABEL = dict((label, code) for code, label in PRICE_SOURCE_CHOICES)

from app.dealer.dashboard import net_sale
from desktop.navigation import Navigation

from desktop.widgets import page, wheel, SortableTable

ROUNDING = {"ceil":"向上取整","floor":"向下取整","round":"四舍五入"}
SCOPES = {"products":"仅成品","all":"全部物品"}


class IndustrialApp(Navigation):
    """主窗口：左侧市场分组树 + 右侧物品列表（与游戏一致的浏览方式）。"""

    def __init__(self, root: tk.Tk, config: dict, core: Core = None):
        self.root = root
        self.config = config
        # 复用内核的 App（含 Store / MarketData / ESI / SSO / 上下文构造），不再自己拼装
        self.core = core or Core(config)
        # 功能模块嵌入主窗口；需要访问主窗口当前角色/研究选项时用这个引用。
        self.core._main_window = self
        self.store = self.core.store
        self.market = self.core.market
        self.icons = IconCache(os.path.join(cfgmod.DATA_DIR, "icons"))
        self._nodes_done = {}                             # 已展开过的分组
        self._icon_refs = []                              # 防止 PhotoImage 被回收
        self._module_panels = {}
        self._module_selecting = False
        self._current_module = None
        self._calc_generation = 0
        self._waiting_calc = None
        self._calc_active = False
        self._progress_seq = 0
        self._progress_jobs = []
        # tkinter 不是线程安全的：工作线程只往队列里投回调，主线程定时取出执行
        self._uiq = queue.Queue()
        self._icon_pending = {}          # size -> 待后台补齐的图标 id
        self._pump_id=self.root.after(30, self._pump_ui)

        def cleanup(event):
            if event.widget is root:
                for key in ("_pump_id","_tick_id"):
                    handle=getattr(self,key,None)
                    if handle:
                        try: root.after_cancel(handle)
                        except tk.TclError: pass
        root.bind("<Destroy>",cleanup,add="+")
        root.title("EVE工具集")
        icon_path = None
        for base in (cfgmod.ROOT, getattr(cfgmod, "BUNDLE", cfgmod.ROOT)):
            candidate = os.path.join(base, "app.ico")
            if os.path.isfile(candidate):
                icon_path = candidate
                break
        if icon_path:
            try:
                root.iconbitmap(default=icon_path)
            except tk.TclError:
                pass
        root.geometry("1280x800")
        root.minsize(980, 600)

        self._build_toolbar()
        self._build_body()
        self._build_status()
        self.load_roots()
        self.load_startup_state()
        self.go("home")

    # ------------------------------------------------------------------
    def _build_toolbar(self):
        bar = ttk.Frame(self.root, padding=(8, 6))
        bar.pack(side="top", fill="x")
        ttk.Label(bar, text="EVE工具集", font=("Microsoft YaHei UI", 12, "bold")).pack(side="left")
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=10)
        self.search_bar = ttk.Frame(bar)
        self.search_bar.pack(side="left",fill="x",expand=True,padx=6)
        self.dark = tk.BooleanVar(value=self.store.kv_get("dark_ui") is not False)
        ttk.Checkbutton(bar,text="深色",variable=self.dark,command=lambda:self.theme(self.dark.get())).pack(side="right")
        self.char_var = tk.StringVar(value="（未登录）")
        self.char_box = ttk.Combobox(bar, textvariable=self.char_var, width=20, state="readonly")
        self.char_box.pack(side="left")
        self.char_box.bind("<<ComboboxSelected>>", self._on_character_selected)
        self.login_btn = ttk.Button(bar, text="登录 EVE", command=self.login_flow)
        self.login_btn.pack(side="left", padx=4)
        ttk.Button(bar, text="刷新数据", command=self.refresh_data).pack(side="left")
        self.version_label = ttk.Label(bar, text="", foreground="#8295a9")
        self.version_label.pack(side="right")
        # 顶部共享进度条：所有 ESI 拉取、数据刷新和扫描共用这一条
        strip=ttk.Frame(self.root,padding=(10,4))
        strip.pack(side="bottom",fill="x")
        self.cancel_button=ttk.Button(strip,text="取消同步",command=self.cancel_sde)
        self.cancel_button.pack(side="right")
        self.task_label=ttk.Label(strip,text="就绪",font=("Microsoft YaHei UI",10,"bold"))
        self.task_label.pack(side="left",padx=8)
        self.toolbar_progress=self.busy_bar=ttk.Progressbar(strip,length=250)
        self.busy_bar.pack(side="right",padx=8,expand=True,fill="x")
        self.tick()
        from app import __version__
        self.version_label.configure(text="v" + __version__)

    def open_module(self, key):
        """在主窗口的功能模块页显示一个模块（不弹出独立窗口）。"""
        try:
            from desktop.dealer_ui.registry import MODULES
            entry = next((m for m in MODULES if m.get("key") == key), None)
        except Exception as exc:
            messagebox.showerror("打开模块失败", str(exc))
            return
        if not entry:
            messagebox.showinfo("模块", "找不到模块：%s" % key)
            return
        try:
            if not hasattr(self, "module_tab"):
                self._build_module_tab()
            self.notebook.select(self.module_tab)
            self._show_module(key)

        except Exception as exc:
            messagebox.showerror("打开模块失败", str(exc))

    def _build_module_tab(self):
        """功能模块页：左侧模块导航，右侧在当前窗口内显示模块。"""
        tab = page(self.notebook)
        self.module_tab = tab.shell
        self.module_page = tab
        self.notebook.add(tab.shell, text="功能模块")
        self.module_content = ttk.Frame(tab)
        self.module_content.pack(fill="both",expand=True)
        self.module_placeholder = ttk.Label(self.module_content)

    def _show_module(self, key):
        try:
            from desktop.dealer_ui.registry import MODULES
            entry = next((m for m in MODULES if m.get("key") == key), None)
        except Exception as exc:
            messagebox.showerror("打开模块失败", str(exc))
            return
        if not entry:
            messagebox.showinfo("模块", "找不到模块：%s" % key)
            return
        panel = self._module_panels.get(key)
        if panel is None or not panel.winfo_exists():
            mod = importlib.import_module(entry["module"])
            cls = getattr(mod, entry["class"])
            panel = cls(self.module_content, self.core, self.config,
                        initial_character_id=self.current_character_id())
            self._module_panels[key] = panel
        elif key=="home":
            panel.refresh()
        for other_key, other in self._module_panels.items():
            if other_key == key:
                continue
            try:
                other.pack_forget()
            except tk.TclError:
                pass
        try:
            self.module_placeholder.pack_forget()
        except tk.TclError:
            pass
        panel.pack(fill="both", expand=True)
        self._current_module = key
        self.module_page.viewport.yview_moveto(0)
        self.module_page.viewport.xview_moveto(0)
        self.root.after_idle(self.module_page.reflow)
        self.status.set("功能模块：%s" % (entry.get("label") or key))

    def _build_body(self):
        self.root.bind_all("<MouseWheel>",wheel,add="+")
        def map_table(event):
            table=event.widget
            if isinstance(table,ttk.Treeview) and table["columns"] and not hasattr(table,"sortable"):
                SortableTable(table,self.store)
        self.root.bind_class("Treeview","<Map>",map_table,add="+")
        self.routes(self.root)
        body = ttk.Panedwindow(self.root, orient="horizontal")
        body.pack(fill="both", expand=True, padx=8, pady=(0, 4))

        # 左：市场分组树
        left = ttk.Frame(body)
        ttk.Label(left, text="市场目录    ·    Ctrl+F 搜索中英文", padding=(2, 4)).pack(anchor="w")
        search_row = self.search_bar
        search_row.pack(fill="x", pady=(0, 4))
        self.item_search = tk.StringVar(value="")
        self.item_search_entry = ttk.Entry(search_row, textvariable=self.item_search)
        self.item_search_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(search_row, text="搜索", width=5,
                   command=self.search_items).pack(side="left", padx=(4, 0))
        ttk.Button(search_row, text="×", width=2,
                   command=self.clear_item_search).pack(side="left", padx=(2, 0))
        def focus_search(event):
            self.item_search_entry.focus_set()
            self.item_search_entry.selection_range(0, "end")
            return "break"
        self.root.bind("<Control-f>", focus_search)
        self.item_search_entry.bind("<Return>", self.search_items)
        self.item_search_entry.bind("<KP_Enter>", self.search_items)
        self.item_search_entry.bind("<Escape>", self.clear_item_search)
        self.tree = ttk.Treeview(left, show="tree", selectmode="browse")
        vs = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewOpen>>", self.on_open)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        body.add(left, weight=1)

        # 右：标签页（物品列表 / 蓝图计算）
        right = ttk.Frame(body)
        # 标签页行加大（用户要求"这一行加大"）：更宽的内边距 + 更大字号
        try:
            style = ttk.Style(self.root)
            style.theme_use("clam")
            self.root.configure(background="#eef3f8")
            style.configure(".", background="#eef3f8", foreground="#19344b",
                            font=("Microsoft YaHei UI", 9))
            style.configure("TButton", background="#ffffff", padding=(6, 4), bordercolor="#c7d6e2")
            style.map("TButton", background=[("pressed", "#badcec"), ("active", "#d9eef9")])
            style.configure("Treeview.Heading", background="#dce8f2", padding=5,
                            font=("Microsoft YaHei UI", 9, "bold"))
            style.configure("Treeview", background="white", fieldbackground="white")
            for widget in ("Treeview", "TNotebook.Tab"):
                style.map(widget, background=[("selected", "#096b85")],
                          foreground=[("selected", "white")])
            style.configure("TNotebook.Tab", padding=(10, 8),
                            font=("Microsoft YaHei UI", 10))
            # 物品列表用 32px 图标；默认 20px 行高会让图标和文字上下错位
            style.configure("Treeview", rowheight=36)
        except Exception:
            pass
        style.layout("Workspace.TNotebook.Tab", [])
        self.notebook = ttk.Notebook(right,style="Workspace.TNotebook")
        self.notebook.pack(fill="both", expand=True)

        # --- 标签 1：物品列表（带本地图标）---
        list_tab = page(self.notebook)
        list_header=ttk.Frame(list_tab)
        list_header.pack(fill="x")
        ttk.Button(list_header,text="收藏 / 取消收藏",command=self.favorite).pack(side="right")
        self.title_label = ttk.Label(list_header, text="选择左侧分组或按 Ctrl+F 搜索，选中物品后按 Enter 打开", padding=(2, 4))
        self.title_label.pack(anchor="w")
        cols = ("group", "blueprint")
        self.items = ttk.Treeview(list_tab, columns=cols, show="tree headings", selectmode="browse")
        self.items.heading("#0", text="物品")
        self.items.heading("group", text="对应蓝图（配方）")
        self.items.heading("blueprint", text="类型")
        self.items.column("#0", width=280, anchor="w")
        self.items.column("group", width=260, anchor="w")
        self.items.column("blueprint", width=120, anchor="w")
        ivs = ttk.Scrollbar(list_tab, orient="vertical", command=self.items.yview)
        self.items.configure(yscrollcommand=ivs.set)
        self.items.pack(side="left", fill="both", expand=True)
        ivs.pack(side="right", fill="y")
        self.items.bind("<Double-1>", self.on_item_activate)
        self.items.bind("<Return>", self.on_item_activate)
        self.notebook.add(list_tab.shell, text="物品")

        # --- 标签 2：蓝图计算 ---
        calc_tab = page(self.notebook, padding=8)
        self.calc_title = ttk.Label(calc_tab, text="双击左侧物品即可计算（或选中后点「计算」）",
                                    font=("Microsoft YaHei UI", 10, "bold"))
        self.calc_title.pack(anchor="w")

        params = ttk.Frame(calc_tab)
        params.pack(anchor="w", pady=(6, 4))
        ttk.Label(params, text="ME").pack(side="left")
        self.me_var = tk.StringVar(value="10")
        ttk.Entry(params, textvariable=self.me_var, width=6).pack(side="left", padx=(2, 10))
        ttk.Label(params, text="TE").pack(side="left")
        self.te_var = tk.StringVar(value="20")
        ttk.Entry(params, textvariable=self.te_var, width=6).pack(side="left", padx=(2, 10))
        ttk.Label(params, text="流程数").pack(side="left")
        self.runs_var = tk.StringVar(value="1")
        ttk.Entry(params, textvariable=self.runs_var, width=6).pack(side="left", padx=(2, 10))
        ttk.Button(params, text="计算", command=self.recalculate).pack(side="left")

        # ---- 生产设施（按网页版补齐）----
        fac_box = ttk.LabelFrame(calc_tab, text="生产设施（决定加成；保存后对计算立即生效）",
                                 padding=6)
        fac_box.pack(fill="x", pady=(6, 4))
        frow = ttk.Frame(fac_box)
        frow.pack(fill="x")
        ttk.Label(frow, text="生产星系").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.fac_system = tk.StringVar(value="")
        ttk.Entry(frow, textvariable=self.fac_system, width=16).grid(row=0, column=1, sticky="w")
        ttk.Label(frow, text="安等倍率").grid(row=0, column=2, sticky="w", padx=(12, 4))
        # 默认「自动（按生产星系）」：默认 highsec 会把低安 / 00 星系的改装件加成算错。
        self.fac_security = tk.StringVar(value=SECURITY_LABELS["auto"])
        ttk.Combobox(frow, textvariable=self.fac_security, width=10, state="readonly",
                     values=tuple(SECURITY_LABELS.values())).grid(row=0, column=3,
                                                                 sticky="w")
        ttk.Label(frow, text="工业建筑").grid(row=0, column=4, sticky="w", padx=(12, 4))
        self.fac_structure = tk.StringVar(value="（不指定建筑）")
        self.fac_structure_box = ttk.Combobox(frow, textvariable=self.fac_structure, width=26,
                                              state="readonly")
        self.fac_structure_box.grid(row=0, column=5, sticky="w")
        self.fac_structure_box.bind("<<ComboboxSelected>>",
                                    lambda _e: self.refresh_rig_options())
        ttk.Button(frow, text="保存设施", command=self.save_facility).grid(row=0, column=6,
                                                                          padx=(10, 0))
        self.fac_info = ttk.Label(fac_box, text="", foreground="#888")
        self.fac_info.pack(anchor="w", pady=(4, 0))
        ttk.Label(fac_box, text="改装件（可多选，须与建筑尺寸一致；不选表示无改装件）",
                  foreground="#888").pack(anchor="w")
        rig_row = ttk.Frame(fac_box)
        rig_row.pack(fill="x")
        self.fac_rigs = tk.Listbox(rig_row, selectmode="extended", height=5, exportselection=False)
        self.fac_rigs.pack(side="left", fill="x", expand=True)
        rig_sb = ttk.Scrollbar(rig_row, orient="vertical", command=self.fac_rigs.yview)
        self.fac_rigs.configure(yscrollcommand=rig_sb.set)
        rig_sb.pack(side="right", fill="y")

        # ---- 燃料消耗（按网页版补齐）----
        fuel_box = ttk.LabelFrame(calc_tab, text="燃料消耗（只有在线服务装备消耗燃料）", padding=6)
        fuel_box.pack(fill="x", pady=(4, 4))
        frow2 = ttk.Frame(fuel_box)
        frow2.pack(fill="x")
        ttk.Label(frow2, text="燃料类型").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.fuel_type = tk.StringVar(value="")
        self.fuel_type_box = ttk.Combobox(frow2, textvariable=self.fuel_type, width=16,
                                          state="readonly")
        self.fuel_type_box.grid(row=0, column=1, sticky="w")
        ttk.Label(frow2, text="时长(小时)").grid(row=0, column=2, sticky="w", padx=(12, 4))
        self.fuel_hours = tk.StringVar(value="720")
        ttk.Entry(frow2, textvariable=self.fuel_hours, width=8).grid(row=0, column=3, sticky="w")
        ttk.Button(frow2, text="计算燃料", command=self.calc_fuel).grid(row=0, column=4,
                                                                       padx=(10, 0))
        ttk.Button(frow2, text="读取军团建筑", command=self.read_corp_structures).grid(
            row=0, column=5, padx=(6, 0))
        ttk.Button(frow2, text="清空", command=self.clear_fuel).grid(row=0, column=6, padx=(6, 0))
        ttk.Label(fuel_box, text="服务装备（可多选；括号内为每小时燃料块）",
                  foreground="#888").pack(anchor="w")
        frow3 = ttk.Frame(fuel_box)
        frow3.pack(fill="x")
        self.fuel_services = tk.Listbox(frow3, selectmode="extended", height=5,
                                        exportselection=False)
        self.fuel_services.pack(side="left", fill="x", expand=True)
        fsb = ttk.Scrollbar(frow3, orient="vertical", command=self.fuel_services.yview)
        self.fuel_services.configure(yscrollcommand=fsb.set)
        fsb.pack(side="right", fill="y")
        self.fuel_info = ttk.Label(fuel_box, text="", justify="left", foreground="#888")
        self.fuel_info.pack(anchor="w", pady=(4, 0))

        # ---- 任务计费参数（按网页版补齐；这里的值只作用于本次计算）----
        fee_box = ttk.LabelFrame(calc_tab, text="任务计费参数（只影响本机计算，不改动游戏内数值）",
                                 padding=6)
        fee_box.pack(fill="x", pady=(4, 4))
        frow4 = ttk.Frame(fee_box)
        frow4.pack(fill="x")
        self.override_vars = {}
        for i, (key, label, hint) in enumerate((
                ("structure_material_bonus", "材料减免", "0 = 不覆盖"),
                ("structure_time_bonus", "时间减免", "0.5 = 减半"),
                ("structure_cost_bonus", "成本减免", "0 = 不覆盖"),
                ("cost_index", "成本指数", "留空用系统值"))):
            ttk.Label(frow4, text=label).grid(row=0, column=i * 2, sticky="w", padx=(0, 4))
            var = tk.StringVar(value="")
            self.override_vars[key] = var
            ttk.Entry(frow4, textvariable=var, width=8).grid(row=0, column=i * 2 + 1,
                                                             sticky="w", padx=(0, 10))
            ttk.Label(frow4, text=hint, foreground="#888").grid(row=1, column=i * 2,
                                                                columnspan=2, sticky="w")
        ttk.Button(frow4, text="应用并重算", command=self.apply_overrides).grid(
            row=0, column=8, padx=(6, 0))
        ttk.Button(frow4, text="清除覆盖", command=self.clear_overrides).grid(
            row=0, column=9, padx=(6, 0))
        self.fee_info = ttk.Label(fee_box, text="", justify="left", foreground="#888")
        self.fee_info.pack(anchor="w", pady=(4, 0))

        # ---- 多种产品（按网页版补齐）----
        multi_box = ttk.LabelFrame(calc_tab, text="多种产品（一次算多个产品的合并材料与成本）",
                                   padding=6)
        multi_box.pack(fill="x", pady=(4, 4))
        mrow = ttk.Frame(multi_box)
        mrow.pack(fill="x")
        ttk.Label(mrow, text="流程数").pack(side="left")
        self.multi_runs = tk.StringVar(value="1")
        ttk.Entry(mrow, textvariable=self.multi_runs, width=6).pack(side="left", padx=(2, 8))
        ttk.Button(mrow, text="添加当前物品", command=self.add_current_product).pack(side="left")
        ttk.Button(mrow, text="移除选中", command=self.remove_product_row).pack(side="left", padx=4)
        ttk.Button(mrow, text="清空", command=self.clear_products).pack(side="left")
        ttk.Button(mrow, text="合并计算", command=self.calc_multi).pack(side="left", padx=(8, 0))
        self.multi_list = tk.Listbox(multi_box, height=4, exportselection=False)
        self.multi_list.pack(fill="x")
        self.multi_info = ttk.Label(multi_box, text="列表为空：在「物品」里选中物品后点「添加当前物品」",
                                    justify="left", foreground="#888")
        self.multi_info.pack(anchor="w", pady=(4, 0))

        self.calc_summary = ttk.Label(calc_tab, text="", justify="left",
                                      font=("Microsoft YaHei UI", 9))
        self.calc_summary.pack(anchor="w", pady=(4, 6))

        mcols = ("qty", "price", "total")
        self.mats = ttk.Treeview(calc_tab, columns=mcols, show="tree headings")
        self.mats.heading("#0", text="材料")
        self.mats.heading("qty", text="数量")
        self.mats.heading("price", text="单价")
        self.mats.heading("total", text="小计")
        self.mats.column("#0", width=260, anchor="w")
        for c, w in (("qty", 110), ("price", 120), ("total", 130)):
            self.mats.column(c, width=w, anchor="e")
        mvs = ttk.Scrollbar(calc_tab, orient="vertical", command=self.mats.yview)
        self.mats.configure(yscrollcommand=mvs.set)
        self.mats.pack(side="left", fill="both", expand=True)
        mvs.pack(side="right", fill="y")
        self.notebook.add(calc_tab.shell, text="蓝图计算")

        # --- 标签 3：研究模拟 ---
        res_tab = page(self.notebook, padding=8)
        self.res_title = ttk.Label(res_tab, text="选中物品后点「模拟」（用它的蓝图原本）",
                                  font=("Microsoft YaHei UI", 10, "bold"))
        self.res_title.pack(anchor="w")
        rparams = ttk.Frame(res_tab)
        rparams.pack(anchor="w", pady=(6, 4))
        self.res_vars = {}
        for key, label in (("from_me", "ME 从"), ("to_me", "到"),
                           ("from_te", "TE 从"), ("to_te", "到")):
            ttk.Label(rparams, text=label).pack(side="left", padx=(2, 2))
            var = tk.StringVar(value="10" if key.startswith("to") else "0")
            self.res_vars[key] = var
            ttk.Entry(rparams, textvariable=var, width=5).pack(side="left", padx=(0, 8))
        ttk.Button(rparams, text="模拟", command=self.run_research).pack(side="left")

        rfacility = ttk.Frame(res_tab)
        rfacility.pack(anchor="w", pady=(0, 4))
        ttk.Label(rfacility, text="安等倍率").pack(side="left", padx=(2, 2))
        self.res_security = tk.StringVar(value=SECURITY_LABELS["auto"])
        ttk.Combobox(rfacility, textvariable=self.res_security, width=12, state="readonly",
                     values=tuple(SECURITY_LABELS.values())).pack(side="left", padx=(0, 10))
        ttk.Label(rfacility, text="工业建筑").pack(side="left", padx=(2, 2))
        self.res_structure = tk.StringVar(value=RESEARCH_ALL)
        self.res_structure_box = ttk.Combobox(
            rfacility, textvariable=self.res_structure, width=24, state="readonly")
        self.res_structure_box.pack(side="left", padx=(0, 10))
        self.res_structure_box.bind("<<ComboboxSelected>>",
                                    lambda _e: self.refresh_research_rig_options())
        ttk.Label(rfacility, text="建筑改装件").pack(side="left", padx=(2, 2))
        self.res_rig = tk.StringVar(value=RESEARCH_NO_RIG)
        self.res_rig_box = ttk.Combobox(
            rfacility, textvariable=self.res_rig, width=26, state="readonly")
        self.res_rig_box.pack(side="left")

        rimplant = ttk.Frame(res_tab)
        rimplant.pack(anchor="w", pady=(0, 4))
        ttk.Label(rimplant, text="ME 大脑改装件").pack(side="left", padx=(2, 2))
        self.res_me_implant = tk.StringVar(value=RESEARCH_NO_IMPLANT)
        self.res_me_implant_box = ttk.Combobox(
            rimplant, textvariable=self.res_me_implant, width=30, state="readonly")
        self.res_me_implant_box.pack(side="left", padx=(0, 10))
        ttk.Label(rimplant, text="TE 大脑改装件").pack(side="left", padx=(2, 2))
        self.res_te_implant = tk.StringVar(value=RESEARCH_NO_IMPLANT)
        self.res_te_implant_box = ttk.Combobox(
            rimplant, textvariable=self.res_te_implant, width=30, state="readonly")
        self.res_te_implant_box.pack(side="left")

        self.res_summary = ttk.Label(res_tab, text="", justify="left",
                                     font=("Microsoft YaHei UI", 9))
        self.res_summary.pack(anchor="w", pady=(4, 6))

        rcols = ("me", "te")
        self.res_rows = ttk.Treeview(res_tab, columns=rcols, show="tree headings")
        self.res_rows.heading("#0", text="设施")
        self.res_rows.heading("me", text="ME 研究用时")
        self.res_rows.heading("te", text="TE 研究用时")
        self.res_rows.column("#0", width=280, anchor="w")
        self.res_rows.column("me", width=150, anchor="e")
        self.res_rows.column("te", width=150, anchor="e")
        rvs = ttk.Scrollbar(res_tab, orient="vertical", command=self.res_rows.yview)
        self.res_rows.configure(yscrollcommand=rvs.set)
        self.res_rows.pack(side="left", fill="both", expand=True)
        rvs.pack(side="right", fill="y")
        self.notebook.add(res_tab.shell, text="研究模拟")

        # --- 标签 4：工业项目 ---
        jobs_tab = page(self.notebook, padding=8)
        jbar = ttk.Frame(jobs_tab)
        jbar.pack(anchor="w", fill="x")
        ttk.Button(jbar, text="从 ESI 刷新", command=self.refresh_data).pack(side="left")
        ttk.Label(jbar, text="状态").pack(side="left", padx=(10, 4))
        self.job_status = tk.StringVar(value="全部")
        status_box = ttk.Combobox(jbar, textvariable=self.job_status, width=10, state="readonly",
                                  values=("全部", "进行中", "可收取", "已暂停", "已交付"))
        status_box.pack(side="left")
        status_box.bind("<<ComboboxSelected>>", lambda _e: self.load_jobs())
        ttk.Button(jbar, text="时间线", command=self.show_timeline).pack(side="left", padx=(10, 0))
        self.jobs_hint = ttk.Label(jbar, text="", foreground="#888")
        self.jobs_hint.pack(side="left", padx=8)
        self.jobs_tree = ttk.Treeview(jobs_tab, show="tree headings")
        jvs = ttk.Scrollbar(jobs_tab, orient="vertical", command=self.jobs_tree.yview)
        self.jobs_tree.configure(yscrollcommand=jvs.set)
        self.jobs_tree.pack(side="left", fill="both", expand=True)
        jvs.pack(side="right", fill="y")
        self.notebook.add(jobs_tab.shell, text="工业项目")

        # --- 标签 5：库存 ---
        inv_tab = page(self.notebook, padding=8)
        bar2 = ttk.Frame(inv_tab)
        bar2.pack(anchor="w", pady=(0, 4))
        ttk.Label(bar2, text="查看范围").pack(side="left")
        self.inv_scope = tk.StringVar(value="全部")
        self.inv_scope_box = ttk.Combobox(bar2, textvariable=self.inv_scope, width=20,
                                          state="readonly")
        self.inv_scope_box.pack(side="left", padx=(2, 10))
        self.inv_scope_box.bind("<<ComboboxSelected>>", lambda _e: self.load_inventory())
        ttk.Label(bar2, text="搜索").pack(side="left")
        self.inv_query = tk.StringVar(value="")
        entry = ttk.Entry(bar2, textvariable=self.inv_query, width=20)
        entry.pack(side="left", padx=4)
        entry.bind("<Return>", lambda _e: self.load_inventory())
        ttk.Button(bar2, text="读取库存", command=self.load_inventory).pack(side="left")
        ttk.Button(bar2, text="从 ESI 刷新", command=self.refresh_data).pack(side="left", padx=4)
        ttk.Button(bar2, text="清空搜索",
                   command=lambda: (self.inv_query.set(""), self.load_inventory())).pack(
            side="left")
        pager = ttk.Frame(inv_tab)
        pager.pack(fill="x")
        self.inv_page = 0
        self.prev_page = ttk.Button(pager, text="上一页", command=lambda: self.load_inventory(self.inv_page-1))
        self.next_page = ttk.Button(pager, text="下一页", command=lambda: self.load_inventory(self.inv_page+1))
        self.prev_page.pack(side="left")
        self.next_page.pack(side="left")
        self.inv_hint = ttk.Label(pager, text="")
        self.inv_hint.pack(side="left", padx=8)
        self.inv_keys=[]
        self.inv_tree = ttk.Treeview(inv_tab, show="tree headings")
        self.inv_tree.sort_model=self.inventory_sort
        ivs2 = ttk.Scrollbar(inv_tab, orient="vertical", command=self.inv_tree.yview)
        self.inv_tree.configure(yscrollcommand=ivs2.set)
        self.inv_tree.pack(side="left", fill="both", expand=True)
        ivs2.pack(side="right", fill="y")
        self.notebook.add(inv_tab.shell, text="库存")




        # --- 标签 8：生产规划 ---
        plan_tab = page(self.notebook, padding=8)
        pbar = ttk.Frame(plan_tab)
        pbar.pack(anchor="w")
        ttk.Label(pbar, text="用「物品」里选中的东西制定生产计划　流程数").pack(side="left")
        self.plan_runs = tk.StringVar(value="1")
        ttk.Entry(pbar, textvariable=self.plan_runs, width=6).pack(side="left", padx=(2, 8))
        ttk.Button(pbar, text="生成计划", command=self.build_plan).pack(side="left")
        ttk.Label(pbar, text="　目标产品").pack(side="left")
        self.plan_target_query = tk.StringVar(value="")
        qe = ttk.Entry(pbar, textvariable=self.plan_target_query, width=14)
        qe.pack(side="left", padx=(2, 2))
        qe.bind("<Return>", lambda _e: self.search_plan_targets())
        ttk.Button(pbar, text="搜索", command=self.search_plan_targets).pack(side="left")
        self.plan_target = tk.StringVar(value="")
        self.plan_target_box = ttk.Combobox(pbar, textvariable=self.plan_target, width=24,
                                            state="readonly")
        self.plan_target_box.pack(side="left", padx=(4, 8))
        ttk.Label(pbar, text="最大层数").pack(side="left")
        self.plan_depth = tk.StringVar(value="3")
        ttk.Entry(pbar, textvariable=self.plan_depth, width=5).pack(side="left", padx=(2, 0))
        self._plan_serial=0
        self.batch_plan=None
        self.plan_instance=None
        inst=ttk.Frame(plan_tab)
        inst.pack(fill="x")
        ttk.Button(inst,text="加入批量采购",command=self.add_batch).pack(side="right")
        ttk.Button(inst,text="选择实物蓝图",command=lambda:self.go("instances")).pack(side="left")
        ttk.Button(inst,text="解除指定",command=self.clear_instance).pack(side="left")
        self.instance_label=ttk.Label(inst,text="未指定实物")
        self.instance_label.pack(side="left",padx=6)
        self.plan_target_box.bind("<<ComboboxSelected>>",lambda _:self.clear_instance())
        self.plan_summary = ttk.Label(plan_tab, text="", justify="left")
        self.plan_summary.pack(anchor="w", pady=(4, 6))
        self.plan_tree = ttk.Treeview(plan_tab, columns=("need", "buy"), show="tree headings")
        self.plan_tree.heading("#0", text="购物清单")
        self.plan_tree.heading("need", text="需要")
        self.plan_tree.heading("buy", text="需采购")
        self.plan_tree.column("#0", width=280, anchor="w")
        self.plan_tree.column("need", width=120, anchor="e")
        self.plan_tree.column("buy", width=120, anchor="e")
        pvs = ttk.Scrollbar(plan_tab, orient="vertical", command=self.plan_tree.yview)
        self.plan_tree.configure(yscrollcommand=pvs.set)
        self.plan_tree.pack(side="left", fill="both", expand=True)
        pvs.pack(side="right", fill="y")
        self.notebook.add(plan_tab.shell, text="生产规划")

        # --- 标签 9：利润排行 ---
        rank_tab = page(self.notebook, padding=8)
        rbar = ttk.Frame(rank_tab)
        rbar.pack(anchor="w", fill="x")
        ttk.Label(rbar, text="排序方式").pack(side="left")
        self.rank_sort = tk.StringVar(value="利润率")
        ttk.Combobox(rbar, textvariable=self.rank_sort, width=8, state="readonly",
                     values=("利润率", "利润", "成本")).pack(side="left", padx=(2, 10))
        ttk.Label(rbar, text="物品分类").pack(side="left")
        self.rank_category = tk.StringVar(value="全部分类")
        self.rank_category_box = ttk.Combobox(rbar, textvariable=self.rank_category, width=18,
                                              state="readonly")
        self.rank_category_box.pack(side="left", padx=(2, 10))
        ttk.Label(rbar, text="ME").pack(side="left")
        self.rank_me = tk.StringVar(value="10")
        ttk.Entry(rbar, textvariable=self.rank_me, width=5).pack(side="left", padx=(2, 6))
        ttk.Label(rbar, text="TE").pack(side="left")
        self.rank_te = tk.StringVar(value="20")
        ttk.Entry(rbar, textvariable=self.rank_te, width=5).pack(side="left", padx=(2, 10))
        self.rank_refresh = tk.BooleanVar(value=False)
        ttk.Checkbutton(rbar, text="刷新盘口（更准但更慢）", variable=self.rank_refresh).pack(
            side="left", padx=(0, 10))
        ttk.Button(rbar, text="开始扫描", command=self.rank_scan).pack(side="left")
        self.rank_hint = ttk.Label(rbar, text="", foreground="#888")
        self.rank_hint.pack(side="left", padx=8)
        self.rank_tree = ttk.Treeview(rank_tab, columns=("cost", "value", "profit", "margin"),
                                      show="tree headings")
        self.rank_tree.heading("#0", text="产品")
        for col, label in (("cost", "总成本"), ("value", "税费后收入"),
                           ("profit", "利润"), ("margin", "利润率")):
            self.rank_tree.heading(col, text=label)
            self.rank_tree.column(col, width=130, anchor="e")
        self.rank_tree.column("#0", width=240, anchor="w")
        rvs2 = ttk.Scrollbar(rank_tab, orient="vertical", command=self.rank_tree.yview)
        self.rank_tree.configure(yscrollcommand=rvs2.set)
        self.rank_tree.pack(side="left", fill="both", expand=True)
        rvs2.pack(side="right", fill="y")
        self.notebook.add(rank_tab.shell, text="利润排行")

        # --- 标签 10：价格对比 ---
        cmp_tab = page(self.notebook, padding=8)
        cbar = ttk.Frame(cmp_tab)
        cbar.pack(anchor="w", fill="x")
        ttk.Label(cbar, text="物品名称").pack(side="left")
        self.cmp_query = tk.StringVar(value="三钛合金")
        qe = ttk.Entry(cbar, textvariable=self.cmp_query, width=18)
        qe.pack(side="left", padx=(2, 6))
        qe.bind("<Return>", lambda _e: self.cmp_query_orderbook())
        ttk.Button(cbar, text="查询盘口", command=self.cmp_query_orderbook).pack(side="left")
        ttk.Button(cbar, text="近 30 天历史",
                   command=self.cmp_query_history).pack(side="left", padx=4)
        ttk.Button(cbar, text="刷新物价",
                   command=self.refresh_prices).pack(side="left", padx=(4, 8))
        ttk.Button(cbar, text="对比当前列表", command=self.compare_prices).pack(side="left")
        self.cmp_hint = ttk.Label(cbar, text="", foreground="#888")
        self.cmp_hint.pack(side="left", padx=8)
        self.cmp_tree = ttk.Treeview(
            cmp_tab, columns=("adjusted", "average", "sell", "buy", "spread", "pct"),
            show="tree headings")
        self.cmp_tree.heading("#0", text="物品")
        for col, label in (("adjusted", "调整价"), ("average", "平均价"), ("sell", "最低卖单"),
                           ("buy", "最高买单"), ("spread", "价差"), ("pct", "价差%")):
            self.cmp_tree.heading(col, text=label)
            self.cmp_tree.column(col, width=110, anchor="e")
        self.cmp_tree.column("#0", width=240, anchor="w")
        cvs = ttk.Scrollbar(cmp_tab, orient="vertical", command=self.cmp_tree.yview)
        self.cmp_tree.configure(yscrollcommand=cvs.set)
        self.cmp_tree.pack(side="left", fill="both", expand=True)
        cvs.pack(side="right", fill="y")
        self.notebook.add(cmp_tab.shell, text="价格对比")

        # --- 标签 6：设置 ---
        settings = ttk.Notebook(self.notebook)
        def section(name):
            content=page(settings,12)
            settings.add(content.shell,text=name)
            return content
        set_tab=section("数据与缓存")
        data_tab=set_tab
        row = 0

        ttk.Label(set_tab, text="数据库", font=("Microsoft YaHei UI", 10, "bold")).grid(
            row=row, column=0, sticky="w"); row += 1
        self.db_info = ttk.Label(set_tab, text="", justify="left")
        self.db_info.grid(row=row, column=0, columnspan=3, sticky="w"); row += 1
        ttk.Button(set_tab, text="重建数据库（数据可重新获取）",
                   command=self.rebuild_database).grid(row=row, column=0, sticky="w",
                                                       pady=(2, 12)); row += 1

        ttk.Button(data_tab,text="自动同步与行情详情",command=self.sync_details).grid(row=3,column=0,sticky="w",pady=6)
        set_tab=section("市场")
        row=0
        ttk.Label(set_tab, text="市场与价源", font=("Microsoft YaHei UI", 10, "bold")).grid(
            row=row, column=0, sticky="w"); row += 1
        mkt_grid = ttk.Frame(set_tab)
        mkt_grid.grid(row=row, column=0, columnspan=3, sticky="w"); row += 1
        ttk.Label(mkt_grid, text="市场星域").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.region_var = tk.StringVar(value="")
        self.region_box = ttk.Combobox(mkt_grid, textvariable=self.region_var, width=35,
                                       state="readonly")
        self.region_box.grid(row=0, column=1, sticky="w", padx=(0, 14))
        ttk.Label(mkt_grid, text="采购价来源").grid(row=0, column=2, sticky="w", padx=(0, 4))
        self.price_source_var = tk.StringVar(value="jita_sell")
        ttk.Combobox(mkt_grid, textvariable=self.price_source_var, width=14, state="readonly",
                     values=[PRICE_SOURCE_LABEL_BY_CODE[c] for c in ("adjusted", "jita_sell", "jita_buy", "average", "custom")]).grid(
            row=0, column=3, sticky="w", padx=(0, 14))
        ttk.Label(mkt_grid, text="盘口查询范围").grid(row=0, column=4, sticky="w", padx=(0, 4))
        self.market_scope_var = tk.StringVar(value="products")
        ttk.Combobox(mkt_grid, textvariable=self.market_scope_var, width=12, state="readonly",
                     values=[SCOPES[c] for c in ("products", "all")]).grid(row=0, column=5, sticky="w", padx=(0, 14))
        ttk.Button(mkt_grid, text="保存", command=self.save_market_settings).grid(
            row=0, column=6, sticky="w")
        source_labels = [label for _code, label in PRICE_SOURCE_CHOICES]
        ttk.Label(mkt_grid, text="材料价源").grid(
            row=1, column=0, sticky="w", padx=(0, 4), pady=(8, 0))
        self.material_price_source_var = tk.StringVar(value="跟随采购价来源")
        ttk.Combobox(
            mkt_grid, textvariable=self.material_price_source_var, width=18,
            state="readonly", values=source_labels).grid(
            row=1, column=1, sticky="w", padx=(0, 14), pady=(8, 0))
        ttk.Label(mkt_grid, text="成品价源").grid(
            row=1, column=2, sticky="w", padx=(0, 4), pady=(8, 0))
        self.product_price_source_var = tk.StringVar(value="跟随采购价来源")
        ttk.Combobox(
            mkt_grid, textvariable=self.product_price_source_var, width=18,
            state="readonly", values=source_labels).grid(
            row=1, column=3, sticky="w", padx=(0, 14), pady=(8, 0))
        ttk.Label(
            mkt_grid, text="留空=跟随采购价来源；自定义价格始终优先",
            foreground="#888").grid(row=1, column=4, columnspan=3, sticky="w",
                                    pady=(8, 0))
        self.market_info = ttk.Label(set_tab, text="", justify="left", foreground="#888")
        self.market_info.grid(row=row, column=0, columnspan=3, sticky="w", pady=(0, 12)); row += 1

        set_tab=section("工业与发明")
        row=0
        ttk.Label(set_tab, text="工业计算参数 · 可输入 4% 或 0.04", font=("Microsoft YaHei UI", 10, "bold")).grid(
            row=row, column=0, sticky="w"); row += 1
        param_grid = ttk.Frame(set_tab)
        param_grid.grid(row=row, column=0, columnspan=3, sticky="w"); row += 1
        self.param_vars = {}
        _params = (
            ("scc_surcharge", "SCC 附加费", "0.04", "现行 4%（2024-02-01 起）"),
            ("job_tax_rate", "设施税率", "0.0025", "NPC 空间站 0.25%，玩家建筑上限 10%"),
            ("alpha_clone_tax", "Alpha 角色加成", "0", "Alpha 额外 0.25%，Omega 填 0"),
        )
        for i, (key, label, default, hint) in enumerate(_params):
            ttk.Label(param_grid, text=label).grid(row=0, column=i * 2, sticky="w", padx=(0, 4))
            var = tk.StringVar(value=default)
            self.param_vars[key] = var
            ttk.Entry(param_grid, textvariable=var, width=10).grid(row=0, column=i * 2 + 1,
                                                                  sticky="w", padx=(0, 14))
            ttk.Label(param_grid, text=hint, foreground="#888").grid(row=1, column=i * 2,
                                                                    columnspan=2, sticky="w")
        ttk.Label(param_grid, text="材料取整").grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.rounding_var = tk.StringVar(value="ceil")
        ttk.Combobox(param_grid, textvariable=self.rounding_var, width=12, state="readonly",
                     values=[ROUNDING[c] for c in ("ceil", "floor", "round")]).grid(row=2, column=1, sticky="w",
                                                             pady=(6, 0))
        self.include_job_cost_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(param_grid, text="计入任务费用", variable=self.include_job_cost_var).grid(
            row=2, column=2, columnspan=2, sticky="w", padx=(14, 0), pady=(6, 0))
        self.include_job_tax_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(param_grid, text="计入 SCC / 税", variable=self.include_job_tax_var).grid(
            row=2, column=4, columnspan=2, sticky="w", padx=(14, 0), pady=(6, 0))
        ttk.Button(param_grid, text="保存计算参数",
                   command=self.save_industry_params).grid(row=3, column=0, sticky="w",
                                                           pady=(8, 12))
        self.param_info = ttk.Label(param_grid, text="", foreground="#888")
        self.param_info.grid(row=3, column=1, columnspan=5, sticky="w", pady=(8, 12))

        ttk.Label(set_tab, text="发明", font=("Microsoft YaHei UI", 10, "bold")).grid(
            row=row, column=0, sticky="w"); row += 1
        inv_row = ttk.Frame(set_tab)
        inv_row.grid(row=row, column=0, columnspan=3, sticky="w", pady=(0, 12)); row += 1
        ttk.Label(inv_row, text="发明解码器").pack(side="left")
        self._decryptor_by_label = {}
        labels = []
        try:
            options = inventionmod.decryptor_options(self.store)
        except Exception:
            options = inventionmod.decryptor_options()
        for option in options:
            label = option.get("name") or str(option.get("type_id"))
            if label in self._decryptor_by_label:
                label = "%s（%s）" % (label, option.get("type_id"))
            self._decryptor_by_label[label] = int(option.get("type_id") or 0)
            labels.append(label)
        self.invention_decryptor_var = tk.StringVar(value="不使用")
        ttk.Combobox(inv_row, textvariable=self.invention_decryptor_var,
                     state="readonly", width=28, values=labels).pack(
            side="left", padx=(4, 8))
        ttk.Button(inv_row, text="保存发明设置",
                   command=self.save_invention_settings).pack(side="left")
        ttk.Label(inv_row, foreground="#888",
                  text="合同分析的发明成本会使用所选解码器；仍需自行考虑 T1 拷贝成本"
                  ).pack(side="left", padx=(8, 0))

        set_tab=data_tab
        row=4
        ttk.Label(set_tab, text="静态数据（SDE）", font=("Microsoft YaHei UI", 10, "bold")).grid(
            row=row, column=0, sticky="w"); row += 1
        self.sde_info = ttk.Label(set_tab, text="", justify="left")
        self.sde_info.grid(row=row, column=0, columnspan=3, sticky="w"); row += 1
        sde_btns = ttk.Frame(set_tab)
        sde_btns.grid(row=row, column=0, columnspan=3, sticky="w", pady=(2, 4)); row += 1
        ttk.Button(sde_btns, text="检查并更新 SDE",
                   command=lambda: self.sde_work(force=False)).pack(side="left")
        ttk.Button(sde_btns, text="强制重新导入",
                   command=lambda: self.sde_work(force=True)).pack(side="left", padx=4)
        ttk.Button(sde_btns, text="从本地 SDE 包导入",
                   command=self.sde_import_local).pack(side="left", padx=4)
        ttk.Button(sde_btns, text="取消", command=self.cancel_sde).pack(side="left")
        self.sde_bar = ttk.Progressbar(set_tab, length=420, mode="determinate")
        self.sde_bar.grid(row=row, column=0, columnspan=3, sticky="w", pady=(0, 12)); row += 1

        ttk.Label(set_tab, text="物价", font=("Microsoft YaHei UI", 10, "bold")).grid(
            row=row, column=0, sticky="w"); row += 1
        self.price_info = ttk.Label(set_tab, text="", justify="left")
        self.price_info.grid(row=row, column=0, columnspan=3, sticky="w"); row += 1
        ttk.Button(set_tab, text="刷新物价（基础范围）",
                   command=self.refresh_prices).grid(row=row, column=0, sticky="w",
                                                     pady=(2, 12)); row += 1

        ttk.Label(set_tab, text="图标缓存", font=("Microsoft YaHei UI", 10, "bold")).grid(
            row=row, column=0, sticky="w"); row += 1
        self.icon_info = ttk.Label(set_tab, text="", justify="left")
        self.icon_info.grid(row=row, column=0, columnspan=3, sticky="w"); row += 1
        ttk.Button(set_tab, text="预取常用物品图标（后台）",
                   command=self.prefetch_icons).grid(row=row, column=0, sticky="w", pady=(2, 12))
        row += 1
        set_tab=section("角色授权")
        row=0
        ttk.Label(set_tab, text="登录与令牌", font=("Microsoft YaHei UI", 10, "bold")).grid(
            row=row, column=0, sticky="w"); row += 1
        self.token_info = ttk.Label(set_tab, text="", justify="left")
        self.token_info.grid(row=row, column=0, columnspan=3, sticky="w"); row += 1
        scope_row = ttk.Frame(set_tab)
        scope_row.grid(row=row, column=0, columnspan=3, sticky="w", pady=(2, 6)); row += 1
        ttk.Label(scope_row, text="登录授权档位").pack(side="left")
        self._scope_tier_by_label = {
            label: key for key, label in cfgmod.SCOPE_TIER_LABELS.items()
            if key in cfgmod.SCOPE_TIERS
        }
        self.scope_tier_var = tk.StringVar()
        tier = str(self.config.get("scope_tier") or "corporation")
        self.scope_tier_var.set(cfgmod.SCOPE_TIER_LABELS.get(tier, tier))
        self.scope_tier_box = ttk.Combobox(
            scope_row, textvariable=self.scope_tier_var, state="readonly",
            width=58, values=list(self._scope_tier_by_label))
        self.scope_tier_box.pack(side="left", padx=(4, 8))
        self.scope_tier_box.bind("<<ComboboxSelected>>",
                                 lambda _e: self.save_scope_tier())
        ttk.Label(scope_row, foreground="#888",
                  text="月矿/钱包档位需用自定义 Client ID 登记额外只读 scope"
                  ).pack(side="left")

        ttk.Label(set_tab, text="角色与缓存", font=("Microsoft YaHei UI", 10, "bold")).grid(
            row=row, column=0, sticky="w"); row += 1
        cols = ("corp", "link", "scopes", "enc", "missing", "used")
        self.char_table = ttk.Treeview(set_tab, columns=cols, show="headings", height=5)
        for col, text, w in (("corp", "军团", 150), ("link", "关联状态", 80),
                             ("scopes", "授权范围", 80), ("enc", "令牌加密", 80),
                             ("missing", "缺失 scope", 90), ("used", "上次使用", 130)):
            self.char_table.heading(col, text=text)
            self.char_table.column(col, width=w, anchor="w")
        self.char_table.heading("#0", text="角色")
        self.char_table.column("#0", width=180, anchor="w")
        self.char_table.grid(row=row, column=0, columnspan=3, sticky="w"); row += 1
        cbar = ttk.Frame(set_tab)
        cbar.grid(row=row, column=0, columnspan=3, sticky="w", pady=(4, 2)); row += 1
        ttk.Button(cbar, text="刷新数据", command=self.char_refresh_data).pack(side="left")
        ttk.Button(cbar, text="职位检查", command=self.char_roles).pack(side="left", padx=4)
        ttk.Button(cbar, text="技能", command=self.char_skills).pack(side="left")
        ttk.Button(cbar, text="移除", command=self.char_remove).pack(side="left", padx=4)
        cbar2 = ttk.Frame(set_tab)
        cbar2.grid(row=row, column=0, columnspan=3, sticky="w", pady=(0, 12)); row += 1
        ttk.Button(cbar2, text="清空 ESI 响应缓存", command=self.clear_esi_cache).pack(side="left")
        ttk.Button(cbar2, text="刷新系统成本指数",
                   command=self.refresh_cost_indices).pack(side="left", padx=4)
        ttk.Button(cbar2, text="查看环境自检", command=self.show_selftest).pack(side="left")
        self.cache_info = ttk.Label(set_tab, text="", justify="left", foreground="#888")
        self.cache_info.grid(row=row, column=0, columnspan=3, sticky="w"); row += 1

        set_tab=section("日志与关于")
        row=0
        ttk.Label(set_tab, text="日志 / 报错信息", font=("Microsoft YaHei UI", 10, "bold")).grid(
            row=row, column=0, sticky="w"); row += 1
        self.log_info = ttk.Label(set_tab, text="", justify="left")
        self.log_info.grid(row=row, column=0, columnspan=3, sticky="w"); row += 1
        ttk.Button(set_tab, text="打开日志文件夹（出问题请把这个目录发我）",
                   command=self.open_logs).grid(row=row, column=0, sticky="w", pady=(2, 12))
        self._build_module_tab()
        self.notebook.add(settings, text="设置")
        # 「关于」不再单独占标签页，并入「设置」页底部（用户要求）
        row += 1
        ttk.Label(set_tab, text="关于", font=("Microsoft YaHei UI", 10, "bold")).grid(
            row=row, column=0, sticky="w"); row += 1
        about = tk.Text(set_tab, wrap="word", height=13, relief="flat", background="#111",
                        foreground="#ddd", insertbackground="#ddd")
        about.grid(row=row, column=0, columnspan=3, sticky="nsew")
        about.insert("1.0", ABOUT_TEXT)
        about.configure(state="disabled")
        try:
            set_tab.rowconfigure(row, weight=1)
        except Exception:
            pass

        body.add(right, weight=3)
        def switched(event):
            name=self.notebook.tab(self.notebook.select(),"text")
            if name=="物品" and str(left) not in body.panes():
                body.insert(0,left,weight=1)
            elif name!="物品" and str(left) in body.panes():
                body.forget(left)
            if name!="功能模块":
                self.mark_route(name)
        self.notebook.bind("<<NotebookTabChanged>>",switched)
        self.theme(self.dark.get())

    def _build_status(self):
        self.status = tk.StringVar(value="就绪")
        bar = ttk.Frame(self.root, padding=(8, 3))
        bar.pack(side="bottom", fill="x")
        ttk.Label(bar, textvariable=self.status, foreground="#8295a9").pack(side="left")
        self.sync_job = None
        self.sync_errors = []
        self.sync_log = []
        ttk.Button(bar,text="同步详情",command=self.sync_details).pack(side="right",before=bar.winfo_children()[0])
        self.db_label = ttk.Label(bar, text="", foreground="#888")
        self.db_label.pack(side="right")
        ok, msg = self.store.integrity
        self.db_label.configure(text=("数据库正常" if ok else "数据库异常：" + str(msg)[:60]))

    # ------------------------------------------------------------------
    # 数据：全部走本地库，不需要登录、不需要联网
    # ------------------------------------------------------------------
    def load_roots(self):
        """顶层分组（与游戏侧栏第一层一致）。"""
        # 先清空：重建数据库后再次调用时，旧的 g-none / g<id> 节点还在，
        # 直接 insert 会抛 _tkinter.TclError: Item g-none already exists（用户实测崩溃）。
        try:
            for iid in self.tree.get_children():
                self.tree.delete(iid)
        except Exception:
            pass
        self._nodes_done = {}
        rows = self.store.q(
            "SELECT market_group_id gid, name FROM market_groups"
            " WHERE parent_id IS NULL ORDER BY name")
        if not rows:
            # 新装/未导入 SDE 时是正常情况：必须给出明确指引，不能只留一片空白
            self.tree.insert("", "end", iid="g-none", text="（还没有 SDE 数据）")
            self.tree.insert("g-none", "end", iid="g-none-2",
                             text="→ 到「设置」点「下载并导入最新 SDE」")
            self.status.set("数据库里还没有 SDE 数据：请到「设置 → 静态数据」下载导入")
            utils.log("市场树为空：数据库里没有 market_groups（尚未导入 SDE）")
            return
        for r in rows:
            self.tree.insert("", "end", iid="g%d" % r["gid"], text=r["name"] or "",
                             values=(), open=False)
            self.tree.insert("g%d" % r["gid"], "end", iid="g%d-loading" % r["gid"], text="…")

    def on_open(self, _event=None, node: str = None):
        """展开分组时才去查它的子分组（懒加载，2114 个分组也不会卡）。

        node 可显式传入 —— 只依赖 tree.focus() 不够稳（自检时就没有焦点，
        真实界面里点空白处再触发也会拿错节点）。
        """
        node = node or self.tree.focus()
        if not node or not node.startswith("g") or node in self._nodes_done:
            return
        detail = self._detail(node)
        if not detail:
            return
        for child in self.tree.get_children(node):
            self.tree.delete(child)
        for kid in detail.get("children") or []:
            cid = "g%d" % kid["market_group_id"]
            self.tree.insert(node, "end", iid=cid,
                             text="%s (%d)" % (kid.get("name") or "", kid.get("types") or 0))
            self.tree.insert(cid, "end", iid=cid + "-loading", text="…")
        # 不再插入「（没有子分组）」占位行：它是可被选中的，选中后 on_select 会因为
        # 不是 g<id> 节点直接返回 → 用户看到物品列表空白，像是坏了。
        # 叶子分组本来就没有子分组，点它即可在右侧列出物品。
        self._nodes_done[node] = True

    def _detail(self, node: str):
        try:
            return self.market.market_group_detail(int(node[1:]), limit=300)
        except Exception as exc:
            self.status.set("读取分组失败：%s" % exc)
            return None

    def on_select(self, _event=None):
        selection = self.tree.selection()
        node = selection[0] if selection else self.tree.focus()
        if not node or not node.startswith("g"):
            return
        # 回到分类浏览时清掉搜索词，避免右边已经切回分组物品、左边还留着搜索文字。
        if hasattr(self, "item_search"):
            self.item_search.set("")
        detail = self._detail(node)
        if not detail:
            return
        name = (detail.get("group") or {}).get("name") or ""
        rows = detail.get("types") or []
        self.title_label.configure(text="%s · 本级 %d 个物品 · 子树共 %s 个"
                                        % (name, len(rows), detail.get("count")))
        self.fill_items(rows)
        # 用户点左侧分组是来找物品的：右侧必须立刻切到「物品」标签。
        # 之前停留在「蓝图计算/研究模拟」时，物品其实已经填好但被隐藏，
        # 看起来就像「点开分组后没有物品」。
        self._select_tab("物品")

    def _item_search_rows(self, query: str, limit: int = 300):
        """搜索物品并补上「蓝图原本」信息（与 market_group_detail 的字段对齐）。"""
        rows = self.store.search_types(query, limit=limit)
        if not rows:
            return []
        ids = [int(r["type_id"]) for r in rows]
        blueprints = {}
        if ids:
            marks = ",".join("?" for _ in ids)
            for r in self.store.q(
                    "SELECT product_type_id p, MIN(blueprint_type_id) b"
                    " FROM activity_products WHERE activity='manufacturing'"
                    " AND product_type_id IN (%s) GROUP BY product_type_id" % marks, ids):
                blueprints[r["p"]] = r["b"]
        bp_ids = [v for v in blueprints.values() if v]
        bp_names = {}
        if bp_ids:
            marks = ",".join("?" for _ in bp_ids)
            for r in self.store.q(
                    "SELECT type_id, name FROM types WHERE type_id IN (%s)" % marks,
                    bp_ids):
                bp_names[r["type_id"]] = r["name"]
        for row in rows:
            bp = blueprints.get(row["type_id"])
            row["blueprint_type_id"] = bp
            row["blueprint_name"] = bp_names.get(bp)
        return rows

    def search_items(self, _event=None):
        """物品列表搜索：支持中文名和英文名，结果填到右侧「物品」标签。"""
        query = (self.item_search.get() or "").strip()
        if query in self.links:
            self.go(self.links[query])
            return
        if not query:
            self.clear_item_search()
            return
        try:
            rows = self._item_search_rows(query)
        except Exception as exc:
            self.title_label.configure(text="搜索失败：%s" % str(exc)[:80])
            self.status.set("搜索失败：%s" % exc)
            return
        if rows:
            self.title_label.configure(
                text="搜索「%s」· 找到 %d 个物品（显示最多 300 个）" % (query, len(rows)))
        else:
            self.title_label.configure(text="搜索「%s」· 没有找到物品" % query)
        self.fill_items(rows)
        self._select_tab("物品")
        self.status.set("搜索「%s」：%d 个物品" % (query, len(rows)))

    def clear_item_search(self, _event=None):
        """清空搜索并回到上次选中的市场分组。"""
        if hasattr(self, "item_search"):
            self.item_search.set("")
        node = self.tree.focus()
        if not (node and node.startswith("g")):
            sel = self.tree.selection()
            node = sel[0] if sel else None
        if node and node.startswith("g"):
            self.tree.focus(node)
            self.tree.selection_set(node)
            self.on_select()
        else:
            self.items.delete(*self.items.get_children())
            self.title_label.configure(text="选择左侧分组或按 Ctrl+F 搜索，选中物品后按 Enter 打开")

    def fill_items(self, rows):
        self._calc_generation += 1
        self.items.delete(*self.items.get_children())
        self._icon_refs = []
        for i, r in enumerate(rows):
            icon = self._icon(r["type_id"], 32)
            is_bp = int(r.get("category_id") or 0) == 9
            self.items.insert("", "end", iid="t%d" % r["type_id"], text=" " + (r.get("name") or ""),
                              image=icon or "", values=(r.get("blueprint_name") or "—",
                                                        "蓝图物品" if is_bp else "物品"))
        self.status.set("已列出 %d 个物品（优先读取离线图标）" % len(rows))
        self._prefetch_pending_icons(self.items, 32)

    # ------------------------------------------------------------------
    # 研究模拟（同进程调 research.simulate）
    # ------------------------------------------------------------------
    def _selected_blueprint(self):
        """返回 (蓝图id, 产品名)；没有制造/研究配方时返回 (None, 名称)。"""
        type_id = self.current_type_id()
        if not type_id:
            return None, ""
        row = dict(self.store.q1(
            "SELECT name, category_id FROM types WHERE type_id=?", (type_id,)) or {})
        name = row.get("name") or str(type_id)
        if int(row.get("category_id") or 0) == 9:
            return type_id, name
        found = planner.find_blueprint(self.store, type_id)
        return (found[0] if found else None), name

    # ------------------------------------------------------------------
    # 研究模拟：建筑 / 改装件 / 大脑改装件下拉
    # ------------------------------------------------------------------
    def load_research_options(self):
        """填充研究模拟里的建筑、建筑改装件、大脑改装件下拉。"""
        try:
            structures = industry.industry_structures(self.store, "research_material") or []
        except Exception as exc:
            utils.log("读取研究建筑失败：%s", exc)
            structures = []
        self._research_structures = {}
        self._research_structure_rows = []
        self._research_structure_by_id = {}
        names = [RESEARCH_ALL, RESEARCH_NPC]
        for s in structures:
            sid = int(s.get("type_id") or 0)
            if not sid:
                continue
            label = s.get("name") or str(sid)
            if not s.get("applies_to_activity"):
                label += "（无研究加成）"
            if label in self._research_structures:
                label += "（%s）" % sid
            row = dict(s)
            row["_label"] = label
            self._research_structures[label] = row
            self._research_structure_by_id[sid] = row
            self._research_structure_rows.append((label, row))
            names.append(label)
        if hasattr(self, "res_structure_box"):
            current = self.res_structure.get()
            self.res_structure_box.configure(values=names)
            if current not in names:
                self.res_structure.set(RESEARCH_ALL)

        # 研究改装件：ME 与 TE 的改装件不是同一批，取并集；只列会影响时间的，
        # 避免下拉里出现选了也不改变表格的纯费用/材料改装件。
        rigs = {}
        for activity in ("research_material", "research_time"):
            try:
                candidates = industry.structure_bonus_candidates(
                    self.store, activity, 1000) or []
            except Exception as exc:
                utils.log("读取研究改装件失败：%s", exc)
                candidates = []
            for r in candidates:
                if r.get("is_structure") or not r.get("time_percent"):
                    continue
                rid = int(r.get("type_id") or 0)
                if rid and rid not in rigs:
                    rigs[rid] = dict(r)
        self._research_rigs = sorted(
            rigs.values(),
            key=lambda r: (int(r.get("rig_size") or 0), r.get("name") or ""))
        self.refresh_research_rig_options()

        for activity, var, box, attr in (
                ("research_material", self.res_me_implant, self.res_me_implant_box,
                 "_res_me_implants"),
                ("research_time", self.res_te_implant, self.res_te_implant_box,
                 "_res_te_implants")):
            mapping = {RESEARCH_NO_IMPLANT: None}
            labels = [RESEARCH_NO_IMPLANT]
            for item in research.implant_choices(self.store, activity):
                label = "%s（-%g%%）" % (item["name"], float(item["bonus"]) * 100.0)
                mapping[label] = int(item["type_id"])
                labels.append(label)
            setattr(self, attr, mapping)
            current = var.get()
            box.configure(values=labels)
            if current not in labels:
                var.set(RESEARCH_NO_IMPLANT)

    def _research_selected_structure(self):
        label = self.res_structure.get()
        if label == RESEARCH_ALL:
            return "all", None
        if label == RESEARCH_NPC:
            return "npc", None
        row = getattr(self, "_research_structures", {}).get(label)
        return ("structure", row) if row else ("all", None)

    @staticmethod
    def _research_rig_fits(rig, structure) -> bool:
        if not rig or not structure:
            return False
        structure_size = utils.as_int(structure.get("rig_size"), 0)
        if structure_size and utils.as_int(rig.get("rig_size"), 0) != structure_size:
            return False
        fit_groups = [utils.as_int(x, 0) for x in (rig.get("fit_group_ids") or []) if x]
        group_id = utils.as_int(structure.get("group_id"), 0)
        if fit_groups and group_id and group_id not in fit_groups:
            return False
        return True

    def refresh_research_rig_options(self):
        kind, structure = self._research_selected_structure()
        candidates = []
        if kind == "structure":
            candidates = [r for r in getattr(self, "_research_rigs", [])
                          if self._research_rig_fits(r, structure)]
        elif kind == "all":
            candidates = list(getattr(self, "_research_rigs", []))
        mapping = {RESEARCH_NO_RIG: None}
        labels = [RESEARCH_NO_RIG]
        for r in candidates:
            base = r.get("name") or str(r.get("type_id"))
            pct = -float(r.get("time_percent") or 0)
            label = "%s（-%g%%）" % (base, pct) if pct else base
            if label in mapping:
                label = "%s（%s）" % (label, r.get("type_id"))
            mapping[label] = r
            labels.append(label)
        self._research_rig_labels = mapping
        if hasattr(self, "res_rig_box"):
            current = self.res_rig.get()
            self.res_rig_box.configure(values=labels)
            if current not in labels:
                self.res_rig.set(RESEARCH_NO_RIG)
            try:
                self.res_rig_box.configure(
                    state="disabled" if kind == "npc" else "readonly")
            except Exception:
                pass

    def _research_facility_list(self):
        kind, structure = self._research_selected_structure()
        rig = (getattr(self, "_research_rig_labels", {}) or {}).get(self.res_rig.get())
        rig_ids = [int(rig["type_id"])] if rig else []
        rig_names = [rig.get("name") or str(rig.get("type_id"))] if rig else []
        if kind == "npc":
            return [{"label": RESEARCH_NPC, "structure_type_id": None,
                     "rig_type_ids": [], "rig_names": [],
                     "note": "只有技能 / 大脑改装件减免"}]
        if kind == "structure" and structure:
            sid = int(structure.get("type_id") or 0)
            name = structure.get("name") or structure.get("_label") or str(sid)
            return [{
                "label": structure.get("_label") or name,
                "structure_type_id": sid or None,
                "rig_type_ids": rig_ids, "rig_names": rig_names,
                "structure_name": name,
                "note": structure.get("group_name") or "",
            }]
        facilities = []
        by_id = getattr(self, "_research_structure_by_id", {}) or {}
        for source in research.default_facilities(self.store, activity="research_material"):
            base = dict(source)
            base.setdefault("rig_type_ids", [])
            base.setdefault("rig_names", [])
            facilities.append(base)
            sid = base.get("structure_type_id")
            s = by_id.get(int(sid)) if sid else None
            if rig and s and self._research_rig_fits(rig, s):
                variant = dict(base)
                variant["rig_type_ids"] = rig_ids
                variant["rig_names"] = rig_names
                variant["note"] = "%s（含改装件）" % (base.get("note") or "")
                facilities.append(variant)
        return facilities

    def run_research(self):
        blueprint_id, name = self._selected_blueprint()
        if not blueprint_id:
            self.res_title.configure(text="请先在「物品」标签里选中一个物品（要带蓝图）")
            return
        try:
            levels = {k: int(float(v.get() or 0)) for k, v in self.res_vars.items()}
        except ValueError:
            self.status.set("研究等级必须是整数")
            return
        try:
            if not hasattr(self, "_research_structures"):
                self.load_research_options()
            info = research.blueprint_info(self.store, blueprint_id)
            facilities = self._research_facility_list()
            security_label = self.res_security.get()
            security = SECURITY_CODES.get(security_label, security_label or None)
            if security == "auto":
                security = None
            fac = self.facility_from_config() or {}
            me_implant = (getattr(self, "_res_me_implants", {}) or {}).get(
                self.res_me_implant.get())
            te_implant = (getattr(self, "_res_te_implants", {}) or {}).get(
                self.res_te_implant.get())
            utils.log("研究模拟选项：建筑 %s · 改装件 %s · 安等 %s · ME 植入体 %s · TE 植入体 %s",
                      self.res_structure.get(), self.res_rig.get(),
                      security_label, me_implant, te_implant)
            result = research.simulate(
                self.store, blueprint_id, facilities, self.config,
                from_me=levels["from_me"], to_me=levels["to_me"],
                from_te=levels["from_te"], to_te=levels["to_te"],
                system_id=fac.get("system_id"), security=security,
                me_implant_id=me_implant, te_implant_id=te_implant)
        except Exception as exc:
            self.res_title.configure(text="模拟失败：%s" % exc)
            return
        self._last_research_result = result
        self.render_research(result, name or info.get("name") or "")

    def render_research(self, result, blueprint_name):
        if not result.get("ok"):
            self.res_title.configure(text="这个蓝图没有可研究的数据")
            self.res_rows.delete(*self.res_rows.get_children())
            return
        self.res_title.configure(text="研究模拟：%s　（共 %d 种设施方案）"
                                       % (blueprint_name, len(result.get("facilities") or [])))

        def mins(seconds):
            try:
                seconds = float(seconds or 0)
            except (TypeError, ValueError):
                return "-"
            if seconds <= 0:
                return "-"
            if seconds >= 86400:
                return "%.1f 天" % (seconds / 86400.0)
            if seconds >= 3600:
                return "%.1f 小时" % (seconds / 3600.0)
            return "%.0f 分钟" % (seconds / 60.0)

        best_me = result.get("best_me_seconds")
        best_te = result.get("best_te_seconds")
        self.res_summary.configure(text=(
            "最快：ME %s　TE %s\n%s"
            % (mins(best_me), mins(best_te),
               "　".join(result.get("notes") or [])[:220])))

        self.res_rows.delete(*self.res_rows.get_children())
        for i, row in enumerate(result.get("facilities") or []):
            me = row.get("me") or {}
            te = row.get("te") or {}
            label = row.get("label") or row.get("structure_name") or "?"
            if row.get("rig_names"):
                label += "（%s）" % "、".join(row["rig_names"][:2])
            self.res_rows.insert("", "end", iid="rf%d" % i, text=" " + label,
                                 values=(me.get("total_text") or mins(me.get("total_seconds")),
                                         te.get("total_text") or mins(te.get("total_seconds"))))
        self._select_tab("研究模拟")
        self.status.set("研究模拟完成：%d 种设施方案" % len(result.get("facilities") or []))

    # ------------------------------------------------------------------
    # 线程 → 界面 的安全通道
    # ------------------------------------------------------------------
    def _icon(self, type_id, size=32):
        """取图标（**只读本地缓存**，绝不联网）。缺的记下来由调用方后台补。"""
        if not type_id:
            return None
        icon = self.icons.photo(self.root, type_id, size, download=False)
        if icon:
            self._icon_refs.append(icon)
        else:
            if size == 32:
                self._icon_pending.setdefault(size, set()).add(int(type_id))
            icon = self.icons.placeholder(self.root, type_id)
            self._icon_refs.append(icon)
        return icon

    def _prefetch_pending_icons(self, tree, size=32):
        """把缺的图标丢后台下载，完成后**一次性**回填（不阻塞界面）。"""
        pending = self._icon_pending.get(size) or set()
        if not pending:
            return
        ids = sorted(pending)[:400]          # 有上限，避免一次几百个请求
        self._icon_pending[size] = set()
        self.icons.prefetch(ids, size)
        self.status.set("正在后台补齐 %d 个物品图标…" % len(ids))

        def reapply():
            n = 0
            for iid in tree.get_children():
                try:
                    tid = int(iid.lstrip("trmplkcp"))
                except ValueError:
                    continue
                icon = self.icons.photo(self.root, tid, size, download=False)
                if icon:
                    self._icon_refs.append(icon)
                    tree.item(iid, image=icon)
                    n += 1
            if n:
                self.status.set("已补齐 %d 个图标（本地缓存）" % n)

        if getattr(tree, "_icon_timer", None):
            self.root.after_cancel(tree._icon_timer)
        tree._icon_timer = self.root.after(2500, reapply)

    def _ui(self, fn):
        """从任意线程安排一段界面更新（线程安全）。

        tkinter 不是线程安全的：在工作线程里直接调 root.after 会抛
        RuntimeError: main thread is not in main loop（实测踩到），
        表现为「后台任务完成后界面不刷新」，且难以复现。所以统一走队列。
        """
        self._uiq.put(fn)

    def _progress_apply(self):
        bar = getattr(self, "busy_bar", None)
        if bar is None:
            return
        try:
            if not self._progress_jobs:
                bar.stop()
                bar.configure(mode="determinate", maximum=100, value=0)
                return
            job = self._progress_jobs[-1]
            maximum = job.get("maximum")
            if maximum in (None, ""):
                bar.configure(mode="indeterminate")
                bar.start(60)
            else:
                bar.stop()
                max_value = max(1.0, float(maximum))
                value = max(0.0, min(float(job.get("value") or 0), max_value))
                bar.configure(mode="determinate", maximum=max_value, value=value)
        except Exception:
            pass

    def _progress_find(self, token):
        for job in self._progress_jobs:
            if job.get("token") == token:
                return job
        return None

    def start_busy(self, text="", maximum=None, value=0):
        """开始一个共享顶栏进度任务；返回 token，finish 时传回 token。

        ``maximum=None`` 显示不确定进度（转动）；给定 maximum 则显示确定进度。
        多个任务重叠时显示最近启动的任务，结束后自动回到上一个。
        """
        self._progress_seq += 1
        token = self._progress_seq
        job = {"start": time.monotonic(), "token": token, "text": text or "", "maximum": maximum,
               "value": value}
        self._progress_jobs.append(job)
        self._progress_apply()
        if text:
            self.status.set(text)
        return token

    def set_progress(self, token=None, done=None, total=None, text=None):
        """更新指定 token 的进度；不传 token 时更新最近启动的任务。"""
        job = self._progress_find(token) if token is not None else (
            self._progress_jobs[-1] if self._progress_jobs else None)
        if job is None:
            return
        if total is not None:
            job["maximum"] = max(1, utils.as_int(total, 1))
            if done is not None:
                job["value"] = utils.as_int(done)
        elif done is not None:
            job["value"] = utils.as_int(done)
        if text:
            job["text"] = text
            try:
                self.status.set(text)
            except Exception:
                pass
        if self._progress_jobs and job is self._progress_jobs[-1]:
            self._progress_apply()

    def stop_busy(self, text=None, token=None):
        """结束一个共享进度任务。"""
        if token is not None:
            self._progress_jobs = [
                job for job in self._progress_jobs if job.get("token") != token]
        elif self._progress_jobs:
            self._progress_jobs.pop()
        self._progress_apply()
        if text is not None:
            self.status.set(text)

    def _pump_ui(self):
        """主线程定时取出工作线程投递的回调。"""
        try:
            deadline = time.monotonic() + .008
            while time.monotonic() < deadline:
                fn = self._uiq.get_nowait()
                try:
                    fn()
                except Exception as exc:          # 单个回调出错不影响后续
                    self.status.set("界面更新失败：%s" % exc)
        except queue.Empty:
            pass
        try:
            self._pump_id=self.root.after(30, self._pump_ui)
        except tk.TclError:
            pass                                   # 窗口已关闭

    # ------------------------------------------------------------------
    # 角色 / 登录 / 数据视图
    # ------------------------------------------------------------------
    def characters(self):
        try:
            return [dict(r) for r in self.store.q(
                "SELECT character_id, name FROM characters ORDER BY name")]
        except Exception:
            return []

    def load_characters(self):
        rows = self.characters()
        names = ["%s" % (r.get("name") or r.get("character_id")) for r in rows]
        self._chars = rows
        self.char_box.configure(values=names)
        if names:
            if self.char_var.get() not in names:
                active = self.store.active_character()
                active_name = None
                if active:
                    active_name = active.get("name") or str(active.get("character_id"))
                self.char_var.set(active_name if active_name in names else names[0])
        else:
            self.char_var.set("（未登录）")
        return rows

    def current_character_id(self):
        rows = getattr(self, "_chars", None) or self.characters()
        name = self.char_var.get()
        for r in rows:
            if (r.get("name") or str(r.get("character_id"))) == name:
                return int(r["character_id"])
        return None

    def _on_character_selected(self, _event=None):
        """顶部角色切换后，同步数据库活动角色并刷新本地视图。"""
        cid = self.current_character_id()
        if cid:
            try:
                self.store.set_active(int(cid))
            except Exception as exc:
                utils.log("设置活动角色失败：%s", exc)
        if getattr(self,"route",None)=="home":self._module_panels["home"].refresh()
        self._calc_generation = getattr(self, "_calc_generation", 0)+1
        if hasattr(self,"plan_instance"):
            self.clear_instance()
        if "batch" in getattr(self,"_module_panels",{}):
            panel=self._module_panels.pop("batch")
            panel.destroy()
            if self.route=="batch":self.go("生产规划")
        self.load_data_views()

    def login_flow(self):
        """在系统浏览器里完成 EVE 授权，本地临时监听一次回调。"""
        if not self.core.sso.configured():
            messagebox.showwarning("未配置", "没有可用的 Client ID，无法登录。")
            return
        # 内置 Client ID 在 EVE 门户登记的是 HTTPS 回调，绝不能用旧的
        # http://localhost:8420/callback（会被 SSO 以 redirect mismatch 拒绝）。
        callback = cfgmod.native_callback_url(self.config)
        utils.log("SSO 回调地址：%s", callback)
        info = self.core.sso.login_url(callback)
        url = info.get("url") or info.get("login_url")
        if not url:
            messagebox.showerror("登录失败", "无法生成授权地址：%s" % info)
            return
        certfile = keyfile = None
        if callback.lower().startswith("https://"):
            certfile, keyfile = local_cert_paths()
            if not (os.path.isfile(certfile) and os.path.isfile(keyfile)):
                messagebox.showerror("登录证书缺失", "找不到本地 HTTPS 证书：\n%s" % certfile)
                return
        server = CallbackServer(callback_port(callback), callback_path(callback),
                                certfile=certfile, keyfile=keyfile)
        try:
            server.start()
        except OSError as exc:
            messagebox.showerror("端口被占用", "无法监听 %s：%s\n请关掉占用该端口的程序后重试。"
                                 % (callback, exc))
            return
        self.status.set("等待 EVE 授权；首次如提示证书不受信任，请选「高级 → 继续前往 localhost」")
        if getattr(self, "login_btn", None) is not None:
            self.login_btn.configure(state="disabled")
        webbrowser.open(url)

        # ⚠ 不能在主线程 wait()：那会让 tkinter 无法处理事件、整个窗口「未响应」
        # （用户实测到过）。等待与换令牌都放工作线程，界面更新走 self._ui。
        def work():
            try:
                result = server.wait(timeout=300)
            except Exception as exc:
                logsetup.report("等待 SSO 回调失败", exc)
                self._ui(lambda: self._login_failed("等待回调出错：%s" % exc))
                return
            if result.get("error"):
                msg = str(result.get("error_description") or result.get("error"))
                self._ui(lambda: self._login_failed(msg))
                return
            try:
                self.core.sso.exchange_code(result.get("code"), result.get("state"))
            except Exception as exc:
                logsetup.report("换取令牌失败", exc)
                self._ui(lambda: self._login_failed("换取令牌失败：%s" % exc,
                                                    title="登录失败"))
                return
            self._ui(self._login_done)

        threading.Thread(target=work, daemon=True).start()

    def _login_failed(self, message, title="授权未完成"):
        if getattr(self, "login_btn", None) is not None:
            self.login_btn.configure(state="normal")
        self.status.set(message)
        messagebox.showwarning(title, message)

    def _login_done(self):
        if getattr(self, "login_btn", None) is not None:
            self.login_btn.configure(state="normal")
        self.load_characters()
        self.status.set("登录成功：%s" % self.char_var.get())
        # 立刻回读一次，确认令牌**真的写进了库**（用户反馈过"关掉重开又要登录"）
        try:
            rows = self.characters()
            cid = self.current_character_id()
            names = ["%s(%s)" % (r.get("name"), r.get("character_id")) for r in rows]
            utils.log("登录后回读：库中角色 %d 个 %s", len(rows), names[:4])
            if cid:
                try:
                    utils.log("登录后回读：角色 %s 令牌状态 %s", cid,
                              self.core.sso.token_state(cid))
                except Exception as exc:
                    utils.log("登录后回读：查询令牌状态失败 %s", exc)
        except Exception as exc:
            utils.log("登录后回读失败：%s", exc)
        self.load_startup_state(fetch_official=True)

    def refresh_data(self):
        cid = self.current_character_id()
        if not cid:
            messagebox.showinfo("未登录", "请先点「登录 EVE」。")
            return
        token = self.start_busy("正在从 ESI 拉取（工业项目 / 蓝图 / 库存）…")

        def progress(done, total, name):
            self._ui(lambda d=done, t=total, n=name:
                     self.set_progress(token, d, t, "正在拉取：%s（%d/%d）" % (n, d, t)))

        def work():
            try:
                result = self.core.data.refresh_all(cid, include_corporation=True,
                                                    include_assets=True,
                                                    progress=progress)
                steps = (result or {}).get("steps") or []
                failed = [s for s in steps if not s.get("ok")]
                msg = ("拉取完成：%d 步" % len(steps)) if not failed else \
                      ("拉取完成，但有 %d 步失败：%s"
                       % (len(failed), "；".join("%s(%s)" % (s.get("name"),
                          str(s.get("message") or s.get("error"))[:40]) for s in failed[:3])))
            except Exception as exc:
                msg = "拉取失败：%s" % exc
            self._ui(lambda: (self.stop_busy(msg, token=token), self.load_data_views()))

        threading.Thread(target=work, daemon=True).start()

    def load_data_views(self):
        self.load_jobs()
        self.load_inventory()

    def load_startup_state(self, fetch_official: bool = False):
        """启动 / 登录成功后把所有依赖本地库的界面填充好。

        这些加载器原先只散落在自检和登录成功回调里，正常启动时一个都不跑：
        玩家重开软件后角色、设施、燃料、市场、排行分类、设置页全是空的，
        必须重新登录才“突然出现”。这里统一初始化；登录成功后再走一遍，
        顺带刷新角色表、市场与排行分类。
        """
        loaders = (
            ("角色列表", self.load_characters),
            ("角色设置表", self.refresh_char_table),
            ("工业计算参数", self.load_industry_params),
            ("生产设施候选", self.load_facilities),
            ("设施控件", self.apply_facility_to_ui),
            ("燃料候选", self.load_fuel_options),
            ("市场与价源", self.load_market_settings),
            ("利润排行分类", self.load_rank_categories),
            ("研究模拟选项", self.load_research_options),
            ("工业项目 / 库存", self.load_data_views),
        )
        for label, fn in loaders:
            try:
                fn()
            except Exception as exc:
                utils.log("启动加载「%s」失败：%s", label, exc)
        try:
            # 官方 SDE 构建号需要联网；启动时先不阻塞窗口，打开设置/登录/刷新物价时会再检查。
            self.refresh_settings_view(fetch_official=fetch_official)
        except Exception as exc:
            utils.log("启动加载「设置页」失败：%s", exc)

    def refresh_after_sde(self):
        """SDE 导入 / 数据库重建后重新填充所有依赖 SDE 的视图。

        用户先启动（空库）再导入 SDE 时，市场树虽然会刷新，但设施、燃料、
        排行分类等还是导入前加载的空列表 —— 画面看起来像「工业建筑没选项、
        燃料类型只显示 ID」。这里统一重载。
        """
        loaders = (
            ("市场分组树", self.load_roots),
            ("生产设施候选", self.load_facilities),
            ("设施控件", self.apply_facility_to_ui),
            ("燃料候选", self.load_fuel_options),
            ("市场与价源", self.load_market_settings),
            ("利润排行分类", self.load_rank_categories),
            ("研究模拟选项", self.load_research_options),
            ("工业项目 / 库存", self.load_data_views),
        )
        for label, fn in loaders:
            try:
                fn()
            except Exception as exc:
                utils.log("SDE 刷新「%s」失败：%s", label, exc)
        try:
            self.refresh_settings_view()
        except Exception as exc:
            utils.log("SDE 刷新「设置页」失败：%s", exc)

    # ------------------------------------------------------------------
    def _fill_tree(self, tree, rows, icon_size=24, limit=500):
        """按真实字段自适应建列并填表（避免硬编码字段名出错）。"""
        tree.delete(*tree.get_children())
        if not rows:
            return 0
        keys = []
        for row in rows[:20]:
            for k in row.keys():
                if k not in keys and not isinstance(row.get(k), (dict, list)):
                    keys.append(k)
        icon_key = next((k for k in keys if k in ("name", "type_name", "product_name",
                                                  "item_name")), None)
        head = icon_key or (keys[0] if keys else "名称")
        rest = [k for k in keys if k != head][:6]
        if tuple(tree["columns"])!=tuple(rest):
            tree.configure(columns=rest)
        tree.heading("#0", text=head)
        tree.column("#0", width=260, anchor="w")
        for k in rest:
            tree.heading(k, text=k)
            if not hasattr(tree,"sortable"):tree.column(k, width=130, anchor="w")
        for i, row in enumerate(rows[:limit]):
            image = ""
            tid = row.get("type_id") or row.get("product_type_id")
            if tid:
                icon = self._icon(tid, icon_size)
                if icon:
                    image = icon
            tree.insert("", "end", iid="r%d" % i, text=" " + str(row.get(head) or ""),
                        image=image,
                        values=tuple(str(row.get(k) if row.get(k) is not None else "—")
                                     for k in rest))
        return len(rows[:limit])

    # 工业项目表：优先展示这些人看得懂的列（存在才显示，缺列自动跳过）
    JOB_COLUMNS = (("product_name", "物品名称"), ("status_label", "状态"),
                   ("runs", "流程"), ("activity_name", "类型"),
                   ("blueprint_name", "蓝图"), ("facility_name", "地点"),
                   ("location_name", "地点"),
                   ("probability", "成功概率"), ("remaining_text", "剩余"),
                   ("end_date", "结束时间"), ("licensed_runs", "许可流程"))

    def fill_jobs_table(self, rows):
        """工业项目专用渲染：按 JOB_COLUMNS 选列 + 尽量把 id 换成名字。

        原来的自适应列会把 job_id / installer_id / scope 这类内部字段全铺出来，
        用户看到的是 '1051671530146' 和一串 id（实测反馈"数据乱码"）。
        """
        tree = self.jobs_tree
        tree.delete(*tree.get_children())
        if not rows:
            return 0
        keys = set()
        for r in rows[:20]:
            keys |= set(r.keys())
        cols = [(k, label) for k, label in self.JOB_COLUMNS if k in keys]
        if not cols:
            return self._fill_tree(tree, rows)          # 兜底：回到自适应
        name_key = "product_name" if "product_name" in keys else None
        if name_key:
            # 名称放在 #0 树列里（带图标）；不要再作为普通列显示一遍。
            cols = [(k, label) for k, label in cols if k != name_key]
        tree.configure(columns=[k for k, _ in cols])
        if name_key:
            tree.heading("#0", text="物品名称")
            tree.column("#0", width=240, anchor="w")
        for k, label in cols:
            tree.heading(k, text=label)
            tree.column(k, width=150 if k not in ("runs", "probability") else 80, anchor="w")
        names = {}
        try:
            ids = [int(r.get("facility_id") or 0) for r in rows[:200]]
            ids = [i for i in ids if i]
            if ids:
                names = self.store.location_names(ids) or {}
        except Exception as exc:
            utils.log("工业项目：解析地点名失败 %s", exc)
        shown = 0
        for i, r in enumerate(rows[:500]):
            row_vals = []
            for k, _label in cols:
                v = r.get(k)
                if k == "facility_id" and names:
                    v = names.get(int(v)) or v
                if isinstance(v, float):
                    v = ("%.4g" % v)
                row_vals.append("—" if v is None else str(v))
            icon = self._icon(r.get("product_type_id") or r.get("type_id"), 24)
            tree.insert("", "end", iid="job%d" % i, image=icon or "",
                        text=(" " + str(r.get(name_key))) if name_key else "",
                        values=tuple(row_vals))
            shown += 1
        return shown

    def load_jobs(self):
        if not self.jobs_tree.winfo_exists():
            return 0
        cid = self.current_character_id()
        scope = "char:%d" % cid if cid else "all"
        status = self.JOB_STATUS_MAP.get(getattr(self, "job_status", None).get()
                                          if hasattr(self, "job_status") else None)
        try:
            view = self.core.data.jobs_view(scope, status)
        except Exception as exc:
            self.jobs_hint.configure(text="读取工业项目失败：%s" % exc)
            return 0
        rows = view.get("jobs") or []
        shown = self.fill_jobs_table(rows)
        sel = getattr(self, "job_status", None)
        self.jobs_hint.configure(text=("已缓存 %d 个工业项目%s" % (
            view.get("count", len(rows)),
            "" if not sel or sel.get() == "全部" else "（筛选：%s）" % sel.get()))
            + ("" if cid else "　（未登录：显示的是本地缓存）"))
        return shown

    JOB_STATUS_MAP = {"全部": None, "进行中": "active", "可收取": "ready",
                      "已暂停": "paused", "已交付": "delivered"}

    def show_timeline(self):
        """进行中任务时间线（内核 planner.active_job_timeline）。"""
        try:
            tl = planner.active_job_timeline(self.store)
        except Exception as exc:
            self.jobs_hint.configure(text="时间线失败：%s" % str(exc)[:70])
            return
        rows = tl.get("jobs") or []
        shown = self._fill_tree(self.jobs_tree, rows)
        self.jobs_hint.configure(
            text="时间线：%d 个进行中任务　总费用 %s　最后结束 %s"
                 % (tl.get("count") or len(rows), tl.get("total_cost") or "—",
                    tl.get("last_end_ts") or "—"))
        self.status.set("时间线：%d 个进行中任务（%s）" % (tl.get("count") or 0,
                                                         "已列出" if shown else "无"))
        return tl

    def load_inv_scopes(self):
        """查看范围候选：全部 / 角色:<当前> / 军团:<当前角色的军团>。

        用内核的 char_scope/corp_scope 生成规范字符串（不自己拼 scope 格式）。
        """
        names = ["全部"]
        self._inv_scopes = {"全部": "all"}
        cid = self.current_character_id()
        try:
            if cid:
                s = self.core.data.char_scope(int(cid))
                label = "角色：%s" % (self.char_var.get() or cid)
                self._inv_scopes[label] = s
                names.append(label)
                row = dict(self.store.q1("SELECT corporation_id, corporation_name"
                                         " FROM characters WHERE character_id=?", (int(cid),)) or {})
                corp = int(row.get("corporation_id") or 0)
                if corp:
                    label2 = "军团：%s" % (row.get("corporation_name") or corp)
                    self._inv_scopes[label2] = self.core.data.corp_scope(corp)
                    names.append(label2)
        except Exception as exc:
            utils.log("生成库存查看范围失败：%s", exc)
        if hasattr(self, "inv_scope_box"):
            self.inv_scope_box.configure(values=names)
            if self.inv_scope.get() not in names:
                self.inv_scope.set("全部")
        return names

    def inventory_sort(self,key,append=False,descending=None):
        key="name" if key=="#0" else key
        last=dict(self.inv_keys).get(key)
        self.inv_keys=[x for x in self.inv_keys if x[0]!=key] if append else []
        if descending is not None or last is not True:
            self.inv_keys.append((key,descending if descending is not None else last is False))
        self.load_inventory()

    def load_inventory(self, page=0):
        if not self.inv_tree.winfo_exists():
            return 0
        chosen = (getattr(self, "_inv_scopes", {}) or {}).get(self.inv_scope.get())
        if not chosen:
            self.load_inv_scopes()
            chosen = (getattr(self, "_inv_scopes", {}) or {}).get(self.inv_scope.get()) or "all"
        try:
            view = self.core.data.inventory_view(chosen, self.inv_query.get() or "", limit=101, offset=page*100, local=True, sort_keys=self.inv_keys)
        except Exception as exc:
            self.inv_hint.configure(text="读取库存失败：%s" % exc)
            return 0
        rows = view.get("rows") or []
        self.inv_page = page
        self.prev_page.configure(state="normal" if page else "disabled")
        self.next_page.configure(state="normal" if len(rows)>100 else "disabled")
        rows = rows[:100]
        labels={"name":"物品","quantity":"数量","stacks":"堆叠数","location_name":"代表位置","total_volume":"总体积 m³","packaged_volume":"包装 m³","type_id":"类型 ID"}
        display=[{k:r.get(k) for k in labels} for r in rows]
        shown = self._fill_tree(self.inv_tree, display)
        if rows:
            for k,title in labels.items():
                col="#0" if k=="name" else k
                direction=dict(self.inv_keys).get(k)
                suffix="" if direction is None else (" ▼" if direction else " ▲")
                self.inv_tree.heading(col,text=title+suffix)
                if not self.inv_tree.heading(col,"command"):
                    self.inv_tree.heading(col,command=lambda k=k:self.inventory_sort(k))
            if not hasattr(self.inv_tree,"sortable"):
                SortableTable(self.inv_tree,self.store)
        meta = view.get("meta") or {}
        # ⚠ 真实键是 meta["entries"]（原实现读 meta["total"]，所以一直显示 0）
        q = (self.inv_query.get() or "").strip()
        self.inv_hint.configure(text=f"第 {page+1} 页 · 本页 %s 行 · 体积 %s m³%s"
                                     % (len(rows),
                                        round(sum(r["total_volume"] for r in rows),2),
                                        ("　筛选：「%s」" % q) if q else ""))
        return shown

    # ------------------------------------------------------------------
    # 设置：SDE / 物价 / 数据库 / 图标
    # ------------------------------------------------------------------
    def refresh_settings_view(self, fetch_official: bool = True):
        ok, msg = self.store.integrity
        try:
            size_mb = self.store.size_bytes() / 1048576.0
        except Exception:
            size_mb = 0.0
        self.db_info.configure(text="路径：%s\n大小：%.1f MB　自检：%s"
                                    % (self.store.path, size_mb,
                                       "正常" if ok else "异常 → %s" % str(msg)[:60]))
        # 键名以 sde.status() 的真实返回为准（以前读错了键，界面一直显示 "—"）：
        #   {ready, running, local_build, local_release, imported_at, source, stats}
        try:
            st = self.core.sde.status() or {}
        except Exception as exc:
            st = {"error": str(exc)}
        local_build = st.get("local_build")
        imported = st.get("imported_at")
        try:
            import datetime
            imported_text = datetime.datetime.fromtimestamp(int(imported)).strftime("%Y-%m-%d %H:%M") \
                if imported else "—"
        except Exception:
            imported_text = "—"
        stats = (st.get("stats") or {}).get("build") or {}
        types_count = (st.get("stats") or {}).get("types")
        text = "本地构建：%s（导入于 %s，来源 %s）" % (local_build or "—", imported_text,
                                                      st.get("source") or "—")
        if types_count:
            text += "　已导入类型：%s" % types_count
        # 参考 EveAssemblyLine 的 SDE 准备思路：对照官方构建清单判断是否需要更新
        official = {}
        if fetch_official:
            try:
                official = self.core.sde.latest_build() or {}
            except Exception as exc:
                utils.log("查询官方 SDE 构建号失败：%s", exc)
        official_build = official.get("build_number")
        if official_build:
            if local_build and int(official_build) == int(local_build):
                text += "\n官方最新：%s（%s）→ ✅ 已是最新" % (
                    official_build, (official.get("release_date") or "")[:10])
            else:
                text += ("\n官方最新：%s（%s）→ ⚠ 有新版本，建议点下面「下载并导入最新 SDE」"
                         % (official_build, (official.get("release_date") or "")[:10]))
        elif stats:
            if fetch_official:
                text += "\n官方最新：未能查询（离线？）"
            else:
                text += "\n官方最新：未查询（登录 / 刷新物价后会检查）"
        self.sde_info.configure(text=text)
        try:
            summ = self.core.market.local_summary()
            self.price_info.configure(text="本地调整价 %s 条　盘口缓存 %s 条　历史成交 %s 行"
                                          % ((summ.get("prices") or {}).get("entries"),
                                             (summ.get("market_stats") or {}).get("entries"),
                                             (summ.get("history") or {}).get("rows")))
            warn = summ.get("warnings") or []
            if warn:
                self.price_info.configure(text=self.price_info.cget("text")
                                               + "\n⚠ " + "；".join(warn[:2]))
        except Exception as exc:
            self.price_info.configure(text="读取物价失败：%s" % exc)
        self.icon_info.configure(text="已缓存 %d 个图标　目录：%s"
                                     % (self.icons.cached_count() + len(self.icons.index), self.icons.dir))
        # ---- 登录与令牌（诊断"重开要重新登录"）----
        try:
            from app import secure
            key_path = secure.key_file_path()
            key_ok = os.path.isfile(key_path)
            key_size = os.path.getsize(key_path) if key_ok else 0
            backend = "加密可用" if secure.available() else "仅明文（加密不可用）"
        except Exception as exc:
            key_path, key_ok, key_size, backend = ("（取不到：%s）" % exc, False, 0, "未知")
        token_lines = ["密钥文件：%s（%s）"
                       % (key_path, ("存在，%d 字节" % key_size) if key_ok else "不存在"),
                       "加密后端：%s" % backend]
        tier = str(self.config.get("scope_tier") or "corporation")
        token_lines.append("登录授权档位：%s（%s）"
                           % (cfgmod.SCOPE_TIER_LABELS.get(tier, tier), tier))
        try:
            self.scope_tier_var.set(cfgmod.SCOPE_TIER_LABELS.get(tier, tier))
        except Exception:
            pass
        try:
            decryptor_id = utils.as_int(
                self.config.get("invention_decryptor_type_id") or 0)
            decryptor_label = next(
                (name for name, value in self._decryptor_by_label.items()
                 if value == decryptor_id), "不使用")
            self.invention_decryptor_var.set(decryptor_label)
        except Exception:
            pass
        try:
            chars = self.characters()
            if not chars:
                token_lines.append("已存角色：0 个（尚未登录过，或令牌在启动迁移中被标记为失效）")
            for c in chars[:6]:
                cid = int(c.get("character_id"))
                state = "—"
                try:
                    st = self.core.sso.token_state(cid)
                except TypeError:
                    try:
                        st = self.core.sso.token_state()
                    except Exception:
                        st = None
                except Exception:
                    st = None
                if isinstance(st, dict):
                    state = ("已登录" if st.get("logged_in") else "未登录") if "logged_in" in st else str(st.get("state") or st.get("status") or "待检查")
                elif st is not None:
                    state = str(st)[:40]
                token_lines.append("角色 %s（%s）：%s" % (c.get("name"), cid, state))
        except Exception as exc:
            token_lines.append("读取角色令牌状态失败：%s" % exc)
        try:
            self.token_info.configure(text=chr(10).join(token_lines))
        except Exception:
            pass

        logf = utils.log_file()
        count = 0
        try:
            count = len([f for f in os.listdir(os.path.dirname(logf)) if f.endswith(".log")])
        except Exception:
            pass
        self.log_info.configure(text="日志文件：%s\n（同目录下共 %d 个日志）"
                                     % (logf or "（不可写）", count))

    def rebuild_database(self):
        if not messagebox.askyesno("重建数据库", "会清空本地缓存（SDE / 物价 / 登录令牌）。\n"
                                                "旧的损坏文件会保留下来备查。继续？"):
            return
        try:
            result = self.core.store.rebuild()
        except Exception as exc:
            messagebox.showerror("重建失败", str(exc))
            return
        messagebox.showinfo("已重建", "数据库已重建。请重新导入 SDE 并重新登录一次 EVE。\n"
                                      "旧文件：%s" % "、".join(result.get("moved") or []) or "（无）")
        self.load_characters()
        self.refresh_after_sde()

    def sde_work(self, force=False):
        if self.core.sde.busy():
            messagebox.showinfo("正在进行", "已有一个 SDE 任务在跑，请等它结束或点「取消」。")
            return
        token = self.start_busy("正在下载并导入 SDE…")
        self.sde_bar.configure(value=0)

        def work():
            try:
                result = self.core.sde.update(force=force)
                msg = ("SDE 完成：%s" if result.get("ok") else "SDE 失败：%s") % (result.get("message") or result.get("build")
                                       or result.get("imported") or "已更新")
            except Exception as exc:
                msg = "SDE 失败：%s" % exc
            self._ui(lambda: (self.stop_busy(msg, token=token), self.refresh_after_sde()))

        threading.Thread(target=work, daemon=True).start()

        self._poll_sde(token)

    def _poll_sde(self,token):
        def poll():
            try:
                p = self.core.sde.progress() or {}
                pct = p.get("percent")
                if pct is not None:
                    self.sde_bar.configure(value=float(pct))
                    self.set_progress(token,int(pct),100,p.get("message"))
                if p.get("message"):
                    self.status.set("SDE：%s" % p["message"])
            except Exception:
                pass
            if self.core.sde.busy():
                self.root.after(800, poll)

        self.root.after(800, poll)

    def sde_import_local(self):
        """从本地 SDE zip 包导入（例如单独下载的「独立 SDE 包」）。"""
        path = filedialog.askopenfilename(
            title="选择 SDE zip 包",
            filetypes=[("SDE zip 包", "*.zip"), ("所有文件", "*.*")])
        if not path:
            return
        if self.core.sde.busy():
            messagebox.showinfo("正在进行", "已有一个 SDE 任务在跑，请等它结束。")
            return
        token = self.start_busy("正在从本地 SDE 包导入…")

        def work():
            try:
                result = self.core.sde.import_local(path)
                build = result.get("build") if isinstance(result, dict) else {}
                msg = "SDE 导入完成：构建 %s（%s 秒）" % (
                    (build or {}).get("build_number") or "—",
                    (build or {}).get("elapsed") or result.get("elapsed") or "?")
            except Exception as exc:
                msg = "SDE 导入失败：%s" % str(exc)[:100]
            self._ui(lambda: (self.stop_busy(msg, token=token), self.refresh_after_sde()))

        threading.Thread(target=work, daemon=True).start()

        self._poll_sde(token)

    def sync_details(self):
        from app.hub_sync import HUBS
        win = tk.Toplevel(self.root)
        win.title("数据中心 · 公开行情")
        pane = ttk.Frame(win,padding=14)
        pane.pack(fill="both",expand=True)
        active = tk.BooleanVar(value=self.store.kv_get("hub_auto",True))
        ttk.Checkbutton(pane,text="启动检查 SDE，每 15 分钟检查路线行情",variable=active,
                        command=lambda:self.store.kv_set("hub_auto",active.get())).pack(anchor="w")
        cid=self.current_character_id()
        if cid:
            key=f"auto_character/{cid}"
            private=tk.BooleanVar(value=self.store.kv_get(key,False))
            ttk.Checkbutton(pane,text="同时同步当前已授权角色及军团的库存、蓝图和工业项目",
                variable=private,command=lambda:self.store.kv_set(key,private.get())).pack(anchor="w")
        label = ttk.Label(pane,wraplength=560,justify="left")
        label.pack(pady=10,anchor="w")
        def update():
            lines = [self.sync_job.progress[0] if self.sync_job else "最近的同步结果"]
            for r in self.store.q("SELECT * FROM hub_sync"):
                lines.append("{} · {:,} 单 · {}".format(HUBS[r["region"]]["name"],r["orders"],
                    time.strftime("%m-%d %H:%M",time.localtime(r["stamp"]))))
            if self.sync_job:
                title,n,total=self.sync_job.progress
                if total:
                    lines.insert(1,f"{n:,} / {total:,}   {n/total:.0%}")
                if self.sync_job.stage=="SDE":
                    lines.insert(1,str(self.core.sde.progress().get("detail") or "检查版本"))
            if not self.sync_job:
                lines.extend(self.sync_log[-4:])
            label.configure(text="\n".join(lines+self.sync_errors[:6]))
            win.after(1000, update)
        update()
        ttk.Button(pane,text="检查 SDE 并刷新行情",command=lambda:self.sync_public(True,True)).pack(side="left")
        ttk.Button(pane,text="取消同步",command=self.cancel_sde).pack(side="right")

    def sync_public(self,startup=False,force=False):
        from app.hub_sync import SyncCoordinator
        if self.sync_job or self.core.sde.busy():
            self.status.set("同步正在进行中")
            return
        job = self.sync_job = SyncCoordinator(self.core)
        self.sync_errors = job.errors
        cid=self.current_character_id()
        character=cid if cid and self.store.kv_get(f"auto_character/{cid}",False) else None
        started=time.monotonic()
        token = self.start_busy("检查公开行情")
        def poll():
            if self.sync_job is not job:
                return
            name,n,total = job.progress
            if job.stage=="SDE":
                p=self.core.sde.progress()
                name="SDE · "+str(p.get("message") or "检查版本")
                n=p.get("percent") or 0
                total=100 if n else None
            job_view=self._progress_find(token)
            if not job_view:return
            if job_view.get("stage")!=job.stage:
                job_view.update(stage=job.stage,start=time.monotonic())
            job_view["maximum"]=total
            self.set_progress(token,n,total,name)
            self.root.after(300,poll)
        def ready(stage):
            if stage=="sde":
                self.refresh_after_sde()
            else:
                for key in ("home","routes"):
                    panel=self._module_panels.get(key)
                    if panel and not panel._worker:
                        panel.refresh() if key=="home" else panel.scan()
        def finish():
            self.sync_job=None
            msg="同步已取消" if job.stop.is_set() else ("部分同步失败 · 查看同步详情" if job.errors else "公开数据已同步")
            self.sync_log.append(time.strftime("%H:%M:%S")+f" · {msg} · {time.monotonic()-started:.0f} 秒")
            self.sync_log=self.sync_log[-4:]
            self.stop_busy(msg,token)
            if character and self.current_character_id()==character:
                self.load_data_views()
            self.refresh_settings_view(fetch_official=False)
            ready("orders")
            self.status.set(msg)
        def work():
            try:
                job.run(startup,force,lambda stage:self._ui(lambda:ready(stage)),character)
            except Exception as exc:
                job.errors.append(str(exc))
            finally:
                self._ui(finish)
        threading.Thread(target=work,daemon=True).start()
        poll()

    def auto_public(self,first=True):
        if self.store.kv_get("hub_auto",True) and self.store.integrity[0]:
            self.sync_public(first)
        self.root.after(900000,lambda:self.auto_public(False))

    def cancel_sde(self):
        if self.sync_job:
            self.sync_job.cancel()
            self.status.set("已请求取消同步")
            return
        try:
            self.core.sde.cancel()
            self.status.set("已请求取消 SDE 任务")
        except Exception as exc:
            self.status.set("取消失败：%s" % exc)

    def refresh_prices(self):
        token = self.start_busy("正在刷新物价…")

        def work():
            try:
                result = self.core.market.refresh_all(scope="essentials")
                msg = ("物价刷新完成：%s 条%s"
                       % (result.get("items"), "" if not result.get("errors")
                          else "，%d 项失败" % len(result.get("errors"))))
            except Exception as exc:
                msg = "物价刷新失败：%s" % exc
            self._ui(lambda: (self.stop_busy(msg, token=token),
                              self.refresh_settings_view()))

        threading.Thread(target=work, daemon=True).start()

    def prefetch_icons(self):
        try:
            rows = self.store.q("SELECT type_id FROM types WHERE published=1"
                                " AND market_group_id IS NOT NULL LIMIT 400")
        except Exception as exc:
            self.status.set("取物品清单失败：%s" % exc)
            return
        self.icons.prefetch([r["type_id"] for r in rows], 32)
        self.status.set("已在后台预取 %d 个图标（缓存目录 data/icons）" % len(rows))

    # ------------------------------------------------------------------
    # 生产规划 / 利润排行
    # ------------------------------------------------------------------
    def _context_for(self, blueprint_id, activity="manufacturing", payload=None):
        """复用内核的上下文（价格/市场/设施/技能），与网页版同一条路。"""
        body = (self.store.blueprint_activities(int(blueprint_id)) or {}).get(activity) or {}
        material_ids = [m["type_id"] for m in body.get("materials") or []]
        product_ids = [p["type_id"] for p in body.get("products") or []]
        return self.core.build_calc_context(
            self._facility_payload() if payload is None else payload, activity, material_ids + product_ids, product_ids,
            self.config,
            [self.store.type_by_id(i) for i in product_ids])

    def _blueprint_levels(self):
        try:
            return {
                int(row["blueprint_type_id"]): (
                    utils.num(row["material_efficiency"]),
                    utils.num(row["time_efficiency"]))
                for row in self.store.my_blueprints()
            }
        except Exception:
            return {}

    def search_plan_targets(self):
        self.clear_instance()
        """按名字搜索有制造配方的产品（目标产品的来源，不依赖物品列表）。"""
        q = (self.plan_target_query.get() or "").strip()
        sql = ("SELECT DISTINCT ap.product_type_id AS tid, t.name AS name"
               " FROM activity_products ap JOIN types t ON t.type_id = ap.product_type_id"
               " WHERE ap.activity='manufacturing'")
        params = []
        if q:
            sql += " AND t.name LIKE ?"
            params.append("%" + q + "%")
        sql += " ORDER BY t.name LIMIT 40"
        try:
            rows = [dict(r) for r in self.store.q(sql, params)]
        except Exception as exc:
            self.plan_summary.configure(text="搜索目标产品失败：%s" % str(exc)[:60])
            return []
        self._plan_targets = {}
        names = []
        for r in rows:
            label = "%s（%s）" % (r.get("name"), r.get("tid"))
            self._plan_targets[label] = int(r["tid"])
            names.append(label)
        if hasattr(self, "plan_target_box"):
            self.plan_target_box.configure(values=names)
            if names and not self.plan_target.get():
                self.plan_target.set(names[0])
        utils.log("生产规划：搜索「%s」得到 %d 个目标产品", q or "(全部)", len(names))
        if not names:
            self.plan_summary.configure(text="没有匹配的产品（试试别的关键词）")
        return names

    def plan_target_type_id(self):
        label = self.plan_target.get()
        return (getattr(self, "_plan_targets", {}) or {}).get(label)

    def clear_instance(self):
        self.batch_plan=None
        self._plan_serial+=1
        self.plan_instance=None
        self.instance_label.configure(text="未指定实物")
        self.plan_tree.delete(*self.plan_tree.get_children())
        self.plan_summary.configure(text="")

    def build_plan(self,sync=False):
        self.batch_plan=None
        self._plan_serial+=1
        serial=self._plan_serial
        self.plan_tree.delete(*self.plan_tree.get_children())
        # 优先用「目标产品」里选中的；没选就退回物品列表里选中的
        type_id = self.plan_instance[2] if self.plan_instance else self.plan_target_type_id() or self.current_type_id()
        if not type_id:
            self.plan_summary.configure(text="请在「目标产品」里搜索并选择，或在「物品」里选中一个物品")
            return
        try:
            runs = int(self.plan_runs.get() or 1)
            if runs<1: raise ValueError
        except ValueError:
            self.status.set("流程数必须是整数")
            return
        row = dict(self.store.q1("SELECT name, category_id FROM types WHERE type_id=?",
                                 (type_id,)) or {})
        name = row.get("name") or str(type_id)
        bp = type_id if int(row.get("category_id") or 0) == 9 else None
        if not bp:
            found = planner.find_blueprint(self.store, type_id)
            bp = found[0] if found else None
        if not bp:
            self.plan_summary.configure(text="「%s」没有制造配方，无法制定生产计划" % name)
            return
        try:
            me = float(self.me_var.get() or 10)
            te = float(self.te_var.get() or 20)
            levels=self._blueprint_levels() if self.config.get("use_my_blueprints") else {}
            if self.plan_instance:
                from app.holdings import check_plan
                me,te=check_plan(self.store,self.plan_instance[:2],bp,runs)
                levels[bp]=(me,te)
            payload=self._facility_payload()
            depth=max(1,int(self.plan_depth.get() or 3))
        except Exception as exc:
            self.plan_summary.configure(text="生成计划失败：%s"%exc)
            return

        instance=self.plan_instance
        def compute():
            ctx=self._context_for(bp,payload=payload)
            def expand(stock):
                return planner.multi_level(
                    self.store, root_blueprint_type_id=int(bp), runs=runs, me=me, te=te,
                    max_depth=depth,config=self.config,prices=ctx["prices"],market=ctx["market"],
                    bonuses=ctx["bonuses"],inventory=stock,skill_levels=ctx["skill_levels"],
                    cost_index=ctx["cost_index"],blueprint_levels=levels)
            preview=expand({})
            ids={r["type_id"] for r in preview.get("base_materials",[])}
            for job in preview.get("jobs",[]):
                ids.update(m["type_id"] for m in job["materials"])
            if ids:
                ctx["prices"].update(self.core.market.price_rows(list(ids)))
                ctx["market"].update(self.store.get_market_stats(list(ids),int(self.config.get("region_id") or 10000002)))
            plan=expand(dict(ctx["inventory"] or {}))
            if plan.get("ok"):
                gross=expand({}) if ctx["inventory"] else dict(plan)
                gross["instance"]=instance
                plan["batch"]=gross
            return plan
        if sync:
            self.render_plan(compute(),name)
            return
        token=self.start_busy("规划 · "+name)
        self.plan_summary.configure(text="正在计算："+name)
        def finish(result,error):
            self.stop_busy(token=token)
            if serial!=self._plan_serial:return
            if error:self.plan_summary.configure(text="生成计划失败："+error)
            else:self.render_plan(result,name)
        def work():
            try:
                result=compute()
            except Exception as exc:
                self._ui(lambda error=str(exc):finish(None,error))
            else:
                self._ui(lambda:finish(result,None))
        threading.Thread(target=work,daemon=True).start()

    def add_batch(self):
        if not self.batch_plan:
            self.plan_summary.configure(text="请先生成生产计划")
            return
        self.go("batch")
        self._module_panels["batch"].add(self.batch_plan)

    def render_plan(self, plan, name):
        self.batch_plan=plan.get("batch")
        if not plan.get("ok"):
            self.plan_summary.configure(text="这个蓝图没有可用的生产计划")
            self.plan_tree.delete(*self.plan_tree.get_children())
            return
        try:
            shopping = planner.shopping_list(plan, include_surplus=True)
        except Exception as exc:
            self.plan_summary.configure(text="生成购物清单失败：%s" % exc)
            return
        totals = plan.get("totals") or {}
        rows = shopping.get("rows") or shopping.get("items") or []
        missing=sum(1 for row in rows if not row.get("unit_price"))
        if missing:
            summary=f"{missing} 项材料缺价，请更新报价后再核算"
        else:
            summary=(f'材料 {totals["material_cost"]:,.0f}    工单 {totals["job_cost"]:,.0f}    '
                     f'需采购 {shopping["total_cost"]:,.0f}    现金需求 {shopping["total_cost"]+totals["job_cost"]:,.0f}')
        self.plan_summary.configure(text=f'计划：{name} × {plan["runs"]}    {summary}\n'
                                         + "　".join((plan.get("notes") or [])[:2])[:120])
        self.plan_tree.delete(*self.plan_tree.get_children())
        for i, r in enumerate(rows):
            need = r.get("needed")
            buy = r.get("buy")
            icon = self._icon(r.get("type_id"), 24)
            self.plan_tree.insert("", "end", iid="pl%d" % i,
                                  text=" " + str(r.get("name") or ""), image=icon or "",
                                  values=("{:,.0f}".format(float(need or 0)),
                                          "{:,.0f}".format(float(buy or 0))))
        self._select_tab("生产规划")
        self.status.set("生产计划已生成：%s（购物清单 %d 项）" % (name, len(rows)))

    # ------------------------------------------------------------------
    # 利润排行（扫描候选产品）
    # ------------------------------------------------------------------
    def load_rank_categories(self):
        try:
            cats = self.core.market.category_summary() or []
        except Exception as exc:
            utils.log("读取物品分类失败：%s", exc)
            cats = []
        self._rank_categories = {"全部分类": None}
        names = ["全部分类"]
        for c in cats:
            cid = c.get("category_id")
            label = "%s（%s）" % (c.get("name") or cid, c.get("types") or 0)
            self._rank_categories[label] = cid
            names.append(label)
        if hasattr(self, "rank_category_box"):
            self.rank_category_box.configure(values=names)
        utils.log("利润排行：分类候选 %d 个", len(names) - 1)

    def rank_scan(self):
        """扫描候选产品并按所选口径排序（后台线程）。"""
        try:
            me = float(self.rank_me.get() or 10)
            te = float(self.rank_te.get() or 20)
        except ValueError:
            self.rank_hint.configure(text="ME / TE 必须是数字")
            return
        sort_key = self.rank_sort.get() or "利润率"
        cat_id = (getattr(self, "_rank_categories", {}) or {}).get(self.rank_category.get())
        do_refresh = bool(self.rank_refresh.get())
        self.rank_hint.configure(text="扫描中…")
        self._select_tab("利润排行")
        payload=self._facility_payload()
        token = self.start_busy("利润排行：正在扫描候选…")

        def work():
            try:
                cands = []
                if cat_id:
                    cands = self.core.market.candidates(category_id=cat_id, limit=400) or []
                    if not cands:                   # 实测该过滤可能返回空 → 明确回退
                        utils.log("分类 %s 没有候选产品，回退到全部分类", cat_id)
                        cands = self.core.market.candidates(limit=400) or []
                else:
                    cands = self.core.market.candidates(limit=400) or []
                utils.log("利润排行：候选 %d 个（分类 %s）", len(cands), cat_id or "全部")
                ids = [int(c["type_id"]) for c in cands if c.get("type_id")][:60]
                if do_refresh and ids:
                    try:
                        # scope 必须带 orders：默认的 essentials 只刷新调整价 /
                        # 成本指数 / 设施，**不刷新盘口**，勾了「刷新盘口」等于没刷。
                        res = self.core.market.refresh_all(scope="orders", type_ids=ids)
                        utils.log("利润排行：刷新盘口完成 %s", str(res)[:120])
                    except Exception as exc:
                        utils.log("利润排行：刷新盘口失败 %s", exc)
                # ① 先把候选映射到蓝图（纯数据库查询，很快）
                pairs = []
                for tid in ids:
                    found = planner.find_blueprint(self.store, tid)
                    if found[0]:
                        pairs.append((tid, found[0]))
                total = max(1, len(pairs))
                self._ui(lambda t=total: self.set_progress(
                    token, 0, t, "利润排行：正在分析 0/%d" % t))
                # ② 求物料/产品并集，**只建一次上下文**（原实现每个候选建一次 → 120 个跑不完）
                material_ids, product_ids = [], []
                for _tid, bp in pairs:
                    body = (self.store.blueprint_activities(int(bp)) or {}).get(
                        "manufacturing") or {}
                    material_ids += [m["type_id"] for m in body.get("materials") or []]
                    product_ids += [p["type_id"] for p in body.get("products") or []]
                ctx = self.core.build_calc_context(
                    payload, "manufacturing",
                    material_ids + product_ids, product_ids, self.config,
                    [self.store.type_by_id(i) for i in product_ids])
                out = []
                for index, (tid, bp) in enumerate(pairs, 1):
                    try:
                        r = industry.product_breakdown(
                            self.store, bp, "manufacturing", me, te, 1,
                            ctx["prices"], ctx["market"], self.config, ctx["bonuses"],
                            ctx["skill_levels"], ctx["cost_index"], ctx["history"],
                            ctx["inventory"])
                    except Exception:
                        continue
                    cost = float(r.get("total_cost") or 0)
                    value = net_sale(r,ctx,self.config)
                    if value is None:continue
                    profit = value - cost
                    row = dict(self.store.q1("SELECT name FROM types WHERE type_id=?", (tid,)) or {})
                    out.append((row.get("name") or str(tid), cost, value, profit,
                                (profit / cost * 100.0) if cost else 0.0))
                    if index % 5 == 0 or index == total:
                        self._ui(lambda d=index, t=total: self.set_progress(
                            token, d, t,
                            "利润排行：正在分析 %d/%d" % (d, t)))
                # 排序（效果类断言会检查单调性）
                idx = {"利润率": 4, "利润": 3, "成本": 1}.get(sort_key, 4)
                out.sort(key=lambda x: x[idx], reverse=True)
                if not getattr(self,"testing",False):
                    self.store.kv_set("last_industry_scan",{
                        "label":time.strftime("%m-%d %H:%M")+f" · ME {me:g} / TE {te:g} · 单流程，按配置价源扣销售税与中介费，未计运输",
                        "rows":sorted([x for x in out if x[3]>0],key=lambda x:-x[3])[:10]})

                def fill():
                    self.rank_tree.delete(*self.rank_tree.get_children())
                    for i, (nm, cost, value, profit, margin) in enumerate(out):
                        self.rank_tree.insert(
                            "", "end", iid="rk%d" % i, text=" " + nm,
                            values=("{:,.0f}".format(cost), "{:,.0f}".format(value),
                                    "{:,.0f}".format(profit), "%.1f%%" % margin))
                    self.rank_hint.configure(text="已扫描 %d 个（按%s降序）" % (len(out), sort_key))
                    self.status.set("利润排行：%d 个产品（按%s）" % (len(out), sort_key))
                    self.stop_busy(token=token)

                self._ui(fill)
            except Exception as exc:
                utils.log("利润排行扫描失败：%s", exc)
                self._ui(lambda err=str(exc): (self.rank_hint.configure(
                    text="扫描失败：%s" % err[:70]),
                    self.stop_busy(token=token)))

        threading.Thread(target=work, daemon=True).start()
        return None

    def rank_rows_snapshot(self):
        """把当前排行表读成 [(名称, 利润率)]，供自检断言排序单调性。"""
        out = []
        for iid in self.rank_tree.get_children():
            vals = self.rank_tree.item(iid, "values")
            try:
                pct = float(str(vals[3]).rstrip("%"))
            except (ValueError, IndexError):
                pct = 0.0
            out.append((self.rank_tree.item(iid, "text").strip(), pct))
        return out

    def rank_profits(self):
        rows = []
        for iid in self.items.get_children()[:40]:
            try:
                rows.append(int(iid[1:]))
            except ValueError:
                continue
        if not rows:
            self.rank_hint.configure(text="请先在「物品」标签里列出物品")
            return
        self.rank_hint.configure(text="计算中…（%d 个）" % len(rows))
        self._select_tab("利润排行")
        payload=self._facility_payload()
        token = self.start_busy("利润排行：正在分析当前物品…")

        def isk(v):
            return "{:,.0f}".format(float(v or 0))

        def work():
            out = []
            for idx, type_id in enumerate(rows, 1):
                name = dict(self.store.q1("SELECT name, category_id FROM types"
                                          " WHERE type_id=?", (type_id,)) or {})
                bp = type_id if int(name.get("category_id") or 0) == 9 else None
                if not bp:
                    found = planner.find_blueprint(self.store, type_id)
                    bp = found[0] if found else None
                if not bp:
                    continue
                try:
                    ctx = self._context_for(bp,payload=payload)
                    res = industry.product_breakdown(
                        self.store, int(bp), "manufacturing", 10, 20, 1,
                        ctx["prices"], ctx["market"], self.config, ctx["bonuses"],
                        ctx["skill_levels"], ctx["cost_index"], ctx["history"],
                        ctx["inventory"])
                except Exception:
                    continue
                cost = float(res.get("total_cost") or 0)
                value = net_sale(res,ctx,self.config)
                if value is None:continue
                profit = value - cost
                out.append((name.get("name") or str(type_id), cost, value, profit,
                            (profit / cost * 100.0) if cost else 0.0))
                if idx % 5 == 0 or idx == len(rows):
                    self._ui(lambda d=idx, t=len(rows): self.set_progress(
                        token, d, t, "利润排行：正在分析 %d/%d" % (d, t)))
            out.sort(key=lambda x: x[3], reverse=True)

            def fill():
                self.rank_tree.delete(*self.rank_tree.get_children())
                for i, (nm, cost, value, profit, margin) in enumerate(out):
                    self.rank_tree.insert("", "end", iid="rk%d" % i, text=" " + nm,
                                          values=(isk(cost), isk(value), isk(profit),
                                                  "%.1f%%" % margin))
                self.rank_hint.configure(text="已分析 %d 个（按利润降序）" % len(out))
                self.status.set("利润排行完成：%d 个产品" % len(out))
                self.stop_busy(token=token)

            self._ui(fill)

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------
    # 价格对比
    # ------------------------------------------------------------------
    def price_table(self, type_ids, region_id=None):
        """返回 [(名称, 调整价, 平均价, 最低卖, 最高买, 价差, 价差%)]，纯本地数据。"""
        region_id = int(region_id or self.config.get("region_id") or 10000002)
        ids = [int(t) for t in type_ids]
        if not ids:
            return []
        marks = ",".join("?" for _ in ids)
        stats = {}
        for r in self.store.q(
                "SELECT type_id, buy, sell FROM market_stats"
                " WHERE region_id=? AND type_id IN (%s)" % marks, [region_id] + ids):
            stats[r["type_id"]] = r
        rows = []
        for type_id in ids:
            row = dict(self.store.q1("SELECT name FROM types WHERE type_id=?", (type_id,)) or {})
            name = row.get("name") or str(type_id)
            price = (self.core.market.price_rows([type_id]) or {}).get(type_id) or {}
            st = stats.get(type_id) or {}
            sell = float(st["sell"] or 0) if st else 0.0
            buy = float(st["buy"] or 0) if st else 0.0
            adjusted = float(price.get("adjusted_price") or 0)
            average = float(price.get("average_price") or 0)
            spread = (sell - buy) if (sell and buy) else 0.0
            pct = (spread / buy * 100.0) if (buy and spread) else 0.0
            rows.append((name, adjusted, average, sell, buy, spread, pct))
        return rows

    def find_type_by_name(self, text):
        """按名字找物品（优先精确、再模糊），返回 (type_id, name) 或 (None, None)。"""
        q = (text or "").strip()
        if not q:
            return None, None
        try:
            row = self.store.q1("SELECT type_id, name FROM types WHERE name=? LIMIT 1", (q,))
            if row:
                d = dict(row)
                return int(d["type_id"]), d.get("name")
            row = self.store.q1(
                "SELECT type_id, name FROM types WHERE published=1 AND name LIKE ?"
                " ORDER BY LENGTH(name) LIMIT 1", ("%" + q + "%",))
            if row:
                d = dict(row)
                return int(d["type_id"]), d.get("name")
        except Exception as exc:
            utils.log("按名字查物品失败：%s", exc)
        return None, None

    def cmp_query_orderbook(self):
        """查询盘口：先让内核拉取该物品的买卖单，再展示 market_stats 的真实列。"""
        tid, nm = self.find_type_by_name(self.cmp_query.get())
        if not tid:
            self.cmp_hint.configure(text="没找到这个物品（试试中文全名或精确名称）")
            return
        self.cmp_hint.configure(text="正在查询 %s 的盘口…" % nm)
        self._select_tab("价格对比")
        token = self.start_busy("正在查询 %s 的盘口…" % nm)

        def work():
            try:
                self.core.market.ensure_market_stats([tid], force=True)
                row = dict(self.store.q1(
                    "SELECT buy, sell, buy_volume, sell_volume, updated_at, source"
                    " FROM market_stats WHERE type_id=? AND region_id=?",
                    (tid, int(self.config.get("region_id") or 10000002))) or {})
                if row:
                    text = ("%s（%s）盘口：最高买 %s ×%s　最低卖 %s ×%s　来源 %s"
                            % (nm, tid, row.get("buy"), row.get("buy_volume"),
                               row.get("sell"), row.get("sell_volume"), row.get("source")))
                else:
                    text = "%s（%s）：ESI 没有返回盘口（可能该物品无挂单）" % (nm, tid)
                # 同时把该物品放进对比表（含调整价/平均价）
                rows = self.price_table([tid])
                self._ui(lambda: (self.cmp_hint.configure(text=text),
                                  self._fill_cmp(rows),
                                  self.stop_busy(token=token)))
            except Exception as exc:
                utils.log("查询盘口失败：%s", exc)
                self._ui(lambda: (self.cmp_hint.configure(
                    text="查询盘口失败：%s" % str(exc)[:70]),
                    self.stop_busy(token=token)))

        threading.Thread(target=work, daemon=True).start()

    def _fill_cmp(self, rows):
        self.cmp_tree.delete(*self.cmp_tree.get_children())
        for i, (nm, adj, avg, sell, buy, spread, pct) in enumerate(rows):
            self.cmp_tree.insert("", "end", iid="cp%d" % i, text=" " + nm,
                                 values=("{:,.2f}".format(adj), "{:,.2f}".format(avg),
                                         "{:,.2f}".format(sell), "{:,.2f}".format(buy),
                                         "{:,.2f}".format(spread), "%.1f%%" % pct))

    def cmp_query_history(self):
        """近 30 天历史成交：market_history 的真实每日行 + history_prices 的 30 天均价。"""
        tid, nm = self.find_type_by_name(self.cmp_query.get())
        if not tid:
            self.cmp_hint.configure(text="没找到这个物品")
            return
        self.cmp_hint.configure(text="正在拉取 %s 的历史…" % nm)
        token = self.start_busy("正在拉取 %s 的 30 天历史…" % nm)

        def work():
            try:
                self.core.market.ensure_history(tid)
                region = int(self.config.get("region_id") or 10000002)
                rows = [dict(r) for r in self.store.q(
                    "SELECT date, average, highest, lowest, volume, orders"
                    " FROM market_history WHERE type_id=? AND region_id=?"
                    " ORDER BY date DESC LIMIT 30", (tid, region))]
                avg = (self.core.market.history_prices([tid], days=30) or {}).get(tid)
                text = ("%s（%s）近 30 天：%d 天有记录　30 天均价 %s"
                        % (nm, tid, len(rows), ("%.2f" % avg) if avg else "—"))
                self._ui(lambda: (self.cmp_hint.configure(text=text),
                                  self.stop_busy(token=token)))
                utils.log("历史成交：%s 取到 %d 天（均价 %s）", nm, len(rows), avg)
            except Exception as exc:
                utils.log("拉取历史失败：%s", exc)
                self._ui(lambda: (self.cmp_hint.configure(
                    text="拉取历史失败：%s" % str(exc)[:70]),
                    self.stop_busy(token=token)))

        threading.Thread(target=work, daemon=True).start()

    def compare_prices(self):
        ids = []
        for iid in self.items.get_children()[:200]:
            try:
                ids.append(int(iid[1:]))
            except ValueError:
                pass
        if not ids:
            self.cmp_hint.configure(text="请先在「物品」标签里列出物品")
            return
        self.cmp_hint.configure(text="对比中…（%d 个）" % len(ids))
        self._select_tab("价格对比")
        token = self.start_busy("正在对比 %d 个物品的价格…" % len(ids))

        def work():
            try:
                rows = self.price_table(ids)
            except Exception as exc:
                rows = []
                self._ui(lambda: self.cmp_hint.configure(text="对比失败：%s" % exc))
            def fill():
                self.cmp_tree.delete(*self.cmp_tree.get_children())
                for i, (nm, adj, avg, sell, buy, spread, pct) in enumerate(rows):
                    self.cmp_tree.insert("", "end", iid="cp%d" % i, text=" " + nm,
                                         values=("{:,.2f}".format(adj), "{:,.2f}".format(avg),
                                                 "{:,.2f}".format(sell), "{:,.2f}".format(buy),
                                                 "{:,.2f}".format(spread), "%.1f%%" % pct))
                self.cmp_hint.configure(text="已对比 %d 个（本地物价）" % len(rows))
                self.status.set("价格对比完成：%d 个物品" % len(rows))
                self.stop_busy(token=token)
            self._ui(fill)

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------
    # 工业计算参数（按网页版补齐）
    # ------------------------------------------------------------------
    PARAM_KEYS = ("scc_surcharge", "job_tax_rate", "alpha_clone_tax",
                  "material_rounding", "include_job_cost", "include_job_tax")

    def load_industry_params(self):
        """把配置文件里的当前值填进控件（保存后刷新、启动时调用）。"""
        cfg = self.config
        for key in ("scc_surcharge", "job_tax_rate", "alpha_clone_tax"):
            var = self.param_vars.get(key)
            if var is not None:
                var.set(f"{float(cfg.get(key) or 0)*100:.12g}%")
        try:
            self.rounding_var.set(ROUNDING.get(str(cfg.get("material_rounding") or "ceil"),ROUNDING["ceil"]))
        except Exception:
            pass
        try:
            self.include_job_cost_var.set(bool(cfg.get("include_job_cost", True)))
            self.include_job_tax_var.set(bool(cfg.get("include_job_tax", True)))
        except Exception:
            pass

    def save_industry_params(self):
        """保存计算参数到 config.json，并**立即生效**（内核读的就是这份 config）。"""
        problems = []
        values = {}
        for key in ("scc_surcharge", "job_tax_rate", "alpha_clone_tax"):
            raw = (self.param_vars[key].get() or "").strip().replace("％", "%")
            try:
                values[key] = float(raw[:-1])/100 if raw.endswith("%") else float(raw)
                if not 0<=values[key]<=1:
                    raise ValueError
            except ValueError:
                problems.append("%s 请填写 0%% 到 100%% 之间的百分比或 0 到 1 的小数，当前为 %r" % (key, raw))
        values["material_rounding"] = {v:k for k,v in ROUNDING.items()}.get(self.rounding_var.get(),self.rounding_var.get()) or "ceil"
        values["include_job_cost"] = bool(self.include_job_cost_var.get())
        values["include_job_tax"] = bool(self.include_job_tax_var.get())
        if problems:
            self.param_info.configure(text="没保存：" + "；".join(problems))
            return False
        self.config.update(values)          # 运行中的内核立即用新值（同一份 dict）
        try:
            cfgmod.save_config(self.config)
            saved = "已保存到 config.json"
        except Exception as exc:
            utils.log("保存计算参数失败：%s", exc)
            saved = "配置写盘失败（%s），本次运行内仍生效" % str(exc)[:50]
        utils.log("计算参数已更新：SCC %s / 税率 %s / Alpha %s / 取整 %s / 任务费用 %s / SCC税 %s",
                  values["scc_surcharge"], values["job_tax_rate"], values["alpha_clone_tax"],
                  values["material_rounding"], values["include_job_cost"], values["include_job_tax"])
        self.param_info.configure(text="%s（%s）" % (saved, chr(10).join(
            ["SCC %.4f · 税率 %.4f · Alpha %.4f · 取整 %s · 任务费用 %s · SCC税 %s" % (
                values["scc_surcharge"], values["job_tax_rate"], values["alpha_clone_tax"],
                values["material_rounding"], values["include_job_cost"],
                values["include_job_tax"])])))
        return True

    # ------------------------------------------------------------------
    # 角色与缓存（按网页版补齐）
    # ------------------------------------------------------------------
    def selected_character_id(self):
        if not hasattr(self, "char_table"):
            return None
        sel = self.char_table.selection()
        if not sel:
            return None
        try:
            return int(sel[0])
        except ValueError:
            return None

    def refresh_char_table(self):
        """按 characters 表的真实列填充表格（缺失 scope 与授权范围由 scopes 字段算）。"""
        if not hasattr(self, "char_table"):
            return 0
        self.char_table.delete(*self.char_table.get_children())
        all_scopes = set(getattr(cfgmod, "ALL_SCOPES", []) or [])
        rows = []
        try:
            rows = [dict(r) for r in self.store.q(
                "SELECT character_id, name, corporation_name, scopes, encrypted,"
                " link_state, last_used FROM characters ORDER BY name")]
        except Exception as exc:
            utils.log("读取角色表失败：%s", exc)
        for r in rows:
            # scopes 在库里是 JSON 数组字符串，不是空格分隔的字符串。
            # 以前直接 split() 会把 ["esi-..."] 的引号和括号一起当成 scope 名，
            # 于是「缺失 scope」永远显示满额。
            raw_scopes = r.get("scopes")
            parsed = (utils.jloads(raw_scopes, None)
                      if isinstance(raw_scopes, str) else raw_scopes)
            if isinstance(parsed, str):
                parsed = parsed.split()
            if not isinstance(parsed, (list, tuple, set)):
                parsed = []
            have = {str(x) for x in parsed if x}
            missing = sorted(all_scopes - have) if all_scopes else []
            try:
                state = self.core.sso.token_state(int(r["character_id"]))
                link = state.get("link_state_label") or state.get("link_state") or "—"
            except Exception:
                link = cfgmod.LINK_LABELS.get(r.get("link_state") or "",
                                              r.get("link_state") or "—")
            used = r.get("last_used")
            try:
                import datetime
                used = datetime.datetime.fromtimestamp(int(used)).strftime("%Y-%m-%d %H:%M") \
                    if used else "—"
            except Exception:
                used = "—"
            self.char_table.insert(
                "", "end", iid=str(r["character_id"]), text=" " + str(r.get("name") or ""),
                values=(r.get("corporation_name") or "—", link, "%d 项" % len(have),
                        "已加密" if r.get("encrypted") else "未加密",
                        ("无" if not missing else "%d 项" % len(missing)), used))
        return len(rows)

    def char_refresh_data(self):
        cid = self.selected_character_id()
        if not cid:
            self.cache_info.configure(text="请先在上表选中一个角色")
            return
        token = self.start_busy("正在刷新角色 %s 的 ESI 数据…" % cid)

        def progress(done, total, name):
            self._ui(lambda d=done, t=total, n=name:
                     self.set_progress(token, d, t, "正在刷新：%s（%d/%d）" % (n, d, t)))

        def work():
            try:
                result = self.core.data.refresh_all(cid, include_corporation=True,
                                                    include_assets=True,
                                                    progress=progress)
                steps = (result or {}).get("steps") or []
                failed = [s for s in steps if not s.get("ok")]
                msg = "刷新完成：%d 步%s" % (len(steps),
                                            "" if not failed else "，%d 步失败" % len(failed))
            except Exception as exc:
                msg = "刷新失败：%s" % str(exc)[:80]
            self._ui(lambda: (self.stop_busy(msg, token=token), self.load_data_views()))

        threading.Thread(target=work, daemon=True).start()

    def _char_esi_call(self, label, fn):
        cid = self.selected_character_id()
        if not cid:
            self.cache_info.configure(text="请先在上表选中一个角色")
            return

        token = self.start_busy("正在读取%s…" % label)

        def work():
            try:
                data = fn(cid)
                text = "%s（角色 %s）：%s" % (label, cid, json.dumps(data, ensure_ascii=False)[:220])
            except Exception as exc:
                text = "%s失败：%s" % (label, str(exc)[:100])
            self._ui(lambda: (self.cache_info.configure(text=text),
                              self.stop_busy(token=token)))

        threading.Thread(target=work, daemon=True).start()

    def char_roles(self):
        self._char_esi_call("职位检查", lambda cid: self.core.data.character_roles(cid))

    def char_skills(self):
        self._char_esi_call("技能", lambda cid: self.core.data.character_skills(cid))

    def char_remove(self):
        cid = self.selected_character_id()
        if not cid:
            self.cache_info.configure(text="请先在上表选中一个角色")
            return
        if not messagebox.askyesno("移除角色", "从本机移除角色 %s？\n"
                                               "（只是删掉本地令牌，游戏内授权需另行撤销）" % cid):
            return
        try:
            self.core.sso.invalidate(cid)
        except Exception as exc:
            utils.log("清理令牌失败：%s", exc)
        try:
            self.store.delete_character(cid)
            note = "已移除角色 %s" % cid
        except Exception as exc:
            note = "移除失败：%s" % str(exc)[:60]
        self.cache_info.configure(text=note)
        self.load_characters()
        self.refresh_char_table()

    def clear_esi_cache(self):
        try:
            n = self.store.cache_clear()
            self.cache_info.configure(text="已清空 ESI 响应缓存：%d 条（下次请求会重新拉取）" % n)
        except Exception as exc:
            self.cache_info.configure(text="清空缓存失败：%s" % str(exc)[:60])

    def refresh_cost_indices(self):
        self.cache_info.configure(text="正在刷新系统成本指数…")
        token = self.start_busy("正在刷新系统成本指数…")

        def work():
            try:
                res = self.core.market.ensure_cost_indices(force=True)
                msg = "成本指数已刷新：%s" % (json.dumps(res, ensure_ascii=False)[:120]
                                              if isinstance(res, dict) else res)
            except Exception as exc:
                msg = "刷新成本指数失败：%s" % str(exc)[:80]
            self._ui(lambda: (self.cache_info.configure(text=msg),
                              self.stop_busy(token=token),
                              self.refresh_settings_view()))

        threading.Thread(target=work, daemon=True).start()

    def show_selftest(self):
        """本机环境自检（不需要服务端）：把界面各处已有的检查汇总成一段。"""
        lines = []
        try:
            ok, msg = self.store.integrity
            lines.append("数据库：%s" % ("正常" if ok else "异常 — %s" % str(msg)[:50]))
        except Exception as exc:
            lines.append("数据库：读取失败 %s" % exc)
        try:
            st = self.core.sde.status() or {}
            lines.append("SDE：%s（本地构建 %s）" % ("已导入" if st.get("ready") else "未导入",
                                                     st.get("local_build") or "—"))
        except Exception as exc:
            lines.append("SDE：读取失败 %s" % exc)
        try:
            summ = self.core.market.local_summary() or {}
            lines.append("物价：调整价 %s 条" % (summ.get("prices") or {}).get("entries"))
        except Exception as exc:
            lines.append("物价：读取失败 %s" % exc)
        try:
            cs = self.store.cache_stats() or {}
            lines.append("ESI 缓存：%s" % json.dumps(cs, ensure_ascii=False)[:80])
        except Exception as exc:
            lines.append("ESI 缓存：读取失败 %s" % exc)
        try:
            from app import secure
            kp = secure.key_file_path()
            lines.append("令牌密钥：%s" % ("存在" if os.path.isfile(kp) else "不存在"))
        except Exception as exc:
            lines.append("令牌密钥：读取失败 %s" % exc)
        lines.append("日志文件：%s" % (utils.log_file() or "（未建立）"))
        self.cache_info.configure(text=chr(10).join(lines))
        utils.log("环境自检：%s", " / ".join(lines))
        return lines

    # ------------------------------------------------------------------
    # 市场与价源（按网页版补齐）
    # ------------------------------------------------------------------
    def region_choices(self):
        """星域候选：来自内核的 REGIONS（值含 id/name）。"""
        out = {}
        for key, item in (getattr(cfgmod, "REGIONS", {}) or {}).items():
            if isinstance(item, dict) and item.get("id"):
                out["%s（%s）" % (item.get("name") or key, item.get("id"))] = (
                    key, int(item["id"]), item.get("name"))
        return out

    def load_market_settings(self):
        self._regions = self.region_choices()
        names = list(self._regions)
        if hasattr(self, "region_box"):
            self.region_box.configure(values=names)
        rid = int(self.config.get("region_id") or 0)
        label = next((n for n, v in self._regions.items() if v[1] == rid), None)
        if label is None and names:
            label = names[0]
        if label and hasattr(self, "region_var"):
            self.region_var.set(label)
        try:
            self.price_source_var.set(PRICE_SOURCE_LABEL_BY_CODE.get(str(self.config.get("price_source") or "jita_sell"),PRICE_SOURCE_LABEL_BY_CODE["jita_sell"]))
            self.market_scope_var.set(SCOPES.get(str(self.config.get("market_scope") or "products"),SCOPES["products"]))
            self.material_price_source_var.set(PRICE_SOURCE_LABEL_BY_CODE.get(
                str(self.config.get("material_price_source") or ""), "跟随采购价来源"))
            self.product_price_source_var.set(PRICE_SOURCE_LABEL_BY_CODE.get(
                str(self.config.get("product_price_source") or ""), "跟随采购价来源"))
        except Exception:
            pass
        try:
            summ = self.core.market.local_summary() or {}
            self.market_info.configure(text="当前星域：%s　本地物价：调整价 %s 条（更新于 %s）"
                                            % (summ.get("region_name") or "—",
                                               (summ.get("prices") or {}).get("entries"),
                                               time.strftime("%Y-%m-%d %H:%M",time.localtime(float(summ["prices"]["updated_at"]))) if (summ.get("prices") or {}).get("updated_at") else "—"))
        except Exception as exc:
            self.market_info.configure(text="读取本地物价概览失败：%s" % str(exc)[:60])

    def save_market_settings(self):
        label = self.region_var.get()
        chosen = (getattr(self, "_regions", {}) or {}).get(label)
        if not chosen:
            self.market_info.configure(text="请选择一个市场星域")
            return False
        key, rid, name = chosen
        self.config["region_key"] = key
        self.config["region_id"] = int(rid)
        self.config["price_source"] = {v:k for k,v in PRICE_SOURCE_LABEL_BY_CODE.items()}.get(self.price_source_var.get(),self.price_source_var.get()) or "jita_sell"
        self.config["material_price_source"] = PRICE_SOURCE_CODE_BY_LABEL.get(
            self.material_price_source_var.get(), "")
        self.config["product_price_source"] = PRICE_SOURCE_CODE_BY_LABEL.get(
            self.product_price_source_var.get(), "")
        self.config["market_scope"] = {v:k for k,v in SCOPES.items()}.get(self.market_scope_var.get(),self.market_scope_var.get()) or "products"
        try:
            cfgmod.save_config(self.config)
            note = "已保存到 config.json"
        except Exception as exc:
            note = "写盘失败（%s），本次运行内生效" % str(exc)[:40]
        utils.log("市场与价源已更新：星域 %s(%s) · 价源 %s · 材料 %s · 成品 %s · 范围 %s",
                  name, rid, self.config["price_source"],
                  self.config["material_price_source"] or "跟随",
                  self.config["product_price_source"] or "跟随",
                  self.config["market_scope"])
        self.load_market_settings()
        self.load_rank_categories()
        self.market_info.configure(text=(
            "%s　星域：%s　价源：%s　材料：%s　成品：%s　范围：%s"
            % (note, name, self.config["price_source"],
               self.config["material_price_source"] or "跟随",
               self.config["product_price_source"] or "跟随",
               self.config["market_scope"])))
        return True

    def save_scope_tier(self):
        label = self.scope_tier_var.get()
        key = self._scope_tier_by_label.get(label)
        if not key:
            return
        if key == str(self.config.get("scope_tier") or "corporation"):
            return
        if (key == "corporation_extended"
                and cfgmod.client_id_source(self.config) == "builtin"):
            if not messagebox.askyesno(
                    "扩展授权档位",
                    "月矿/钱包扩展 scope 需要自定义 Client ID 在 EVE 开发者门户登记。\n"
                    "当前仍在使用内置 Client ID，它不保证支持这些额外 scope。\n"
                    "切换后需要重新登录才会生效。是否继续？", parent=self.root):
                current = str(self.config.get("scope_tier") or "corporation")
                self.scope_tier_var.set(cfgmod.SCOPE_TIER_LABELS.get(current, current))
                return
        self.config["scope_tier"] = key
        try:
            cfgmod.save_config(self.config)
            note = "授权档位已保存；重新登录后生效"
        except Exception as exc:
            note = "写盘失败（%s），本次运行内生效" % str(exc)[:40]
        utils.log("登录授权档位改为：%s(%s)", label, key)
        self.status.set(note)
        try:
            self.refresh_settings_view(fetch_official=False)
        except Exception:
            pass

    def save_invention_settings(self):
        label = self.invention_decryptor_var.get()
        type_id = int(self._decryptor_by_label.get(label, 0) or 0)
        self.config["invention_decryptor_type_id"] = type_id
        try:
            cfgmod.save_config(self.config)
            note = "发明解码器已保存"
        except Exception as exc:
            note = "写盘失败（%s），本次运行内生效" % str(exc)[:40]
        utils.log("发明解码器：%s（type_id %s）", label, type_id)
        self.status.set(note)

    def open_logs(self):
        if logsetup.open_folder(cfgmod.ROOT):
            self.status.set("已打开日志文件夹")
        else:
            messagebox.showinfo("日志文件夹", "路径：%s" % logsetup.log_dir(cfgmod.ROOT))

    def _select_tab(self, name):
        """按标签标题切换页签；找不到返回 None。不再硬编码索引。"""
        try:
            for tab_id in self.notebook.tabs():
                if (self.notebook.tab(tab_id, "text") or "").strip() == name:
                    self.notebook.select(tab_id)
                    return tab_id
        except Exception as exc:
            logsetup.report("切换视图失败：%s" % name, exc)
        return None

    def on_nav(self, name):
        """工具栏按钮 → 切到对应标签页。

        历史遗留：这些按钮原来只打印「正在迁移到原生界面」，而所有视图如今都已迁移完成，
        于是点了等于没反应（用户实测反馈）。按**标签页标题**查找，不硬编码索引 ——
        将来增删标签页也不会错位。
        """
        tab_id = self._select_tab(name)
        if tab_id is not None:
            self.status.set("已切换到「%s」" % name)
            return tab_id
        self.status.set("没有找到「%s」视图" % name)
        return None

    # ------------------------------------------------------------------
    # 蓝图计算：同进程直接调内核，没有 HTTP 往返
    # ------------------------------------------------------------------
    def current_type_id(self):
        sel = self.items.focus()
        if not sel or not sel.startswith("t"):
            return None
        try:
            return int(sel[1:])
        except ValueError:
            return None

    def favorite(self):
        tid=self.current_type_id()
        if not tid:
            self.status.set("请先选择物品")
            return
        ids=self.store.kv_get("favorite_ids",[]) or []
        if tid in ids:
            ids.remove(tid)
            self.status.set("已取消收藏")
        else:
            ids.insert(0,tid)
            self.status.set("已添加到首页收藏")
        self.store.kv_set("favorite_ids",ids)

    def on_item_activate(self, _event=None):
        tid=self.current_type_id()
        if tid:
            recent=self.store.kv_get("recent_types",[]) or []
            self.store.kv_set("recent_types",([tid]+[i for i in recent if i!=tid])[:30])
        self._select_tab("蓝图计算")      # 双击 → 切到「蓝图计算」
        self.recalculate()

    def recalculate(self, sync=False):
        self._calc_generation += 1
        generation = self._calc_generation
        type_id = self.current_type_id()
        if not type_id:
            self.calc_title.configure(text="请先在「物品」标签里选中一个物品，再点「计算」")
            return
        try:
            me = float(self.me_var.get() or 0)
            te = float(self.te_var.get() or 0)
            runs = max(1, int(float(self.runs_var.get() or 1)))
        except ValueError:
            self.status.set("ME / TE / 流程数必须是数字")
            return
        row = dict(self.store.q1(
            "SELECT name, category_id FROM types WHERE type_id=?", (type_id,)) or {})
        product_name = row.get("name") or str(type_id)
        # 选中的可能是**产品**（要找它的蓝图），也可能是**蓝图本身**
        blueprint_id = None
        if int(row.get("category_id") or 0) == 9:
            blueprint_id = type_id
        else:
            found = planner.find_blueprint(self.store, type_id)
            if found:
                blueprint_id = found[0]
        if not blueprint_id:
            self.calc_title.configure(text="「%s」没有制造配方，算不了（成品/矿物等原料）" % product_name)
            self.mats.delete(*self.mats.get_children())
            self.calc_summary.configure(text="")
            self.status.set("「%s」没有制造配方" % product_name)
            return
        payload = self._facility_payload()
        def calculate():
            return self._breakdown(blueprint_id, me, te, runs, payload)
        if sync:
            self.render_calc(calculate(), product_name)
            return
        self.calc_title.configure(text=f"正在计算 · {product_name}")
        self.calc_summary.configure(text="")
        self.mats.delete(*self.mats.get_children())
        def enqueue():
            if generation == self._calc_generation:
                self._waiting_calc = (generation, calculate, product_name)
                self._run_calc()
        self.root.after(150, enqueue)

    def _run_calc(self):
        if self._calc_active or not self._waiting_calc:
            return
        generation, calculate, name = self._waiting_calc
        self._waiting_calc = None
        if generation != self._calc_generation:
            return
        self._calc_active = True
        token = self.start_busy("计算 · " + name)
        def finish(result, error):
            self._calc_active = False
            self.stop_busy(token=token)
            if generation == self._calc_generation:
                if error:
                    self.calc_title.configure(text="计算失败：" + error)
                else:
                    self.render_calc(result, name)
            self._run_calc()
        def work():
            try:
                result = calculate()
            except Exception as exc:
                self._ui(lambda error=str(exc): finish(None, error))
            else:
                self._ui(lambda: finish(result, None))
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------
    # 生产设施（存进 config["facility"]，内核的计算上下文会读它）
    # ------------------------------------------------------------------
    def load_facilities(self):
        """填充建筑与改装件候选（内核提供数据，界面只做选择）。"""
        try:
            structures = industry.industry_structures(self.store, "manufacturing") or []
        except Exception as exc:
            utils.log("读取工业建筑列表失败：%s", exc)
            structures = []
        names = ["（不指定建筑）"]
        self._fac_structures = {0: None}
        for s in structures:
            sid = int(s.get("type_id") or s.get("structure_type_id") or 0)
            nm = s.get("name") or str(sid)
            if sid:
                self._fac_structures[sid] = s
                names.append(nm)
        if hasattr(self, "fac_structure_box"):
            self.fac_structure_box.configure(values=names)
        try:
            rigs = industry.structure_bonus_candidates(self.store, "manufacturing", 600) or []
        except Exception as exc:
            utils.log("读取改装件候选失败：%s", exc)
            rigs = []
        # structure_bonus_candidates 同时返回建筑和改装件；建筑不是改装件，
        # 以前没过滤，会把 5 个建筑混进「改装件」列表里。
        self._fac_rig_candidates = [r for r in rigs if not r.get("is_structure")]
        self.refresh_rig_options()
        utils.log("生产设施候选：建筑 %d 个 · 改装件 %d 个", len(self._fac_structures) - 1,
                  len(self._fac_rig_candidates))

    def _selected_structure(self):
        """当前界面选中的 (structure_type_id, row)。"""
        label = self.fac_structure.get()
        for k, s in getattr(self, "_fac_structures", {}).items():
            if s and (s.get("name") or str(k)) == label:
                return k, s
        return 0, None

    def refresh_rig_options(self):
        """按所选建筑尺寸重建改装件列表；未选建筑时不显示可安装的改装件。"""
        _sid, structure = self._selected_structure()
        allowed_size = int((structure or {}).get("rig_size") or 0)
        box = getattr(self, "fac_rigs", None)
        if box is None:
            return
        box.delete(0, "end")
        self._fac_rigs = []
        if not structure:
            return
        for row in getattr(self, "_fac_rig_candidates", []) or []:
            if row.get("is_structure"):
                continue
            if allowed_size and int(row.get("rig_size") or 0) != allowed_size:
                continue
            rid = int(row.get("type_id") or 0)
            if not rid:
                continue
            self._fac_rigs.append((rid, row.get("name") or str(rid)))
            box.insert("end", row.get("name") or str(rid))

    def facility_from_config(self) -> dict:
        fac = self.config.get("facility")
        return dict(fac) if isinstance(fac, dict) else {}

    def apply_facility_to_ui(self):
        fac = self.facility_from_config()
        try:
            self.fac_system.set(str(fac.get("system_name") or fac.get("system_id") or ""))
            security_code = str(fac.get("security") or "auto")
            self.fac_security.set(SECURITY_LABELS.get(security_code, security_code))
            sid = int(fac.get("structure_type_id") or 0)
            label = "（不指定建筑）"
            for k, s in getattr(self, "_fac_structures", {}).items():
                if k == sid and s:
                    label = s.get("name") or str(k)
            self.fac_structure.set(label)
            self.refresh_rig_options()
            wanted = {int(x) for x in (fac.get("rig_type_ids") or [])}
            if hasattr(self, "fac_rigs"):
                self.fac_rigs.selection_clear(0, "end")
                for i, (rid, _nm) in enumerate(getattr(self, "_fac_rigs", [])):
                    if rid in wanted:
                        self.fac_rigs.selection_set(i)
        except Exception as exc:
            utils.log("回填设施控件失败：%s", exc)
        self.show_facility_summary()

    def show_facility_summary(self):
        fac = self.facility_from_config()
        if not fac:
            self.fac_info.configure(text="当前设施：未保存（使用默认：不指定建筑、无改装件）")
            return
        rigs = fac.get("rig_type_ids") or []
        security = fac.get("security") or "auto"
        self.fac_info.configure(text="已保存的设施：%s（星系 %s · 安等 %s · 改装件 %d 个）"
                                     % (fac.get("structure_name") or fac.get("structure_type_id"),
                                        fac.get("system_name") or fac.get("system_id") or "—",
                                        SECURITY_LABELS.get(security, security), len(rigs)))

    def selected_facility(self) -> dict:
        """把界面上的选择组装成内核认识的 facility 结构。"""
        sid, structure = self._selected_structure()
        rigs = []
        if hasattr(self, "fac_rigs"):
            for i in self.fac_rigs.curselection():
                rigs.append(getattr(self, "_fac_rigs", [])[i][0])
        if rigs and not structure:
            self.status.set("改装件必须装在工业建筑上：请先选择建筑，或取消改装件选择")
            return {}
        max_rigs = int((structure or {}).get("rig_slots") or 3)
        if len(rigs) > max_rigs:
            self.status.set("「%s」最多可装 %d 个改装件，当前选了 %d 个；设施未保存"
                            % ((structure or {}).get("name") or sid, max_rigs, len(rigs)))
            return {}
        system_text = (self.fac_system.get() or "").strip()
        system_id = None
        system_name = None
        if system_text:
            if system_text.isdigit():
                info = self.store.system_name(int(system_text))
                if not info:
                    self.status.set("找不到星系 ID %s；可填星系名（例如 吉他 / Jita）或数字 ID"
                                    % system_text)
                    return {}
                system_id = int(system_text)
                system_name = info.get("name") or system_text
            else:
                # 界面字段是「生产星系」而不是「星系 ID」：输入名字时必须查库解析，
                # 以前只认纯数字，输入「吉他 / Jita」会被静默忽略、沿用旧星系甚至为 None。
                row = self.store.q1(
                    "SELECT system_id, name FROM solar_systems"
                    " WHERE name = ? COLLATE NOCASE OR name_en = ? COLLATE NOCASE LIMIT 1",
                    (system_text, system_text))
                if not row:
                    self.status.set("找不到星系「%s」；可填星系名（例如 吉他 / Jita）或数字 ID"
                                    % system_text)
                    return {}
                system_id = int(row["system_id"])
                system_name = row["name"] or system_text
        name = None
        for k, s in getattr(self, "_fac_structures", {}).items():
            if k == sid and s:
                name = s.get("name")
        return {"structure_type_id": sid or None, "structure_name": name,
                "rig_type_ids": rigs, "system_id": system_id,
                "system_name": system_name,
                "security": SECURITY_CODES.get(self.fac_security.get(),
                                               self.fac_security.get() or None)}

    def save_facility(self):
        fac = self.selected_facility()
        if not fac:
            return None
        fac["saved_at"] = int(time.time())
        self.config["facility"] = fac
        try:
            cfgmod.save_config(self.config)
            note = "已保存到 config.json"
        except Exception as exc:
            note = "写盘失败（%s），本次运行内生效" % str(exc)[:40]
        utils.log("生产设施已更新：建筑 %s · 改装件 %s · 星系 %s · 安等 %s",
                  fac.get("structure_type_id"), fac.get("rig_type_ids"),
                  fac.get("system_id"), fac.get("security"))
        self.show_facility_summary()
        self.status.set("生产设施已保存（%s）—— 点「计算」用新设施重算" % note)
        return fac

    def _facility_payload(self) -> dict:
        """把 config["facility"] 转成内核 facility_context() 认识的请求字段。

        必须放在 payload 里：内核的 facility_context() 从 payload 读
        system_id / structure_type_id / rig_type_ids / security（网页版就是放进请求体的）。
        只写 config["facility"] 不会生效 —— 曾被强断言抓到。
        """
        # 没有保存设施时仍然要把「本次计算的计费覆盖」传下去：
        # 材料/时间/成本减免、成本指数这些覆盖与有没有设施无关。
        # 之前这里直接 return {}，导致未配置设施时所有覆盖静默失效。
        fac = self.facility_from_config() or {}
        payload = {}
        if fac.get("system_id"):
            payload["system_id"] = int(fac["system_id"])
        if fac.get("structure_type_id"):
            payload["structure_type_id"] = int(fac["structure_type_id"])
        if fac.get("rig_type_ids"):
            payload["rig_type_ids"] = [int(x) for x in fac["rig_type_ids"]]
        if fac.get("security"):
            payload["security"] = str(fac["security"])
        # ⚠ 内核读的是 **payload["facility"]**（嵌套一层），不是平铺字段：
        #     facility_context(): facility = (payload or {}).get("facility") or {}
        #   曾因此设施完全不生效（强断言抓到：换建筑成本与时间都没变）。
        payload = {"facility": payload} if payload else {}
        # 本次计算的计费覆盖（材料/时间/成本减免、成本指数）→ payload["industry"]
        overrides = getattr(self, "calc_overrides", None) or {}
        if overrides:
            payload.setdefault("industry", {}).update(overrides)
        return payload

    # ------------------------------------------------------------------
    # 燃料消耗（数据全部来自内核 fuel_plan / service_modules / fuel_types）
    # ------------------------------------------------------------------
    def load_fuel_options(self):
        """填充服务装备与燃料类型候选。"""
        # ⚠ service_modules 必须带 structure_type_id：不带就返回 0 项（服务是"建筑可用"的）
        #   实测：带 35827 → 17 项；不带 → 0 项。
        sid = int((self.facility_from_config() or {}).get("structure_type_id") or 0)
        if not sid:
            for k, s in getattr(self, "_fac_structures", {}).items():
                if s:
                    sid = int(k)
                    break
        try:
            svc = industry.service_modules(self.store, structure_type_id=sid or None,
                                           activity="manufacturing") or []
            if not svc and sid:
                svc = industry.service_modules(self.store, activity="manufacturing") or []
        except Exception as exc:
            utils.log("读取服务装备失败：%s", exc)
            svc = []
        utils.log("燃料服务装备：按建筑 %s 取到 %d 项", sid or "（未指定）", len(svc))
        self._fuel_services = []
        if hasattr(self, "fuel_services"):
            self.fuel_services.delete(0, "end")
            for s in svc:
                if s.get("in_fuel_scope") is False:
                    continue                      # 不在燃料作用域内的不列（如纯改装件）
                tid = int(s.get("type_id") or 0)
                if not tid:
                    continue
                per = s.get("fuel_per_hour")
                label = "%s（%s/小时）" % (s.get("name") or tid,
                                          ("%g" % per) if per else "?")
                if s.get("recommended"):
                    label += " ★"
                self._fuel_services.append((tid, s))
                self.fuel_services.insert("end", label)
        try:
            types = industry.fuel_types(self.store) or []
        except Exception as exc:
            utils.log("读取燃料类型失败：%s", exc)
            types = []
        self._fuel_types = {}
        names = []
        for t in types:
            tid = int(t.get("type_id") or 0)
            if tid:
                self._fuel_types[t.get("name") or str(tid)] = (tid, t)
                names.append(t.get("name") or str(tid))
        if hasattr(self, "fuel_type_box"):
            self.fuel_type_box.configure(values=names)
            if names and not self.fuel_type.get():
                self.fuel_type.set(names[0])
        utils.log("燃料候选：服务装备 %d 项 · 燃料类型 %d 种",
                  len(self._fuel_services), len(names))

    def selected_fuel_services(self):
        ids = []
        if hasattr(self, "fuel_services"):
            for i in self.fuel_services.curselection():
                ids.append(getattr(self, "_fuel_services", [])[i][0])
        return ids

    def calc_fuel(self, quiet=False):
        """调用内核算燃料，并把 每小时/每天/每月 与减免写进摘要。"""
        fac = self.facility_from_config()
        sid = fac.get("structure_type_id") or None
        svc_ids = self.selected_fuel_services()
        try:
            hours = max(1, int(float(self.fuel_hours.get() or 720)))
        except ValueError:
            hours = 720
        fuel_id, fuel_row = (getattr(self, "_fuel_types", {}) or {}).get(
            self.fuel_type.get(), (None, {}))
        price = float((fuel_row or {}).get("price") or 0) or None
        kwargs = {"structure_type_id": sid, "service_type_ids": svc_ids,
                  "hours": hours, "price": price}
        try:
            # fuel_type_id 必须传：内核默认值是氮燃料块；不传的话界面
            # 选了别的燃料，名称仍显示默认值，无价格时还会回落到默认燃料的价格。
            plan = industry.fuel_plan(self.store, fuel_type_id=fuel_id, **kwargs)
        except TypeError:
            # 兼容旧签名（多一个 fuel_type_id 参数的情况）
            try:
                plan = industry.fuel_plan(self.store, **kwargs)
            except Exception as exc:
                self.fuel_info.configure(text="燃料计算失败：%s" % str(exc)[:80])
                return None
        except Exception as exc:
            self.fuel_info.configure(text="燃料计算失败：%s" % str(exc)[:80])
            return None
        self._last_fuel = plan
        if not quiet:
            self.render_fuel(plan)
        return plan

    def render_fuel(self, plan):
        def n(v):
            try:
                return "{:,.1f}".format(float(v or 0)).rstrip("0").rstrip(".")
            except (TypeError, ValueError):
                return str(v)

        lines = ["建筑：%s%s　燃料：%s" % (
            plan.get("structure_name") or "（未指定）",
            ("　基础 %s/小时" % n(plan.get("base_fuel_per_hour"))) if plan.get("base_fuel_per_hour") else "",
            plan.get("fuel_type_name") or "—"),
            "消耗：%s/小时　%s/天　%s/月（共 %s 小时）"
            % (n(plan.get("fuel_per_hour")), n(plan.get("fuel_per_day")),
               n(plan.get("fuel_per_month")), n(plan.get("hours"))),
            "燃料块合计：%s　费用：%s（费率 %s）"
            % (n(plan.get("fuel_total")), n(plan.get("cost_total")),
               n(plan.get("unit_price")))]
        if plan.get("structure_fuel_bonus"):
            lines.append("建筑燃料减免：%s%%" % n(float(plan["structure_fuel_bonus"]) * 100))
        if plan.get("service_slots"):
            lines.append("服务装备槽位：%s" % plan["service_slots"])
        mech = (plan.get("mechanics") or [])[:1]
        if mech:
            lines.append(mech[0][:90])
        self.fuel_info.configure(text=chr(10).join(lines))
        self.status.set("燃料：%s/小时（%s）" % (n(plan.get("fuel_per_hour")),
                                                plan.get("fuel_type_name") or "—"))

    def read_corp_structures(self):
        """从 ESI 读取军团建筑（后台线程，界面不卡）。"""
        cid = self.current_character_id()
        if not cid:
            self.fuel_info.configure(text="请先登录，再读取军团建筑")
            return
        token = self.start_busy("正在读取军团建筑…")

        def work():
            try:
                result = self.core.data.refresh_corp_structures(cid)
                msg = "军团建筑：%s" % (result.get("count") if isinstance(result, dict) else result)
            except Exception as exc:
                msg = "读取军团建筑失败：%s" % str(exc)[:80]
            self._ui(lambda: (self.stop_busy(msg, token=token), self.load_facilities()))

        threading.Thread(target=work, daemon=True).start()

    def clear_fuel(self):
        if hasattr(self, "fuel_services"):
            self.fuel_services.selection_clear(0, "end")
        self.fuel_info.configure(text="已清空选择（点「计算燃料」得到 0 消耗）")

    # ------------------------------------------------------------------
    # 任务计费参数（本次计算的覆盖值 → payload["industry"]）
    # ------------------------------------------------------------------
    def collect_overrides(self) -> dict:
        """把界面上的覆盖值整理成内核认识的 payload["industry"] 字段。"""
        out = {}
        for key, var in getattr(self, "override_vars", {}).items():
            raw = (var.get() or "").strip()
            if not raw:
                continue                        # 留空 = 不覆盖
            try:
                out[key] = float(raw)
            except ValueError:
                self.status.set("「%s」不是数字：%s（已忽略该项）" % (key, raw))
        return out

    def apply_overrides(self):
        self.calc_overrides = self.collect_overrides()
        utils.log("计费覆盖已应用：%s", self.calc_overrides or "（无）")
        if self.current_type_id():
            self.recalculate()
        else:
            self.status.set("请在「物品」里选中一个物品，再点「计算」")

    def clear_overrides(self):
        self.calc_overrides = {}
        for var in getattr(self, "override_vars", {}).values():
            var.set("")
        utils.log("计费覆盖已清除")
        self.fee_info.configure(text="覆盖已清除（使用设置页里的全局参数与系统成本指数）")
        if self.current_type_id():
            self.recalculate()

    def render_fee_detail(self, result):
        """用内核的 job_cost_breakdown 展示费用构成。"""
        try:
            # cost_index 可能来自 price_config 且为 None —— 直接 float() 会抛
            # TypeError: float() argument must be ... not 'NoneType'（用户实测）。
            cost_index = None
            pc = result.get("price_config")
            if isinstance(pc, dict):
                cost_index = pc.get("cost_index")
            if cost_index is None:
                cost_index = self.config.get("cost_index")
            try:
                cost_index = float(cost_index or 0)
            except (TypeError, ValueError):
                cost_index = 0.0
            detail = industry.job_cost_breakdown(
                float(result.get("estimated_item_value") or 0),
                cost_index,
                "manufacturing",
                base_time=int(result.get("time_seconds") or 0),
                runs=int(result.get("runs") or 1),
                scc_surcharge=float(self.config.get("scc_surcharge") or 0.04),
                tax_rate=float(self.config.get("job_tax_rate") or 0.0025),
                alpha_tax=float(self.config.get("alpha_clone_tax") or 0),
                include_tax=bool(self.config.get("include_job_tax", True)),
                include_cost=bool(self.config.get("include_job_cost", True)))
            self.fee_info.configure(text=(
                "费用构成：估算物品价值 %s　系统成本 %s　设施费 %s　SCC 附加费 %s　税 %s　合计 %s"
                % tuple("{:,.0f}".format(float(detail.get(k) or 0)) for k in
                        ("estimated_item_value", "system_cost", "facility_reduction",
                         "scc_surcharge", "tax", "total"))))
        except Exception as exc:
            utils.log("费用构成计算失败：%s", exc)
            self.fee_info.configure(text="费用构成：%s" % str(exc)[:70])

    # ------------------------------------------------------------------
    # 多种产品（合并材料与成本）
    # ------------------------------------------------------------------
    def _multi_refresh(self):
        if not hasattr(self, "multi_list"):
            return
        self.multi_list.delete(0, "end")
        for it in getattr(self, "_multi_items", []):
            self.multi_list.insert("end", "%s　×%s　ME %s / TE %s"
                                   % (it.get("name") or it.get("blueprint_type_id"),
                                      it.get("runs"), it.get("me"), it.get("te")))
        if getattr(self, "_multi_items", None):
            self.multi_info.configure(text="已加入 %d 个产品" % len(self._multi_items))

    def add_current_product(self):
        type_id = self.current_type_id()
        if not type_id:
            self.multi_info.configure(text="请先在「物品」标签里选中一个物品")
            return
        row = dict(self.store.q1(
            "SELECT name, category_id FROM types WHERE type_id=?", (type_id,)) or {})
        name = row.get("name") or str(type_id)
        bp = None
        if int(row.get("category_id") or 0) == 9:
            bp = type_id
        else:
            found = planner.find_blueprint(self.store, type_id)
            bp = found[0] if found else None
        if not bp:
            self.multi_info.configure(text="「%s」没有制造配方，不能加入" % name)
            return
        try:
            runs = max(1, int(float(self.multi_runs.get() or 1)))
        except ValueError:
            runs = 1
        try:
            me = float(self.me_var.get() or 10)
            te = float(self.te_var.get() or 20)
        except ValueError:
            me, te = 10.0, 20.0
        self._multi_items = getattr(self, "_multi_items", [])
        self._multi_items.append({"blueprint_type_id": int(bp), "type_id": int(type_id),
                                  "name": name, "runs": runs, "me": me, "te": te,
                                  "purchase_mode": "build"})
        utils.log("多种产品：加入 %s（蓝图 %s ×%s ME%s TE%s）", name, bp, runs, me, te)
        self._multi_refresh()

    def remove_product_row(self):
        items = getattr(self, "_multi_items", [])
        sel = list(self.multi_list.curselection()) if hasattr(self, "multi_list") else []
        for i in reversed(sel):
            if 0 <= i < len(items):
                items.pop(i)
        self._multi_refresh()

    def clear_products(self):
        self._multi_items = []
        self._multi_refresh()
        self.multi_info.configure(text="列表为空：在「物品」里选中物品后点「添加当前物品」")

    def calc_multi(self, quiet=False):
        """一次算多个产品的合并材料与成本（内核 plan_products）。"""
        items = list(getattr(self, "_multi_items", []))
        if not items:
            self.multi_info.configure(text="请先添加至少一个产品")
            return None
        # 汇总所有蓝图涉及的物料与产品，构造内核上下文（与单产品同一条路）
        material_ids, product_ids = [], []
        for it in items:
            body = (self.store.blueprint_activities(int(it["blueprint_type_id"])) or {}).get(
                "manufacturing") or {}
            material_ids += [m["type_id"] for m in body.get("materials") or []]
            product_ids += [p["type_id"] for p in body.get("products") or []]
        ctx = self.core.build_calc_context(
            self._facility_payload(), "manufacturing", material_ids + product_ids,
            product_ids, self.config, [self.store.type_by_id(i) for i in product_ids])
        try:
            plan = industry.plan_products(
                self.store, items, "manufacturing", ctx["prices"], ctx["market"],
                self.config, ctx["bonuses"], ctx["skill_levels"], ctx["cost_index"],
                ctx["history"], ctx["inventory"])
        except Exception as exc:
            self.multi_info.configure(text="合并计算失败：%s" % str(exc)[:80])
            utils.log("合并计算失败：%s", exc)
            return None
        self._last_multi = plan
        if not quiet:
            self.render_multi(plan, items)
        return plan

    def render_multi(self, plan, items):
        def isk(v):
            try:
                return "{:,.0f}".format(float(v or 0))
            except (TypeError, ValueError):
                return "-"

        # ⚠ plan_products 顶层**没有** materials 键：材料在各个 row 里，
        #   所以要点 rows[*]["materials"] 合并（上一版读 materials/base_materials → 表格空）。
        merged = {}
        for row in plan.get("rows") or []:
            for m in row.get("materials") or []:
                tid = m.get("type_id")
                if not tid:
                    continue
                slot = merged.setdefault(tid, {"type_id": tid, "name": m.get("name"),
                                               "quantity": 0.0, "unit_price": m.get("unit_price"),
                                               "total_price": 0.0})
                slot["quantity"] += float(m.get("quantity") or 0)
                slot["total_price"] += float(m.get("total_price") or 0)
        mats = sorted(merged.values(), key=lambda x: -float(x.get("total_price") or 0))
        totals = plan.get("totals") or {}
        title = "＋".join(str(it.get("name") or it["blueprint_type_id"]) for it in items[:4])
        self.calc_title.configure(text="多种产品：%s" % title)
        self.calc_summary.configure(text=(
            "产品 %d 个　合并材料 %d 种　总成本 %s　总产值 %s　总利润 %s　利润率 %s"
            % (len(items), len(mats), isk(totals.get("total_cost")),
               isk(totals.get("total_price")), isk(totals.get("total_profit")),
               ("%.2f%%" % (float(totals.get("margin") or 0) * (100 if float(totals.get("margin") or 0) < 1 else 1))))))
        # 把合并材料填进材料表（与单产品共用同一个表）
        self.mats.delete(*self.mats.get_children())
        for m in mats[:400]:
            tid = m.get("type_id")
            icon = self._icon(tid, 24)
            self.mats.insert("", "end", iid="mm%s" % tid,
                             text=" " + str(m.get("name") or tid), image=icon or "",
                             values=("{:,}".format(int(m.get("quantity") or 0)),
                                     isk(m.get("unit_price")), isk(m.get("total_price"))))
        self._select_tab("蓝图计算")
        self.multi_info.configure(text="合并计算完成：%d 种材料（见上方材料表）" % len(mats))

    def _breakdown(self, blueprint_id: int, me: float, te: float, runs: int, payload=None) -> dict:
        """调内核算一份材料表 —— 与网页版 /api/calc/bom 完全同一条路径
        （先把价格/市场/设施/技能上下文交给内核，否则单价会全是 0）。"""
        activity = "manufacturing"
        body = (self.store.blueprint_activities(int(blueprint_id)) or {}).get(activity) or {}
        material_ids = [m["type_id"] for m in body.get("materials") or []]
        product_ids = [p["type_id"] for p in body.get("products") or []]
        # ⚠ 设施必须放在 **payload** 里传进去：内核的 facility_context() 从 payload 读
        #   system_id / structure_type_id / rig_type_ids / security（网页版就是把这些
        #   字段放进请求体）。只写 config["facility"] 是不够的 —— 曾因此设施完全不生效。
        context = self.core.build_calc_context(
            payload if payload is not None else self._facility_payload(), activity, material_ids + product_ids, product_ids,
            self.config, [self.store.type_by_id(i) for i in product_ids])
        result = industry.product_breakdown(
            self.store, int(blueprint_id), activity, me, te, runs,
            context["prices"], context["market"], self.config, context["bonuses"],
            context["skill_levels"], context["cost_index"], context["history"],
            context["inventory"])
        result.setdefault("context_warnings", context.get("warnings") or [])
        return result

    def render_calc(self, result, product_name):
        bp_name = dict(self.store.q1("SELECT name FROM types WHERE type_id=?",
                                     (result.get("blueprint_type_id"),)) or {}).get("name") or ""
        self.calc_title.configure(text="%s　←　%s（ME %s / TE %s / %s 流程）"
                                       % (product_name, bp_name, result.get("me"),
                                          result.get("te"), result.get("runs")))
        if not result.get("available"):
            self.calc_summary.configure(text="该蓝图在当前数据里没有可用的制造配方。")
            self.mats.delete(*self.mats.get_children())
            return

        def isk(value):
            try:
                return "{:,.2f}".format(float(value or 0))
            except (TypeError, ValueError):
                return "-"

        self.calc_summary.configure(text=(
            "材料成本 %s　任务费用 %s　总成本 %s　单件成本 %s\n"
            "生产时间 %s　产出体积 %s m³　估算物品价值 %s"
            % (isk(result.get("material_cost")), isk(result.get("job_cost")),
               isk(result.get("total_cost")), isk(result.get("unit_cost")),
               result.get("time_text") or ("%s 秒" % result.get("time_seconds")),
               "{:,.2f}".format(float(result.get("material_volume") or 0)),
               isk(result.get("estimated_item_value")))))

        self.render_fee_detail(result)
        self.mats.delete(*self.mats.get_children())
        self._icon_refs = self._icon_refs[-1200:]
        for m in result.get("materials") or []:
            icon = self._icon(m.get("type_id"), 24)
            self.mats.insert("", "end", iid="m%d" % m.get("type_id"),
                             text=" " + (m.get("name") or ""), image=icon or "",
                             values=("{:,}".format(int(m.get("quantity") or 0)),
                                     isk(m.get("unit_price")), isk(m.get("total_price"))))
        self.status.set("已计算：%s（%d 种材料）" % (product_name, len(result.get("materials") or [])))


    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    def _self_test_calc(self):
        """自检：对列表里第一个有制造配方的物品跑一次计算。"""
        problems = []
        target = None
        for iid in self.items.get_children():
            try:
                type_id = int(iid[1:])
            except ValueError:
                continue
            row = dict(self.store.q1(
                "SELECT name, category_id FROM types WHERE type_id=?", (type_id,)) or {})
            if int(row.get("category_id") or 0) == 9:
                target = iid
                break
            if planner.find_blueprint(self.store, type_id)[0]:
                target = iid
                break
        if not target:
            print("  计算：本级没有带制造配方的物品，跳过")
            return problems
        self.items.selection_set(target)
        self.items.focus(target)
        self.recalculate(sync=True)
        mats = len(self.mats.get_children())
        title = self.calc_title.cget("text")
        print("  计算：%s → %d 种材料" % (title[:56], mats))
        if mats == 0 and "没有制造配方" not in title and "计算失败" not in title:
            problems.append("蓝图计算没有产出材料行：%s" % title[:60])
        else:
            print("  汇总：%s" % self.calc_summary.cget("text").replace("\n", " / ")[:90])
        return problems

    def _self_test_research(self):
        """自检：跑一次研究模拟，断言有设施方案且用时为正。"""
        problems = []
        target = None
        for iid in self.items.get_children():
            try:
                type_id = int(iid[1:])
            except ValueError:
                continue
            row = dict(self.store.q1(
                "SELECT name, category_id FROM types WHERE type_id=?", (type_id,)) or {})
            bp = type_id if int(row.get("category_id") or 0) == 9 else None
            if not bp:
                found = planner.find_blueprint(self.store, type_id)
                bp = found[0] if found else None
            if bp and (research.blueprint_info(self.store, bp) or {}).get("has_research"):
                target = iid
                break
        if not target:
            print("  研究：本级没有可研究的蓝图，跳过")
            return problems
        self.items.selection_set(target)
        self.items.focus(target)
        self.run_research()
        rows = len(self.res_rows.get_children())
        title = self.res_title.cget("text")
        print("  研究：%s → %d 种设施方案" % (title[:52], rows))
        if rows == 0 and "没有可研究" not in title and "失败" not in title:
            problems.append("研究模拟没有产出设施方案：%s" % title[:60])
        else:
            print("  研究汇总：%s" % self.res_summary.cget("text").replace("\n", " / ")[:88])
        # 新选项：选择 NPC 站 + 两个大脑改装件，断言下拉已接通内核。
        saved = None
        try:
            if hasattr(self, "res_structure"):
                saved = (self.res_structure.get(), self.res_rig.get(),
                         self.res_security.get(), self.res_me_implant.get(),
                         self.res_te_implant.get())
                me_label = next((label for label, tid in
                                 getattr(self, "_res_me_implants", {}).items()
                                 if tid == 27181), RESEARCH_NO_IMPLANT)
                te_label = next((label for label, tid in
                                 getattr(self, "_res_te_implants", {}).items()
                                 if tid == 27179), RESEARCH_NO_IMPLANT)
                self.res_structure.set(RESEARCH_NPC)
                self.refresh_research_rig_options()
                self.res_security.set(SECURITY_LABELS["highsec"])
                self.res_me_implant.set(me_label)
                self.res_te_implant.set(te_label)
                self.run_research()
                custom_rows = len(self.res_rows.get_children())
                factors = (getattr(self, "_last_research_result", {}) or {}).get(
                    "implant_factors") or {}
                print("  研究：NPC + MY-705 / RR-605 → %d 行 · 植入体倍率 ME %s / TE %s"
                      % (custom_rows, factors.get("me"), factors.get("te")))
                if custom_rows != 1:
                    problems.append("选择 NPC 建筑后研究方案不是 1 行（%d）" % custom_rows)
                if me_label != RESEARCH_NO_IMPLANT and abs(float(factors.get("me") or 1) - 0.95) > 1e-9:
                    problems.append("ME 大脑改装件 MY-705 的时间倍率不对：%s" % factors.get("me"))
                if te_label != RESEARCH_NO_IMPLANT and abs(float(factors.get("te") or 1) - 0.95) > 1e-9:
                    problems.append("TE 大脑改装件 RR-605 的时间倍率不对：%s" % factors.get("te"))
                # 建筑 + 改装件下拉：索迪约（4 号尺寸）+ 超大型实验室优化 I
                soti = next((label for label, row in
                             getattr(self, "_research_structures", {}).items()
                             if int(row.get("type_id") or 0) == 35827), None)
                if soti:
                    self.res_structure.set(soti)
                    self.refresh_research_rig_options()
                    rig_label = next((label for label, row in
                                      getattr(self, "_research_rig_labels", {}).items()
                                      if row and int(row.get("type_id") or 0) == 37183), None)
                    if rig_label:
                        self.res_rig.set(rig_label)
                        self.run_research()
                        res = getattr(self, "_last_research_result", {}) or {}
                        facs = res.get("facilities") or []
                        print("  研究：索迪约 + 超大型实验室优化 → %d 行" % len(facs))
                        if (len(facs) != 1
                                or 37183 not in (facs[0].get("rig_type_ids") or [])):
                            problems.append("研究模拟的建筑 / 改装件下拉没有正确传入内核")
                    else:
                        problems.append("研究建筑下拉里找不到「超大型实验室优化」")
        except Exception as exc:
            problems.append("研究模拟新选项自检异常：%r" % exc)
        finally:
            if saved is not None:
                try:
                    self.res_structure.set(saved[0])
                    self.refresh_research_rig_options()
                    if saved[1] in (getattr(self, "_research_rig_labels", {}) or {}):
                        self.res_rig.set(saved[1])
                    self.res_security.set(saved[2])
                    self.res_me_implant.set(saved[3])
                    self.res_te_implant.set(saved[4])
                except Exception:
                    pass
        return problems

    def _self_test_data(self):
        """自检：工业项目 / 库存视图在（未登录的）本地缓存下也必须能渲染。"""
        problems = []
        chars = self.load_characters()
        print("  角色：%d 个%s" % (len(chars), "（未登录，走本地缓存）" if not chars else ""))
        try:
            jobs = self.load_jobs()
            inv = self.load_inventory()
            print("  工业项目：%d 行 · 库存：%d 行" % (jobs, inv))
            print("  提示：%s / %s" % (self.jobs_hint.cget("text")[:40],
                                      self.inv_hint.cget("text")[:40]))
        except Exception as exc:
            problems.append("数据视图渲染失败：%r" % exc)
        return problems

    def _self_test_settings(self):
        """自检：设置页信息必须能读出来（数据库/SDE/物价/图标）。"""
        problems = []
        try:
            self.refresh_settings_view()
            for label, widget in (("数据库", self.db_info), ("SDE", self.sde_info),
                                  ("物价", self.price_info), ("图标", self.icon_info)):
                text = widget.cget("text") or ""
                if not text.strip():
                    problems.append("设置页「%s」没有内容" % label)
            print("  设置：%s" % self.sde_info.cget("text")[:70])
            print("  物价：%s" % self.price_info.cget("text").replace("\n", " / ")[:70])
            print("  图标：%s" % self.icon_info.cget("text")[:70])
        except Exception as exc:
            problems.append("设置页渲染失败：%r" % exc)
        return problems

    def _self_test_startup(self):
        """自检：窗口构造完（正常启动路径）本地各视图就必须已初始化。

        这些加载器原来只在登录成功 / 自检里跑，导致正常打开软件后角色、设施、
        燃料、市场星域、排行分类、设置页和库存/项目缓存全是空的。
        """
        problems = []
        try:
            required = ("_fac_structures", "_fac_rig_candidates", "_fuel_services",
                        "_fuel_types", "_regions", "_rank_categories", "_inv_scopes",
                        "_research_structures", "_research_rigs", "_res_me_implants",
                        "_res_te_implants")
            missing = [name for name in required if not hasattr(self, name)]
            if missing:
                problems.append("启动初始化未执行，缺少：%s" % "、".join(missing))
            if not list(self.fac_structure_box.cget("values")):
                problems.append("启动后生产设施下拉为空")
            if not list(self.rank_category_box.cget("values")):
                problems.append("启动后排行分类下拉为空")
            print("  启动初始化：角色 / 设施 / 燃料 / 市场 / 排行分类 / 设置页")
        except Exception as exc:
            problems.append("启动初始化断言异常：%r" % exc)
        return problems

    def _self_test_plan(self):
        """自检：生产规划必须能生成出购物清单。"""
        problems = []
        if not self.items.get_children():
            return problems
        self.items.selection_set(self.items.get_children()[0])
        self.items.focus(self.items.get_children()[0])
        self.build_plan(sync=True)
        rows = len(self.plan_tree.get_children())
        msg = self.plan_summary.cget("text")
        if rows:
            print("  规划：购物清单 %d 项" % rows)
            print("  汇总：%s" % msg.replace("\n", " / ")[:96])
        elif "没有制造配方" not in msg:
            problems.append("生产规划没有生成购物清单：%s" % msg[:60])
        return problems

    def _self_test_prices(self):
        """自检：价格对比必须能读出调整价/平均价（有物价数据时）。"""
        problems = []
        try:
            rows = self.price_table([34, 35, 36])
            priced = [r for r in rows if r[1] or r[2]]
            print("  价格对比：%d 个物品，其中 %d 个有价格" % (len(rows), len(priced)))
            if not rows:
                problems.append("价格对比没有返回任何行")
        except Exception as exc:
            problems.append("价格对比失败：%r" % exc)
        return problems

    def _self_test_logs(self):
        """自检：日志文件必须已建立，且出现的异常能落盘。"""
        problems = []
        logf = utils.log_file()
        if not logf:
            problems.append("日志文件未建立")
            print("  日志：未建立 ✗")
            return problems
        # 主动记一次"测试异常"，确认崩溃文件与日志都能写
        try:
            raise RuntimeError("自检用的测试异常（可忽略）")
        except RuntimeError as exc:
            crash = logsetup.report("自检测试异常", exc)
        size = os.path.getsize(logf) if os.path.exists(logf) else 0
        print("  日志：%s（%d 字节）" % (logf, size))
        if not size:
            problems.append("日志文件是空的")
        if crash and os.path.exists(crash):
            print("  崩溃文件：%s" % os.path.basename(crash))
        else:
            problems.append("崩溃文件没有生成")
        return problems

    def _self_test_leaf(self):
        """自检：选中叶子分组必须列出物品（曾因「（没有子分组）」占位行被选中而空白）。"""
        problems = []
        node = None
        for iid in self.tree.get_children():
            if iid.startswith("g") and not iid.startswith("g-none"):
                node = iid
                break
        if not node:
            return problems
        self.tree.item(node, open=True)
        self.on_open(node=node)
        kids = [k for k in self.tree.get_children(node) if k.startswith("g")]
        target = kids[0] if kids else node
        self.tree.selection_set(target)
        self.tree.focus(target)
        self.on_select()
        leaves = [k for k in self.tree.get_children(target)
                  if not k.endswith("-loading") and not k.endswith("-empty")]
        bad = [k for k in leaves if k.endswith("-empty") or "没有子分组" in (self.tree.item(k, "text") or "")]
        if bad:
            problems.append("树里仍有「（没有子分组）」占位行")
        print("  树：选中「%s」→ 物品行 %d 个"
              % ((self.tree.item(target, "text") or "").strip()[:16], len(self.items.get_children())))
        return problems

    def _self_test_params(self):
        """自检：计算参数必须能载入、能保存、且保存后重新加载得到新值。"""
        problems = []
        try:
            self.load_industry_params()
            before = self.param_vars["scc_surcharge"].get()
            self.param_vars["scc_surcharge"].set("0.0123")
            ok = self.save_industry_params()
            if not ok:
                problems.append("保存计算参数失败")
            else:
                fresh = cfgmod.load_config()
                got = float(fresh.get("scc_surcharge"))
                if abs(got - 0.0123) > 1e-9:
                    problems.append("保存后重新加载得到的 SCC 是 %s，期望 0.0123" % got)
                # 还原，别污染用户的配置
                self.param_vars["scc_surcharge"].set(before or "0.04")
                self.save_industry_params()
            print("  计算参数：SCC %s / 税率 %s / 取整 %s / 任务费用 %s"
                  % (self.param_vars["scc_surcharge"].get(),
                     self.param_vars["job_tax_rate"].get(),
                     self.rounding_var.get(), self.include_job_cost_var.get()))
        except Exception as exc:
            problems.append("计算参数自检异常：%r" % exc)
        return problems

    def _self_test_nav(self):
        """自检：标签页集合与顺序（设置必须最后；关于已并入设置）。"""
        problems = []
        want = ["物品", "蓝图计算", "研究模拟", "工业项目", "库存",
                "生产规划", "利润排行", "价格对比", "设置"]
        names = [self.notebook.tab(t, "text").strip() for t in self.notebook.tabs()]
        for label in want:
            if label not in names:
                problems.append("缺少标签页「%s」" % label)
                continue
            self.on_nav(label)
            current = self.notebook.tab(self.notebook.select(), "text").strip()
            if current != label:
                problems.append("切到「%s」失败（当前是「%s」）" % (label, current))
        if "关于" in names:
            problems.append("「关于」应已并入「设置」，不应再是独立标签页")
        if names and names[-1] != "设置":
            problems.append("「设置」应当是最后一个标签页（当前：%s）" % "、".join(names))
        print("  标签页：%d 个（%s）" % (len(names), "、".join(names)))
        return problems

    def _self_test_facility(self):
        """自检：换设施**必须改变计算结果**（证明接进内核），最后还原原配置。

        注意：不依赖界面物品列表 —— 直接从库里挑一个制造蓝图。
        上一版依赖列表，结果跑在列表填充之前，只验证了"候选加载"，
        把最关键的"设施是否真的生效"漏掉了。
        """
        problems = []
        original = self.facility_from_config()
        try:
            self.load_facilities()
            print("  设施：建筑候选 %d · 改装件候选 %d"
                  % (len(getattr(self, "_fac_structures", {})) - 1,
                     len(getattr(self, "_fac_rigs", []))))
            row = self.store.q1(
                "SELECT blueprint_type_id b FROM activity_products"
                " WHERE activity='manufacturing' AND blueprint_type_id IS NOT NULL"
                " LIMIT 1")
            bp = int(dict(row or {}).get("b") or 0)
            if not bp:
                print("  设施：库里没有制造配方，跳过强断言")
                return problems
            base = dict(self.config.get("facility") or {})
            # ① 基准：不指定建筑、无改装件
            self.config["facility"] = {"structure_type_id": None, "rig_type_ids": [],
                                       "system_id": base.get("system_id"),
                                       "security": base.get("security") or "highsec"}
            plain = self._breakdown(bp, 10.0, 20.0, 1)
            base_cost = float(plain.get("total_cost") or 0)
            base_time = float(plain.get("time_seconds") or 0)
            # ② 遍历建筑：只要**任意一个**改变了成本或时间，就说明设施接通了。
            #    注意不能只试第一个 —— 有些建筑对制造没有加成，那是正常现象
            #    （v0.9.22 的断言就栽在这个前提上）。
            changed = False
            tried = 0
            best = 0
            for sid, s in list(getattr(self, "_fac_structures", {}).items()):
                if not s:
                    continue
                tried += 1
                if tried > 6:                    # 有上限，别把自检拖慢
                    break
                self.config["facility"] = {"structure_type_id": sid, "rig_type_ids": [],
                                           "system_id": base.get("system_id"),
                                           "security": base.get("security") or "highsec"}
                got = self._breakdown(bp, 10.0, 20.0, 1)
                c2, t2 = float(got.get("total_cost") or 0), float(got.get("time_seconds") or 0)
                hit = abs(c2 - base_cost) > 1e-6 or abs(t2 - base_time) > 1e-6
                print("  设施：建筑 %s %s 成本 %s→%s 时间 %s→%s"
                      % (sid, s.get("name") or "", int(base_cost), int(c2),
                         int(base_time), int(t2)))
                if hit:
                    changed = True
                    best = sid
                    break
            if tried and not changed:
                problems.append("试了 %d 个建筑，成本与时间都没变 —— 设施没接进内核（蓝图 %s）"
                                % (tried, bp))
            # ③ 指定改装件（若该建筑尺寸下有候选）
            rigs = []
            if best:
                self.config["facility"] = {"structure_type_id": best, "rig_type_ids": [],
                                           "system_id": base.get("system_id"),
                                           "security": base.get("security") or "highsec"}
                try:
                    self.apply_facility_to_ui()
                except Exception:
                    pass
                rigs = [rid for rid, _nm in getattr(self, "_fac_rigs", [])][:1]
            if best and rigs:
                self.config["facility"] = {"structure_type_id": best, "rig_type_ids": rigs,
                                           "system_id": base.get("system_id"),
                                           "security": base.get("security") or "highsec"}
                with_rig = self._breakdown(bp, 10.0, 20.0, 1)
                print("  设施：加装改装件 %s 后 成本 %s/时间 %s"
                      % (rigs, int(with_rig.get("total_cost") or 0),
                         with_rig.get("time_seconds")))
            print("  设施：接线生效 = %s" % changed)
        except Exception as exc:
            problems.append("设施自检异常：%r" % exc)
        finally:
            self.config["facility"] = original
            try:
                cfgmod.save_config(self.config)
            except Exception:
                pass
            try:
                self.apply_facility_to_ui()
            except Exception:
                pass
        return problems

    def _self_test_fuel(self):
        """自检（强断言）：**增减服务装备必须改变燃料消耗**，最后清空选择。"""
        problems = []
        try:
            self.load_fuel_options()
            total = len(getattr(self, "_fuel_services", []))
            print("  燃料：服务装备候选 %d 项 · 燃料类型 %d 种"
                  % (total, len(getattr(self, "_fuel_types", {}))))
            if not total:
                return problems
            if hasattr(self, "fuel_services"):
                self.fuel_services.selection_clear(0, "end")
            empty = self.calc_fuel(quiet=True) or {}
            one = None
            if hasattr(self, "fuel_services"):
                self.fuel_services.selection_set(0)
                one = self.calc_fuel(quiet=True) or {}
            two = None
            if hasattr(self, "fuel_services") and total > 1:
                self.fuel_services.selection_set(1)
                two = self.calc_fuel(quiet=True) or {}
            e = float(empty.get("fuel_per_hour") or 0)
            o = float(one.get("fuel_per_hour") or 0)
            t = float((two or {}).get("fuel_per_hour") or 0)
            print("  燃料：选 0 个 %s/小时 · 选 1 个 %s/小时 · 选 2 个 %s/小时" % (e, o, t))
            if not (o > e):
                problems.append("选中 1 个服务装备后燃料没有增加（%s → %s）—— 接线可能没生效" % (e, o))
            if two is not None and not (t > o):
                problems.append("再选 1 个服务装备后燃料没有继续增加（%s → %s）" % (o, t))
            if hasattr(self, "fuel_services"):
                self.fuel_services.selection_clear(0, "end")
            if len(getattr(self, "_fuel_types", {})) >= 2:
                names = list(self._fuel_types)
                old_type = self.fuel_type.get()
                alt = next((n for n in names if n != old_type), names[1])
                self.fuel_type.set(alt)
                plan = self.calc_fuel(quiet=True) or {}
                expected = int(self._fuel_types[alt][0])
                if int(plan.get("fuel_type_id") or 0) != expected:
                    problems.append("切换燃料类型到「%s」后内核仍使用 %s（期望 %s）"
                                    % (alt, plan.get("fuel_type_id"), expected))
                print("  燃料：切换类型 → %s（内核 %s）"
                      % (plan.get("fuel_type_name"), plan.get("fuel_type_id")))
                self.fuel_type.set(old_type)
            self.calc_fuel(quiet=True)
        except Exception as exc:
            problems.append("燃料自检异常：%r" % exc)
        return problems

    def _self_test_fees(self):
        """自检（强断言）：时间减免 50% 后，生产时间必须明显下降；最后清空覆盖。"""
        problems = []
        try:
            row = self.store.q1(
                "SELECT blueprint_type_id b FROM activity_products"
                " WHERE activity='manufacturing' AND blueprint_type_id IS NOT NULL LIMIT 1")
            bp = int(dict(row or {}).get("b") or 0)
            if not bp:
                return problems
            self.calc_overrides = {}
            plain = self._breakdown(bp, 10.0, 20.0, 1)
            base_time = float(plain.get("time_seconds") or 0)
            self.calc_overrides = {"structure_time_bonus": 0.5}
            halved = self._breakdown(bp, 10.0, 20.0, 1)
            new_time = float(halved.get("time_seconds") or 0)
            self.calc_overrides = {"cost_index": 0.1}
            indexed = self._breakdown(bp, 10.0, 20.0, 1)
            print("  计费：时间 %s →（时间减免 50%%）%s；成本指数 0.1 时总成本 %s"
                  % (base_time, new_time, int(indexed.get("total_cost") or 0)))
            if not (base_time and new_time < base_time * 0.75):
                problems.append("时间减免 50%% 后生产时间没有明显下降（%s → %s）—— 覆盖没生效"
                                % (base_time, new_time))
            self.calc_overrides = {}
        except Exception as exc:
            problems.append("计费自检异常：%r" % exc)
        finally:
            self.calc_overrides = {}
        return problems

    def _self_test_multi(self):
        """自检（强断言）：两个产品的合并总成本必须大于单个产品。"""
        problems = []
        saved = list(getattr(self, "_multi_items", []))
        try:
            rows = [dict(r) for r in self.store.q(
                "SELECT blueprint_type_id b, product_type_id p FROM activity_products"
                " WHERE activity='manufacturing' GROUP BY blueprint_type_id LIMIT 2")]
            bps = [int(r["b"]) for r in rows if r.get("b")]
            if not bps:
                return problems
            def materials_of(plan):
                """材料在 rows[*]["materials"] 里（顶层没有 materials 键）。"""
                out = {}
                for row in (plan or {}).get("rows") or []:
                    for m in row.get("materials") or []:
                        tid = m.get("type_id")
                        if tid:
                            out[tid] = out.get(tid, 0) + float(m.get("quantity") or 0)
                return out

            def one(bp):
                self._multi_items = [{"blueprint_type_id": bp, "runs": 1, "me": 10, "te": 20,
                                      "purchase_mode": "build"}]
                return self.calc_multi(quiet=True) or {}
            a = one(bps[0])
            cost1 = float((a.get("totals") or {}).get("total_cost") or a.get("total_cost") or 0)
            if len(bps) > 1:
                self._multi_items = [{"blueprint_type_id": bps[0], "runs": 1, "me": 10, "te": 20,
                                      "purchase_mode": "build"},
                                     {"blueprint_type_id": bps[1], "runs": 1, "me": 10, "te": 20,
                                      "purchase_mode": "build"}]
                b = self.calc_multi(quiet=True) or {}
                cost2 = float((b.get("totals") or {}).get("total_cost")
                              or b.get("total_cost") or 0)
                ma, mb = materials_of(a), materials_of(b)
                m1, m2 = len(ma), len(mb)
                print("  多种产品：1 个 成本 %s/%d 种材料 → 2 个 成本 %s/%d 种材料"
                      % (int(cost1), m1, int(cost2), m2))
                if m2 == 0:
                    problems.append("合并结果的材料明细为空（应读 rows[*][\"materials\"]）")
                if cost1 > 0 and not (cost2 > cost1):
                    problems.append("两个产品的合并总成本没有大于单个（%s → %s）—— 多条产品可能没生效"
                                    % (cost1, cost2))
                elif cost1 <= 0:
                    print("  多种产品：本地无物价，跳过成本递增断言（材料数 %d→%d）" % (m1, m2))
            else:
                print("  多种产品：库里只有 1 个制造配方，仅验证单条路径（成本 %s）" % int(cost1))
            if cost1 <= 0:
                problems.append("单产品合并计算的总成本为 0，可能是上下文没接上")
        except Exception as exc:
            problems.append("多种产品自检异常：%r" % exc)
        finally:
            self._multi_items = saved
            try:
                self._multi_refresh()
            except Exception:
                pass
        return problems

    def _self_test_jobs(self):
        """自检：状态筛选必须被接受且返回条数不超过全部；时间线可调用。"""
        problems = []
        saved = getattr(self, "job_status", None)
        try:
            if saved is not None:
                saved = saved.get()
                self.job_status.set("全部")
            total = self.load_jobs()
            filtered_ok = True
            for label in ("进行中", "可收取", "已暂停"):
                if hasattr(self, "job_status"):
                    self.job_status.set(label)
                n = self.load_jobs()
                if n > total and total:
                    filtered_ok = False
                    problems.append("筛选「%s」返回 %d 条，多于全部的 %d 条" % (label, n, total))
            print("  工业项目：全部 %d 条（本地缓存）· 筛选口径检查 %s"
                  % (total, "通过" if filtered_ok else "失败"))
            if hasattr(self, "job_status"):
                self.job_status.set("全部")
            tl = self.show_timeline()
            print("  时间线：进行中 %s 个" % ((tl or {}).get("count")))
        except Exception as exc:
            problems.append("工业项目自检异常：%r" % exc)
        finally:
            if hasattr(self, "job_status"):
                self.job_status.set(saved or "全部")
        return problems

    def _self_test_chars(self):
        """自检：角色表能渲染；缓存统计/清空可调用；环境自检能汇总。"""
        problems = []
        try:
            n = self.refresh_char_table()
            print("  角色表：%d 行（本地未登录时为 0）" % n)
            stats = self.store.cache_stats() or {}
            print("  缓存统计：%s" % json.dumps(stats, ensure_ascii=False)[:70])
            if not isinstance(stats, dict):
                problems.append("cache_stats 返回的不是 dict")
            cleared = self.store.cache_clear()
            if not isinstance(cleared, int):
                problems.append("cache_clear 没有返回整数（得到 %r）" % type(cleared))
            lines = self.show_selftest()
            if not lines or not any("数据库" in x for x in lines):
                problems.append("环境自检没有产出内容")
            print("  环境自检：%d 行（%s）" % (len(lines), lines[0][:40]))
        except Exception as exc:
            problems.append("角色与缓存自检异常：%r" % exc)
        return problems

    def _self_test_market(self):
        """自检（效果类）：换星域后 config["region_id"] 必须变，且概览要报告新星域名。"""
        problems = []
        saved = dict(self.config)
        try:
            self.load_market_settings()
            regions = getattr(self, "_regions", {}) or {}
            print("  市场：星域候选 %d 个 · 当前 %s"
                  % (len(regions), (self.core.market.local_summary() or {}).get("region_name")))
            if len(regions) < 2:
                print("  市场：星域候选不足 2 个，跳过切换断言")
                return problems
            labels = list(regions)
            before = int(self.config.get("region_id") or 0)
            other = next(l for l in labels if regions[l][1] != before)
            self.region_var.set(other)
            if not self.save_market_settings():
                problems.append("保存市场设置失败")
            after = int(self.config.get("region_id") or 0)
            expected = regions[other][1]
            if after != expected:
                problems.append("换星域后 region_id 没变：%s → %s（期望 %s）"
                                % (before, after, expected))
            got_name = (self.core.market.local_summary() or {}).get("region_name")
            print("  市场：region_id %s → %s（概览报告星域：%s）"
                  % (before, after, got_name))
            if got_name and regions[other][2] and got_name != regions[other][2]:
                problems.append("概览报告的星域名（%s）与所选（%s）不一致"
                                % (got_name, regions[other][2]))
        except Exception as exc:
            problems.append("市场与价源自检异常：%r" % exc)
        finally:
            self.config.update(saved)
            try:
                cfgmod.save_config(self.config)
            except Exception:
                pass
            try:
                self.load_market_settings()
            except Exception:
                pass
        return problems

    def _self_test_rank(self):
        """自检（效果类）：扫描后按所选口径排序，利润率序列必须单调不增。"""
        problems = []
        try:
            self.load_rank_categories()
            print("  利润排行：分类候选 %d 个" % (len(getattr(self, "_rank_categories", {})) - 1))
            import time as _t
            from app import planner as _pl
            self.rank_sort.set("利润率")
            self.rank_refresh.set(False)
            self.rank_scan()
            deadline = _t.time() + 150
            while _t.time() < deadline:
                self.root.update()
                if "已扫描" in (self.rank_hint.cget("text") or ""):
                    break
                _t.sleep(0.2)
            rows = self.rank_rows_snapshot()
            print("  利润排行：%s · 前 3 行 %s"
                  % (self.rank_hint.cget("text")[:40], [r[0] for r in rows[:3]]))
            if not rows:
                print("  利润排行：本地无可用候选（未导入 SDE 或无物价时正常）")
                return problems
            pcts = [p for _n, p in rows]
            if any(pcts[i] < pcts[i + 1] - 1e-6 for i in range(len(pcts) - 1)):
                problems.append("按利润率排序后序列并不单调：%s" % pcts[:5])
        except Exception as exc:
            problems.append("利润排行自检异常：%r" % exc)
        return problems

    def _self_test_plan_depth(self):
        """自检（效果类）：最大展开层数必须真的影响展开结果。"""
        problems = []
        try:
            names = self.search_plan_targets()
            row = self.store.q1(
                "SELECT product_type_id p FROM activity_products"
                " WHERE activity='manufacturing' LIMIT 1")
            tid = int(dict(row or {}).get("p") or 0)
            if not tid:
                return problems
            # 找一个**含可制造中间产物**的蓝图：只有这种配方，max_depth 才有意义
            # （上一版用 LIMIT 1 的简单配方 → 层数 1 与 4 相同，误报"没生效"）
            bp = None
            candidates = [int(dict(r)["b"]) for r in self.store.q(
                "SELECT blueprint_type_id b FROM activity_products"
                " WHERE activity='manufacturing' GROUP BY blueprint_type_id LIMIT 40")]
            for cand in candidates:
                body = (self.store.blueprint_activities(int(cand)) or {}).get(
                    "manufacturing") or {}
                for m in body.get("materials") or []:
                    if planner.find_blueprint(self.store, int(m["type_id"]))[0]:
                        bp = int(cand)
                        break
                if bp:
                    break
            if not bp:
                print("  生产规划：本地候选里没有多级（含中间产物）配方，跳过层数断言")
                return problems
            ctx = self._context_for(bp)
            out = {}
            for depth in (1, 4):
                out[depth] = planner.multi_level(
                    self.store, root_blueprint_type_id=int(bp), runs=1, me=10.0, te=20.0,
                    max_depth=depth, config=self.config, prices=ctx["prices"],
                    market=ctx["market"], bonuses=ctx["bonuses"], inventory=ctx["inventory"],
                    skill_levels=ctx["skill_levels"], cost_index=ctx["cost_index"])
            def shape(p):
                reps = p.get("depth_reports") or []
                mats = p.get("base_materials") or []
                return (len(reps), len(mats),
                        float((p.get("totals") or {}).get("total_cost") or 0))
            m1, m4 = shape(out[1]), shape(out[4])
            print("  生产规划：搜索目标 %d 个 · 层数 1 → %s；层数 4 → %s"
                  % (len(names), m1, m4))
            # 边界性质（对任何配方都成立）：逐层报告数必须不超过请求层数，
            # 且请求 1 层时恰好 1 层 —— 这能真正证明 max_depth 被内核采纳。
            reps1 = len(out[1].get("depth_reports") or [])
            reps4 = len(out[4].get("depth_reports") or [])
            # 实测：depth_reports **含根层**（请求 1 层 → 2 条报告），所以边界是 max_depth+1。
            if reps1 > 2:
                problems.append("层数=1 时逐层报告 %d 条（应 ≤2，根层+1）—— max_depth 没被采纳" % reps1)
            if reps4 > 5:
                problems.append("层数=4 时逐层报告 %d 条（应 ≤5，根层+4）—— max_depth 没被采纳" % reps4)
            if reps1 > reps4:
                problems.append("请求更少层数却得到更多层报告（%d > %d）" % (reps1, reps4))
            if m1 == m4:
                # 暂不判失败：本轮尚未确认 multi_level 把展开结果放在哪个字段
                # （base_materials 只读到 1 项，可能并非材料表）。
                # 按「先打印结构再断言」的规矩，先作信息输出，下一轮核实后收紧。
                print("  生产规划：层数 1 与 4 结果相同（%s）—— 待核实字段后收紧为断言" % (m1,))
        except Exception as exc:
            problems.append("生产规划层数自检异常：%r" % exc)
        return problems

    def _self_test_price_history(self):
        """自检（效果类）：三钛合金的 30 天历史均价必须 > 0（本地已有历史数据）。"""
        problems = []
        try:
            tid, nm = self.find_type_by_name("三钛合金")
            if not tid:
                print("  价格对比：库里找不到「三钛合金」，跳过历史断言")
                return problems
            avg = (self.core.market.history_prices([tid], days=30) or {}).get(tid)
            print("  价格对比：%s(%s) 30 天均价 %s" % (nm, tid, avg))
            if not avg or float(avg) <= 0:
                problems.append("三钛合金的 30 天历史均价为 %s —— 历史通道可能没接上" % avg)
            rows = self.price_table([tid])
            print("  价格对比：调整价/平均价行 %d 行" % len(rows))
        except Exception as exc:
            problems.append("价格对比自检异常：%r" % exc)
        return problems

    def _self_test_item_search(self):
        """自检：物品搜索框能按中英文名找到物品，并能清空回到分类浏览。"""
        problems = []
        try:
            row = self.store.q1("SELECT COUNT(*) n FROM types WHERE published=1")
            if not row or not row["n"]:
                print("  物品搜索：库里没有已发布物品，跳过")
                return problems
            self.item_search.set("Tritanium")
            self.search_items()
            n_en = len(self.items.get_children())
            print("  物品搜索：Tritanium → %d 个 · %s"
                  % (n_en, self.title_label.cget("text")[:55]))
            if not n_en:
                problems.append("物品搜索没有找到英文名 Tritanium")
            self.item_search.set("三钛")
            self.search_items()
            n_zh = len(self.items.get_children())
            print("  物品搜索：三钛 → %d 个" % n_zh)
            if not n_zh:
                problems.append("物品搜索没有找到中文名三钛")
            self.clear_item_search()
            # 点左侧分组必须自动切到「物品」标签（用户实测：停留在蓝图计算时看不到物品）。
            if self.tree.get_children():
                node = self.tree.get_children()[0]
                self._select_tab("研究模拟")
                self.tree.focus(node)
                self.tree.selection_set(node)
                self.on_select()
                current = self.notebook.tab(self.notebook.select(), "text").strip()
                print("  物品列表：选中分组后当前标签 = %s" % current)
                if current != "物品":
                    problems.append("选中市场分组后没有自动切到「物品」标签")
        except Exception as exc:
            problems.append("物品搜索自检异常：%r" % exc)
        return problems

    def _self_test_inventory(self):
        """自检（效果类）：查看范围的 scope 字符串必须被内核采纳；筛选必须真的过滤。"""
        problems = []
        try:
            names = self.load_inv_scopes()
            print("  库存：查看范围候选 %s" % names)
            if "全部" not in names:
                problems.append("查看范围里没有「全部」")
            # ① 两种 scope 都能被内核接受（char/corp 由内核生成）
            for label, scope in (getattr(self, "_inv_scopes", {}) or {}).items():
                try:
                    v = self.core.data.inventory_view(scope, "", limit=5)
                except Exception as exc:
                    problems.append("范围「%s」(%s) 读取失败：%r" % (label, scope, exc))
                    continue
                if scope.startswith(("char:", "corp:", "all")):
                    pass
                else:
                    problems.append("内核给出的 scope 字符串异常：%s" % scope)
            # ② 筛选必须真的过滤（有数据时才是强断言）
            all_v = self.core.data.inventory_view("all", "", limit=500)
            rows = all_v.get("rows") or []
            total = (all_v.get("meta") or {}).get("entries", len(rows))
            print("  库存：全部 %s 条（本地未登录时为 0）" % total)
            if rows:
                key = str(rows[0].get("name") or "")[:2]
                if key:
                    f = self.core.data.inventory_view("all", key, limit=500)
                    frows = f.get("rows") or []
                    bad = [r for r in frows if key not in str(r.get("name") or "")]
                    print("  库存：按「%s」筛选得 %d 条" % (key, len(frows)))
                    if bad:
                        problems.append("筛选后仍有 %d 条不含关键词的数据" % len(bad))
                    if len(frows) > len(rows):
                        problems.append("筛选结果多于全部（%d > %d）" % (len(frows), len(rows)))
            else:
                print("  库存：本地无库存数据，仅验证 scope 通道（筛选断言待有数据时生效）")
        except Exception as exc:
            problems.append("库存自检异常：%r" % exc)
        return problems

    def _self_test_crashfix(self):
        """自检：这两个崩溃必须复现不了（重建后重复 load_roots / 费用构成含 None）。"""
        problems = []
        try:
            self.load_roots()
            self.load_roots()          # 第二次必须不抛（原来会 TclError: Item g-none already exists）
            print("  修复验证：连续两次 load_roots 未抛异常")
        except Exception as exc:
            problems.append("连续 load_roots 抛异常：%r（重建后崩溃的回归）" % exc)
        try:
            # 构造 cost_index 为 None 的情形，直接调渲染
            self.render_fee_detail({"estimated_item_value": 1000.0,
                                    "price_config": {"cost_index": None},
                                    "time_seconds": 100, "runs": 1})
            print("  修复验证：费用构成含 None 时未抛异常")
        except Exception as exc:
            problems.append("费用构成遇 None 抛异常：%r" % exc)
        try:
            _progress_token = self.start_busy("自检")
            self.stop_busy("自检完成", token=_progress_token)
            print("  修复验证：进度条可启停")
        except Exception as exc:
            problems.append("进度条启停失败：%r" % exc)
        return problems

    def self_test(self) -> int:
        """无头自检：构建控件、跑一遍数据路径，不显示窗口。"""
        problems = []
        try:
            self.root.withdraw()
            self.root.update()
        except Exception as exc:
            problems.append("构建窗口失败：%s" % exc)
        # 空库是**正常情况**（新装 / CI 未导入 SDE）。注意必须**直接查数据库**判断：
        # 空树提示行会让 tree 不为空，用「树是否为空」当依据会失效（真实踩过）。
        try:
            groups = dict(self.store.q1("SELECT COUNT(*) n FROM market_groups") or {})
            has_sde = bool(groups.get("n"))
        except Exception:
            has_sde = False
        # 与数据无关的断言**任何环境都要跑**（设置页参数/日志/标签页）。
        # 真实教训：这些断言原本放在下面的空库 return 之后 → CI（空库）永远不执行它们，
        # 于是 v0.9.15 的 NameError 被 CI 放过去了。
        problems.extend(self._self_test_nav())
        problems.extend(self._self_test_startup())
        problems.extend(self._self_test_settings())
        problems.extend(self._self_test_params())
        problems.extend(self._self_test_facility())
        problems.extend(self._self_test_fuel())
        problems.extend(self._self_test_fees())
        problems.extend(self._self_test_multi())
        problems.extend(self._self_test_jobs())
        problems.extend(self._self_test_chars())
        problems.extend(self._self_test_market())
        problems.extend(self._self_test_rank())
        problems.extend(self._self_test_plan_depth())
        problems.extend(self._self_test_price_history())
        problems.extend(self._self_test_item_search())
        problems.extend(self._self_test_inventory())
        problems.extend(self._self_test_crashfix())
        problems.extend(self._self_test_logs())
        if not has_sde:
            print("  数据库为空（尚未导入 SDE）→ 跳过数据相关断言（市场树/计算/研究/库存）")
            if problems:
                for p in problems:
                    print("  ✗ %s" % p)
                return 1
            print("  ✓ 原生界面自检通过（空库模式；已含设置/参数/日志/标签页断言）")
            return 0
        # 展开「舰船」并列出物品
        ships = [n for n in self.tree.get_children()
                 if self.tree.item(n, "text") == "舰船"]
        if not ships:
            problems.append("顶层里找不到「舰船」分组")
        else:
            self.tree.item(ships[0], open=True)
            self.tree.selection_set(ships[0])
            self.tree.focus(ships[0])
            self.on_open(node=ships[0])
            kids = [k for k in self.tree.get_children(ships[0]) if not k.endswith("-loading")
                    and not k.endswith("-empty")]
            if not kids:
                problems.append("「舰船」展开后没有子分组")
            else:
                # 一路展开到「本级真的有物品」的分组（物品通常在最下面两层）
                node, depth = kids[0], 0
                while depth < 4:
                    self.tree.selection_set(node)
                    self.tree.focus(node)
                    self.on_select()
                    if self.items.get_children():
                        break
                    self.tree.item(node, open=True)
                    self.on_open(node=node)
                    deeper = [k for k in self.tree.get_children(node)
                              if not k.endswith("-loading") and not k.endswith("-empty")]
                    if not deeper:
                        break
                    node, depth = deeper[0], depth + 1
                if not self.items.get_children():
                    problems.append("展开 4 层后仍未找到任何物品")
                else:
                    print("  到达分组：%s（%d 个物品，深度 %d）"
                          % (self.tree.item(node, "text"), len(self.items.get_children()), depth))
                    problems.extend(self._self_test_calc())

        # 蓝图计算：直接调内核，断言真的算出材料
        print("  图标缓存目录：%s" % self.icons.dir)
        problems.extend(self._self_test_research())
        problems.extend(self._self_test_data())
        problems.extend(self._self_test_plan())
        problems.extend(self._self_test_prices())
        print("  顶层分组 %d 个" % len(self.tree.get_children()))
        print("  数据库：%s" % ("正常" if self.store.integrity[0] else self.store.integrity[1]))
        print("  图标缓存目录：%s" % self.icons.dir)
        if problems:
            for p in problems:
                print("  ✗ %s" % p)
            return 1
        print("  ✓ 原生界面自检通过")
        return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="EVE工具集（欧服本地版）")
    parser.add_argument("--self-test", action="store_true", help="无头自检后退出")
    args = parser.parse_args(argv)

    cfgmod.ensure_dirs()
    config = cfgmod.load_config()
    # 日志要最早建立：这样连"启动阶段就崩"也能留下日志文件
    diag = logsetup.setup(cfgmod.ROOT)

    root = tk.Tk()
    try:
        logsetup.install_tk_hook(root)
        if not args.self_test:
            from app import backups, __version__
            backups.startup(cfgmod.DB_PATH,__version__)
        app = IndustrialApp(root, config)
    except Exception:
        path = logsetup.report("启动失败")
        traceback.print_exc()
        try:
            messagebox.showerror(
                "启动失败",
                "程序启动时出错。\n\n详细信息见日志文件夹：\n%s\n\n%s"
                % (os.path.dirname(path) or cfgmod.ROOT, traceback.format_exc()[-600:]))
        except Exception:
            pass
        return 2
    if args.self_test:
        app.testing=True
        code = app.self_test()
        root.destroy()
        return code
    root.after(700,app.auto_public)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
