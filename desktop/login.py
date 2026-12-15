"""原生版的一次性本地回调监听（EVE SSO 登录用）。

为什么还需要一个"服务"：EVE SSO 只支持把授权码重定向到 **http(s) URL**，
不支持自定义协议（`eveindustry://`）。内置 Client ID 登记的回调是
`https://localhost:8001/sso/callback/`；原生版在登录期间临时监听这个 HTTPS
地址收一次回调，拿到 code 后立刻关闭 ——
平时**完全不监听任何端口**，这是与旧网页版最大的区别。

只在登录时使用，收到回调（或超时）即退出。
"""

from __future__ import annotations

import os
import ssl
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

PAGE_OK = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>登录成功</title>
<body style="font-family:'Microsoft YaHei UI',sans-serif;background:#111;color:#eee;
             display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
<div style="text-align:center">
  <h2 style="color:#5fd36a">✓ 授权成功</h2>
  <p>可以关闭这个页面，回到「EVE终极商人助手」继续操作。</p>
</div></body></html>"""

PAGE_FAIL = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>登录失败</title>
<body style="font-family:'Microsoft YaHei UI',sans-serif;background:#111;color:#eee;
             display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
<div style="text-align:center"><h2 style="color:#ff6b6b">✗ 授权未完成</h2>
<p>%s</p></div></body></html>"""


class _OneShotServer(HTTPServer):
    """必须独占端口。

    坑：HTTPServer 默认 allow_reuse_address = 1，在 Windows 上这意味着**同一个端口
    可以被两个进程同时绑定**。实测踩到过：8420 已被旧网页版实例占用，我们的监听
    照样"启动成功"，但浏览器回调被另一个监听者接走（对方回 400），登录就此静默失灵。
    所以这里关掉 reuse，端口被占时直接抛 OSError，由调用方给出明确提示。
    """
    allow_reuse_address = False
    daemon_threads = True


class CallbackServer:
    """收一次回调就结束的极简 HTTP / HTTPS 服务。"""

    def __init__(self, port: int, path: str = "/callback", timeout: float = 300.0,
                 certfile: str = None, keyfile: str = None):
        self.port = int(port)
        self.path = path if path.startswith("/") else "/" + path
        self.timeout = float(timeout)
        self.certfile = certfile
        self.keyfile = keyfile
        self.result = {}
        self._done = threading.Event()
        self._server = None
        self._thread = None

    # ------------------------------------------------------------------
    def start(self) -> None:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):        # 不要在原生程序里刷控制台
                pass

            def do_GET(self):
                parsed = urllib.parse.urlsplit(self.path)
                if parsed.path not in (outer.path, "/"):
                    self.send_response(404)
                    self.end_headers()
                    return
                query = urllib.parse.parse_qs(parsed.query)
                outer.result = {k: v[0] for k, v in query.items() if v}
                if outer.result.get("error"):
                    body = PAGE_FAIL % outer.result.get("error_description") or ""
                elif outer.result.get("code"):
                    body = PAGE_OK
                else:
                    body = PAGE_FAIL % "回调里没有 code 参数。"
                data = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                outer._done.set()

        self._server = _OneShotServer(("127.0.0.1", self.port), Handler)
        if self.certfile:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(self.certfile, self.keyfile)
            self._server.socket = context.wrap_socket(
                self._server.socket, server_side=True)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def wait(self, timeout: float = None) -> dict:
        """阻塞等待回调（或超时），返回 {code, state} / {error} / {}。"""
        got = self._done.wait(timeout if timeout is not None else self.timeout)
        self.close()
        if not got:
            return {"error": "timeout", "error_description": "等待授权超时（%d 秒）"
                                                             % int(self.timeout)}
        return dict(self.result)

    def close(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None


def callback_path(callback_url: str) -> str:
    """从配置里的回调地址取出路径部分（默认 /callback）。"""
    try:
        path = urllib.parse.urlsplit(callback_url).path or "/callback"
    except Exception:
        path = "/callback"
    return path


def callback_port(callback_url: str, default: int = 8420) -> int:
    try:
        port = urllib.parse.urlsplit(callback_url).port
    except Exception:
        port = None
    return int(port or default)


def local_cert_paths():
    """返回桌面版登录回调用的自签证书 / 私钥路径（源码与 PyInstaller 打包均可用）。"""
    if getattr(sys, "_MEIPASS", None):
        base = sys._MEIPASS
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cert_dir = os.path.join(base, "desktop", "certs")
    return (os.path.join(cert_dir, "localhost.crt"),
            os.path.join(cert_dir, "localhost.key"))
