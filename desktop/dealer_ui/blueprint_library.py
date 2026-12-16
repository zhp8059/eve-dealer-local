"""我的蓝图库：手动记录/ESI 导入蓝图 ME/TE，并供生产规划覆盖等级。"""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk, messagebox

from app import config as cfgmod
from app import utils

from .base import DealerWindow


class BlueprintLibraryWindow(DealerWindow):
    def __init__(self, parent, core, config: dict, initial_character_id=None):
        super().__init__(parent, core, config, "我的蓝图库 · EVE工具集",
                         initial_character_id=initial_character_id,
                         geometry="1220x800")
        self._search_rows = {}
        self._selected_type_id = None
        self._selected_source = "manual"
        self._build_ui()
        self._load_library()

    def _build_ui(self):
        self.add_status_bar(self)
        ttk.Label(
            self, foreground="#555", wraplength=1160, justify="left",
            text="我的蓝图库保存蓝图的 ME/TE/流程，不会随 ESI 缓存刷新而清空。"
                 "打开下方“生产规划优先使用蓝图库”后，主界面生成生产计划时会按蓝图"
                 "分别取 ME/TE；未记录的蓝图仍使用主界面的 ME/TE。"
        ).pack(anchor="w", padx=8, pady=(8, 2))
        self.use_var = tk.BooleanVar(
            value=bool(self.config.get("use_my_blueprints")))
        ttk.Checkbutton(
            self, text="生产规划优先使用我的蓝图库 ME/TE（未记录时回退主界面）",
            variable=self.use_var, command=self._toggle_use).pack(
            anchor="w", padx=8, pady=(2, 6))

        top = ttk.Frame(self, padding=(8, 2))
        top.pack(fill="x")
        ttk.Button(top,text="原图 / 拷贝与位置",command=lambda:self._main_window().go("instances")).pack(side="left",padx=4)
        ttk.Label(top, text="搜索蓝图").pack(side="left")
        self.query_var = tk.StringVar()
        self.query_entry = ttk.Entry(top, textvariable=self.query_var, width=34)
        self.query_entry.pack(side="left", padx=(4, 6))
        self.query_entry.bind("<Return>", lambda _e: self._search())
        ttk.Button(top, text="搜索", command=self._search).pack(side="left")
        ttk.Button(top, text="导入 ESI 蓝图（合并）",
                   command=lambda: self._import_esi(False)).pack(side="left", padx=(10, 0))
        ttk.Button(top, text="覆盖为 ESI 蓝图",
                   command=lambda: self._import_esi(True)).pack(side="left", padx=(4, 0))

        ttk.Label(self, text="搜索结果（蓝图）").pack(anchor="w", padx=8, pady=(2, 0))
        container, self.search_tree = self.make_tree(self, [
            ("type_id", "类型 ID", 90, "e"),
            ("name", "蓝图名称", 360, "w"),
            ("name_en", "英文名", 280, "w"),
        ], height=7)
        container.pack(fill="both", expand=True, padx=8, pady=(0, 2))
        self.search_tree.bind("<<TreeviewSelect>>", lambda _e: self._on_search_select())

        ttk.Label(self, text="我的蓝图库").pack(anchor="w", padx=8, pady=(4, 0))
        container, self.library_tree = self.make_tree(self, [
            ("type_id", "类型 ID", 80, "e"),
            ("name", "蓝图名称", 270, "w"),
            ("me", "ME", 50, "e"),
            ("te", "TE", 50, "e"),
            ("runs", "流程", 70, "e"),
            ("source", "来源", 80, "w"),
            ("note", "备注", 220, "w"),
            ("updated", "更新时间", 110, "w"),
        ], height=9)
        container.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        self.library_tree.bind("<<TreeviewSelect>>", lambda _e: self._on_library_select())

        form = ttk.LabelFrame(self, text="蓝图记录", padding=(6, 4))
        form.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Label(form, text="已选蓝图").pack(side="left")
        self.selected_var = tk.StringVar(value="（尚未选择）")
        ttk.Label(form, textvariable=self.selected_var, width=34, foreground="#444"
                  ).pack(side="left", padx=(4, 10))
        ttk.Label(form, text="ME").pack(side="left")
        self.me_var = tk.StringVar(value="0")
        ttk.Entry(form, textvariable=self.me_var, width=5).pack(side="left", padx=(2, 8))
        ttk.Label(form, text="TE").pack(side="left")
        self.te_var = tk.StringVar(value="0")
        ttk.Entry(form, textvariable=self.te_var, width=5).pack(side="left", padx=(2, 8))
        ttk.Label(form, text="流程").pack(side="left")
        self.runs_var = tk.StringVar(value="-1")
        ttk.Entry(form, textvariable=self.runs_var, width=7).pack(side="left", padx=(2, 8))
        ttk.Label(form, text="备注").pack(side="left")
        self.note_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.note_var, width=24).pack(side="left", padx=(2, 8))
        ttk.Button(form, text="保存 / 更新", command=self._save).pack(side="left")
        ttk.Button(form, text="删除", command=self._delete).pack(side="left", padx=(4, 0))
        ttk.Button(form, text="ME/TE 填入主界面",
                   command=self._apply_to_main).pack(side="left", padx=(4, 0))

    def _toggle_use(self):
        self.config["use_my_blueprints"] = bool(self.use_var.get())
        try:
            cfgmod.save_config(self.config)
            self.set_status("生产规划蓝图库开关已保存：%s"
                            % ("开启" if self.use_var.get() else "关闭"))
        except Exception as exc:
            self.set_status("写盘失败（本次运行内生效）：%s" % str(exc)[:80])

    def _search(self):
        query = self.query_var.get().strip()
        self.search_tree.delete(*self.search_tree.get_children())
        self._search_rows = {}
        if not query:
            self.set_status("请输入蓝图名称或类型 ID。")
            return
        rows = []
        try:
            rows = self.store.search_types(query, limit=100)
            if query.isdigit():
                row = self.store.type_by_id(int(query))
                if row and all(utils.as_int(r.get("type_id")) != int(query) for r in rows):
                    rows.append(row)
        except Exception as exc:
            self.set_status("搜索蓝图失败：%s" % str(exc)[:100])
            return
        rows = [row for row in rows if utils.as_int(row.get("category_id")) == 9]
        for idx, row in enumerate(rows):
            iid = "s%d" % idx
            tid = utils.as_int(row.get("type_id"))
            self._search_rows[iid] = tid
            self.search_tree.insert("", "end", iid=iid, values=(
                tid, row.get("name") or "", row.get("name_en") or ""))
        self.set_status("找到 %d 个蓝图。" % len(rows))
        if rows:
            self.search_tree.selection_set("s0")
            self.search_tree.focus("s0")
            self._on_search_select()

    def _on_search_select(self):
        selected = self.search_tree.selection()
        if not selected:
            return
        tid = self._search_rows.get(selected[0])
        if not tid:
            return
        self._selected_type_id = tid
        self._selected_source = "manual"
        existing = self.store.my_blueprint(tid) or {}
        row = self.store.type_by_id(tid) or {}
        self.selected_var.set("%s (%s)" % (row.get("name") or tid, tid))
        self.me_var.set(str(existing.get("material_efficiency", 0)))
        self.te_var.set(str(existing.get("time_efficiency", 0)))
        self.runs_var.set(str(existing.get("runs", -1)))
        self.note_var.set(existing.get("note") or "")
        if existing:
            self._selected_source = existing.get("source") or "manual"

    def _on_library_select(self):
        selected = self.library_tree.selection()
        if not selected:
            return
        tid = utils.as_int(selected[0])
        self._selected_type_id = tid
        row = self.store.my_blueprint(tid) or {}
        name = (self.store.type_by_id(tid) or {}).get("name") or ("类型 %s" % tid)
        self.selected_var.set("%s (%s)" % (name, tid))
        self.me_var.set(str(row.get("material_efficiency", 0)))
        self.te_var.set(str(row.get("time_efficiency", 0)))
        self.runs_var.set(str(row.get("runs", -1)))
        self.note_var.set(row.get("note") or "")
        self._selected_source = row.get("source") or "manual"

    def _save(self):
        tid = self._selected_type_id
        if not tid:
            messagebox.showwarning("未选择蓝图", "请先搜索并选择一个蓝图，或在蓝图库中选择一行。",
                                   parent=self)
            return
        try:
            me = max(0, min(10, int(float(self.me_var.get() or 0))))
            te = max(0, min(20, int(float(self.te_var.get() or 0))))
            runs = int(float(self.runs_var.get() or -1))
        except ValueError:
            messagebox.showwarning("数值无效", "ME/TE/流程需要是整数。", parent=self)
            return
        if runs == 0 or runs < -1:
            messagebox.showwarning("流程无效", "BPO 流程填 -1；BPC 填大于 0 的流程数。",
                                   parent=self)
            return
        self.store.upsert_my_blueprint(
            tid, me, te, runs, self._selected_source or "manual", self.note_var.get())
        self._load_library()
        self.set_status("已保存蓝图 %s：ME%s / TE%s / 流程 %s" % (tid, me, te, runs))

    def _delete(self):
        selected = self.library_tree.selection()
        if not selected:
            self.set_status("请先在“我的蓝图库”表格中选择一行。")
            return
        tid = utils.as_int(selected[0])
        if not messagebox.askyesno(
                "删除蓝图", "从我的蓝图库删除蓝图 %s？\n（不会删除 ESI 缓存或 SDE）" % tid,
                parent=self):
            return
        self.store.delete_my_blueprint(tid)
        self._load_library()
        self.set_status("已删除蓝图 %s" % tid)

    def _apply_to_main(self):
        tid = self._selected_type_id
        if not tid:
            self.set_status("请先选择一个蓝图。")
            return
        row = self.store.my_blueprint(tid)
        if not row:
            self.set_status("这个蓝图还没有保存到我的蓝图库。")
            return
        main = getattr(self.core, "_main_window", None)
        if main is None or not hasattr(main, "me_var") or not hasattr(main, "te_var"):
            messagebox.showinfo("主界面未就绪", "无法写入主界面的制造 ME/TE。", parent=self)
            return
        try:
            main.me_var.set(str(row["material_efficiency"]))
            main.te_var.set(str(row["time_efficiency"]))
            self.set_status("已把 ME%s / TE%s 填入主界面制造参数。"
                            % (row["material_efficiency"], row["time_efficiency"]))
        except Exception as exc:
            messagebox.showerror("写入失败", str(exc), parent=self)

    def _import_esi(self, overwrite: bool):
        if overwrite and not messagebox.askyesno(
                "覆盖蓝图库",
                "会用 ESI 蓝图缓存中的最佳 ME/TE 覆盖同蓝图的手动记录。继续？",
                parent=self):
            return
        result = self.store.import_my_blueprints_from_esi(overwrite=overwrite)
        self._load_library()
        self.set_status("ESI 导入完成：新增/更新 %s，跳过已有 %s。"
                        % (result.get("imported"), result.get("skipped")))

    def _load_library(self):
        self.library_tree.delete(*self.library_tree.get_children())
        rows = self.store.my_blueprints()
        names = self.store.type_names(
            [row["blueprint_type_id"] for row in rows])
        for row in rows:
            tid = utils.as_int(row.get("blueprint_type_id"))
            updated = row.get("updated_at")
            self.library_tree.insert("", "end", iid=str(tid), values=(
                tid, names.get(tid) or ("类型 %s" % tid),
                row.get("material_efficiency", 0),
                row.get("time_efficiency", 0),
                row.get("runs", -1),
                row.get("source") or "manual",
                row.get("note") or "",
                time.strftime("%m-%d %H:%M", time.localtime(float(updated)))
                if updated else "-",
            ))
