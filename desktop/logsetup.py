"""报错信息文件夹（日志系统）。

用户要求：「增加一个报错信息文件夹」。程序把**所有**诊断信息写进 EXE 旁边的
`logs/` 目录，出问题直接把该目录发给开发者即可：

    logs/app-YYYYMMDD.log    内核日志 + 界面异常 + 启动环境快照
    logs/crash-*.log         未捕获异常（含完整 traceback）

覆盖范围：
    * 内核各处调用的 utils.log()（导入 SDE、ESI 请求、价格刷新…）
    * tkinter 回调里的异常（report_callback_exception）—— 这类异常默认只打到控制台，
      而打包成 GUI 程序后**没有控制台**，等于凭空消失，必须显式接住
    * 工作线程里的未捕获异常（threading.excepthook）
    * 进程级未捕获异常（sys.excepthook）
"""

from __future__ import annotations

import datetime
import os
import platform
import sys
import threading
import traceback

from app import utils


def log_dir(root: str) -> str:
    return os.path.join(root, "logs")


def _stamp() -> str:
    return datetime.datetime.now().strftime("%Y%m%d")


def _now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def setup(root: str) -> dict:
    """建立 logs/ 与日志文件，安装各类异常钩子。返回诊断信息（供界面显示）。"""
    directory = log_dir(root)
    try:
        os.makedirs(directory, exist_ok=True)
    except Exception:
        directory = ""

    today = os.path.join(directory, "app-%s.log" % _stamp()) if directory else ""
    if today:
        utils.set_log_file(today)

    info = {
        "log_dir": directory,
        "log_file": today,
        "started_at": _now(),
        "python": sys.version.split()[0],
        "frozen": bool(getattr(sys, "frozen", False)),
        "executable": sys.executable,
        "platform": platform.platform(),
    }
    try:
        import tkinter
        info["tk"] = str(tkinter.TkVersion)
    except Exception:
        info["tk"] = "无"
    try:
        from app import __version__
        info["version"] = __version__
    except Exception:
        info["version"] = "?"

    utils.log("=" * 60)
    utils.log("EVE终极商人助手 启动  v%s", info["version"])
    utils.log("  打包运行: %s", info["frozen"])
    utils.log("  程序路径: %s", info["executable"])
    utils.log("  Python %s / Tk %s / %s", info["python"], info["tk"], info["platform"])
    utils.log("  日志文件: %s", info["log_file"] or "（不可写）")

    # ---- 令牌诊断（用户反馈"关闭后需重新登录"，这些行能直接定位原因）----
    try:
        from app import config as cfgmod2
        from app import secure
        db_path = cfgmod2.DB_PATH
        db_size = os.path.getsize(db_path) if os.path.isfile(db_path) else 0
        utils.log("令牌诊断：数据目录 %s", cfgmod2.DATA_DIR)
        utils.log("令牌诊断：数据库 %s（%d 字节）", db_path, db_size)
        try:
            key_path = secure.key_file_path()
            utils.log("令牌诊断：密钥文件 %s（%s）", key_path,
                      ("%d 字节" % os.path.getsize(key_path)) if os.path.isfile(key_path)
                      else "不存在（下次启动会重新生成，旧令牌将无法解密）")
        except Exception as exc:
            utils.log("令牌诊断：取密钥路径失败 %s", exc)
        try:
            utils.log("令牌诊断：加密后端 available=%s", secure.available())
        except Exception as exc:
            utils.log("令牌诊断：查询加密后端失败 %s", exc)
    except Exception as exc:
        utils.log("令牌诊断失败：%s", exc)

    install_hooks()
    return info


def write_crash(title: str, exc_text: str) -> str:
    """把一次崩溃单独写一个文件，返回路径（失败返回空串）。"""
    try:
        directory = os.path.dirname(utils.log_file()) or ""
        if not directory:
            return ""
        path = os.path.join(
            directory,
            "crash-%s-%s.log" % (datetime.datetime.now().strftime("%Y%m%d-%H%M%S"),
                                 title.replace(" ", "_")[:24]))
        with open(path, "w", encoding="utf-8", errors="replace") as fh:
            fh.write("%s\n%s\n\n%s\n" % ("=" * 60, _now(), exc_text))
        return path
    except Exception:
        return ""


def report(context: str, exc: BaseException = None) -> str:
    """记录一次异常（含 traceback），返回日志文件路径。"""
    text = traceback.format_exc() if exc is None else "".join(
        traceback.format_exception(type(exc), exc, exc.__traceback__))
    utils.log("✗ %s\n%s", context, text)
    return write_crash(context, text)


def install_hooks() -> None:
    def sys_hook(exc_type, exc, tb):
        report("未捕获异常", exc or exc_type)
        try:
            sys.__excepthook__(exc_type, exc, tb)
        except Exception:
            pass
    sys.excepthook = sys_hook

    def thread_hook(args):
        report("线程未捕获异常（%s）" % getattr(args.thread, "name", "?"), args.exc_value)
    if hasattr(threading, "excepthook"):
        threading.excepthook = thread_hook


def install_tk_hook(root) -> None:
    """接住 tkinter 回调里的异常 —— GUI 程序没有控制台，不接就等于消失。"""
    def handler(exc_type, exc, tb):
        report("界面回调异常", exc or exc_type)
        try:
            from tkinter import messagebox
            messagebox.showerror(
                "出错了",
                "%s: %s\n\n详细信息已写入日志文件夹：\n%s"
                % (getattr(exc_type, "__name__", "错误"), exc, log_dir_of(root)))
        except Exception:
            pass
    root.report_callback_exception = handler


def log_dir_of(root) -> str:
    return os.path.dirname(utils.log_file()) or ""


def open_folder(root: str) -> bool:
    """在文件管理器里打开日志目录。"""
    directory = log_dir(root)
    try:
        if not os.path.isdir(directory):
            return False
        if hasattr(os, "startfile"):
            os.startfile(directory)          # noqa: S606 - Windows 打开资源管理器
        else:
            import subprocess
            subprocess.Popen(["xdg-open", directory])
        return True
    except Exception as exc:
        utils.log("打开日志文件夹失败：%s", exc)
        return False
