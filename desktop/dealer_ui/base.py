"""商人功能面板的公共基类：异步任务、状态栏、表格创建。

这些模块现在嵌入主窗口的「功能模块」页，因此基类是一个 ``ttk.Frame``，
不再创建独立 Toplevel 窗口。
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox


class DealerWindow(ttk.Frame):
    """可嵌入主窗口的功能面板。

    所有面板共享主程序的 Core（Store / ESI / Market / SSO）；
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
        self.window_title = title
        self._progress_token = None
        self._uiq = queue.Queue()
        self._worker = False
        self._closed = False
        self.status_var = tk.StringVar(value="")
        self._pump_id=self.after(80, self._pump_ui)

    # ------------------------------------------------------------------
    # 异步
    # ------------------------------------------------------------------
    def _main_window(self):
        return getattr(self.core, "_main_window", None)

    def set_status(self, text: str) -> None:
        try:
            self.status_var.set(text)
        except tk.TclError:
            pass
        if threading.current_thread() is threading.main_thread():
            main = self._main_window()
            if main is not None and hasattr(main, "status"):
                try:
                    main.status.set(text)
                except tk.TclError:
                    pass

    def _apply_progress(self, done=None, total=None, text=None):
        main = self._main_window()
        token = self._progress_token
        if (main is not None and token is not None
                and hasattr(main, "set_progress")):
            try:
                main.set_progress(token, done, total, text)
            except Exception:
                pass
        if text:
            self.set_status(text)

    def set_progress(self, done, total=None, text=None):
        """更新共享顶栏进度；可从工作线程调用。"""
        if threading.current_thread() is threading.main_thread():
            self._apply_progress(done, total, text)
        else:
            self._ui(lambda: self._apply_progress(done, total, text))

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
            self._pump_id=self.after(80, self._pump_ui)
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
        main = self._main_window()
        token = None
        if main is not None and hasattr(main, "start_busy"):
            try:
                token = main.start_busy(label)
            except Exception:
                token = None
        self._progress_token = token

        def finish_progress():
            if main is not None and token is not None and hasattr(main, "stop_busy"):
                try:
                    main.stop_busy(token=token)
                except Exception:
                    pass
            if self._progress_token == token:
                self._progress_token = None

        def thread():
            try:
                result = work()
            except Exception as exc:
                err = exc
                def finish_error():
                    self._worker = False
                    self._notify_busy(False, on_busy)
                    try:
                        if on_error:
                            try:
                                on_error(err)
                            except Exception as exc2:
                                messagebox.showerror("操作失败", str(exc2), parent=self)
                        else:
                            messagebox.showerror("操作失败", str(err), parent=self)
                    finally:
                        finish_progress()
                self._ui(finish_error)
            else:
                def finish_ok():
                    self._worker = False
                    self._notify_busy(False, on_busy)
                    try:
                        try:
                            on_done(result)
                        except Exception as exc2:
                            messagebox.showerror("显示结果失败", str(exc2), parent=self)
                    finally:
                        finish_progress()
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
        ttk.Label(bar, textvariable=self.status_var, foreground="#8295a9").pack(side="left")

    # ------------------------------------------------------------------
    def copy_text(self, text: str) -> None:
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update_idletasks()
            self.set_status("已复制：%s" % text)
        except tk.TclError:
            pass

    def destroy(self):
        self._closed=True
        try:
            self.after_cancel(self._pump_id)
        except tk.TclError:
            pass
        super().destroy()

    def close(self) -> None:
        self._closed = True
        try:
            self.destroy()
        except Exception:
            pass
