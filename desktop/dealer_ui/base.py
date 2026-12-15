"""商人功能窗口的公共基类：异步任务、状态栏、表格创建。"""

from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox

from app import config as cfgmod


class DealerWindow(tk.Toplevel):
    """可独立打开的子窗口。

    所有窗口共享主程序的 Core（Store / ESI / Market / SSO）；
    网络请求放在后台线程，通过 ``run_async`` 回到 UI 线程。
    """

    def __init__(self, parent, core, config: dict, title: str,
                 initial_character_id=None, geometry: str = "1220x760"):
        super().__init__(parent)
        self.parent = parent
        self.core = core
        self.store = core.store
        self.market = getattr(core, "market", None)
        self.esi = getattr(core, "esi", None)
        self.data = getattr(core, "data", None)
        self.config = config
        self.initial_character_id = initial_character_id
        self.title(title)
        try:
            icon = os.path.join(cfgmod.ROOT, "app.ico")
            if os.path.isfile(icon):
                self.iconbitmap(default=icon)
        except Exception:
            pass
        self.geometry(geometry)
        self.minsize(900, 560)
        try:
            self.transient(parent)
        except Exception:
            pass
        self._uiq = queue.Queue()
        self._worker = False
        self._closed = False
        self.status_var = tk.StringVar(value="")
        self.after(80, self._pump_ui)
        self.protocol("WM_DELETE_WINDOW", self.close)

    # ------------------------------------------------------------------
    # 异步
    # ------------------------------------------------------------------
    def set_status(self, text: str) -> None:
        try:
            self.status_var.set(text)
        except tk.TclError:
            pass

    def _ui(self, fn) -> None:
        self._uiq.put(fn)

    def _pump_ui(self) -> None:
        if self._closed:
            return
        try:
            while True:
                fn = self._uiq.get_nowait()
                try:
                    fn()
                except Exception as exc:
                    try:
                        messagebox.showerror("操作失败", str(exc), parent=self)
                    except Exception:
                        pass
        except queue.Empty:
            pass
        except tk.TclError:
            return
        try:
            self.after(80, self._pump_ui)
        except tk.TclError:
            pass

    def run_async(self, label: str, work, on_done, on_error=None,
                  on_busy=None) -> bool:
        if self._worker:
            messagebox.showinfo("请稍候", "上一个操作还在进行中，请稍候。", parent=self)
            return False
        self._worker = True
        self.set_status(label)
        self._notify_busy(True, on_busy)
        def thread():
            try:
                result = work()
            except Exception as exc:
                err = exc
                def finish_error():
                    self._worker = False
                    self._notify_busy(False, on_busy)
                    if on_error:
                        try:
                            on_error(err)
                        except Exception as exc2:
                            messagebox.showerror("操作失败", str(exc2), parent=self)
                    else:
                        messagebox.showerror("操作失败", str(err), parent=self)
                self._ui(finish_error)
            else:
                def finish_ok():
                    self._worker = False
                    self._notify_busy(False, on_busy)
                    try:
                        on_done(result)
                    except Exception as exc2:
                        messagebox.showerror("显示结果失败", str(exc2), parent=self)
                self._ui(finish_ok)
        threading.Thread(target=thread, daemon=True).start()
        return True

    @staticmethod
    def _notify_busy(busy: bool, callback) -> None:
        if callback:
            try:
                callback(busy)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # 控件
    # ------------------------------------------------------------------
    @staticmethod
    def make_tree(parent, columns, height: int = 12):
        """创建带横纵滚动条的 Treeview。

        columns: [(key, heading, width, anchor), ...]
        返回 (container, tree)。
        """
        container = ttk.Frame(parent)
        keys = [c[0] for c in columns]
        tree = ttk.Treeview(container, columns=keys, show="headings",
                            height=height, selectmode="browse")
        for col in columns:
            key, heading, width = col[0], col[1], col[2]
            anchor = col[3] if len(col) > 3 else "w"
            tree.heading(key, text=heading)
            tree.column(key, width=width, anchor=anchor)
        yv = ttk.Scrollbar(container, orient="vertical", command=tree.yview)
        xv = ttk.Scrollbar(container, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=yv.set, xscrollcommand=xv.set)
        tree.grid(row=0, column=0, sticky="nsew")
        yv.grid(row=0, column=1, sticky="ns")
        xv.grid(row=1, column=0, sticky="ew")
        container.rowconfigure(0, weight=1)
        container.columnconfigure(0, weight=1)
        return container, tree

    def add_status_bar(self, parent) -> None:
        bar = ttk.Frame(parent, padding=(6, 4))
        bar.pack(side="bottom", fill="x")
        ttk.Label(bar, textvariable=self.status_var, foreground="#555").pack(side="left")

    # ------------------------------------------------------------------
    def copy_text(self, text: str) -> None:
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update_idletasks()
            self.set_status("已复制：%s" % text)
        except tk.TclError:
            pass

    def close(self) -> None:
        self._closed = True
        try:
            self.destroy()
        except Exception:
            pass
