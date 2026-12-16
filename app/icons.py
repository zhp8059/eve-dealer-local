"""物品图标的本地缓存（原生版与网页版都可用）。

为什么需要：以前每次开界面都要向 images.evetech.net 逐个取图标 —— 慢、且离线不可用。
现在**下载一次就落盘**到 `data/icons/<type_id>_<size>.png`，之后直接读本地文件。

实测 CCP 图片服务器的两种变体（同一 type_id 只有一种能取到）：

    普通物品：/icon = 200，/bp = 400
    蓝图类  ：/icon = 400，/bp = 200      ← 蓝图没有 icon 图，只有 bp 渲染图

所以先试 icon、失败再试 bp，与网页版的兜底逻辑保持一致。

只依赖标准库（urllib + 文件系统）；GUI 相关的 tk.PhotoImage 由调用方传入 root。
"""

from __future__ import annotations

import os
import queue
import json
import zipfile
from .config import BUNDLE
from collections import OrderedDict
import threading
import urllib.error
import urllib.request

BASE = "https://images.evetech.net/types/%d/%s?size=%d"
USER_AGENT = "eve-dealer-local/1.0 (+local desktop app)"
VARIANTS = ("icon", "bp")


class IconCache:
    def __init__(self, directory: str):
        self.dir = os.path.abspath(directory)
        os.makedirs(self.dir, exist_ok=True)
        self._photos = OrderedDict()          # (type_id, size) -> PhotoImage，避免被垃圾回收
        self._lock = threading.Lock()
        self._failed = set()
        self.pending = set()
        self.requests = queue.Queue(512)
        self.started = False
        self.index = {}
        self.categories = {}
        try:
            self.pack = zipfile.ZipFile(os.path.join(BUNDLE, "icons.pack"))
            self.index = json.loads(self.pack.read("index.json"))
            self.categories = json.loads(self.pack.read("categories.json"))
        except (OSError, KeyError, ValueError, zipfile.BadZipFile):
            self.index = {}

    def placeholder(self, root, tid):
        import tkinter as tk
        cat = self.categories.get(str(tid))
        key = ("fallback", cat)
        if key not in self._photos:
            image = tk.PhotoImage(master=root,width=32,height=32)
            color = {9:"#478cca",6:"#6aa9b1",7:"#927fc6",4:"#bc915a"}.get(cat,"#778ba0")
            image.put(color,to=(6,5,26,27))
            image.put("#192c42",to=(8,7,24,25))
            for y in (11,15,19):
                image.put(color,to=(11,y,21,y+1))
            self._photos[key]=image
        return self._photos[key]

    # ------------------------------------------------------------------
    def path_for(self, type_id: int, size: int = 32) -> str:
        return os.path.join(self.dir, "%d_%d.png" % (int(type_id), int(size)))

    def has(self, type_id: int, size: int = 32) -> bool:
        path = self.path_for(type_id, size)
        return os.path.isfile(path) and os.path.getsize(path) > 0

    def cached_count(self) -> int:
        try:
            return len([f for f in os.listdir(self.dir) if f.endswith(".png")])
        except OSError:
            return 0

    # ------------------------------------------------------------------
    def download(self, type_id: int, size: int = 32, timeout: int = 15) -> str:
        """确保本地有这个图标；返回路径，失败返回空字符串。"""
        path = self.path_for(type_id, size)
        if self.has(type_id, size):
            return path
        key = (int(type_id), int(size))
        with self._lock:
            if key in self._failed:
                return ""
        for variant in VARIANTS:
            url = BASE % (int(type_id), variant, int(size))
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = resp.read()
                if not data:
                    continue
                tmp = path + ".part"
                with open(tmp, "wb") as fh:
                    fh.write(data)
                os.replace(tmp, path)          # 原子替换，避免半截文件被当成缓存
                return path
            except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError):
                continue
        with self._lock:
            self._failed.add(key)
        return ""

    def prefetch(self, type_ids, size: int = 32) -> None:
        """后台把一批图标补齐（不阻塞界面）。"""
        with self._lock:
            if not self.started:
                self.started = True
                for _ in range(4):
                    threading.Thread(target=self._worker, daemon=True).start()
            for tid in type_ids:
                if str(tid) in self.index:
                    continue
                key = (int(tid), 32)
                if key in self.pending or key in self._failed:
                    continue
                try:
                    self.requests.put_nowait(key)
                except queue.Full:
                    break
                self.pending.add(key)

    def _worker(self):
        while True:
            key = self.requests.get()
            try:
                self.download(*key, timeout=5)
            finally:
                with self._lock:
                    self.pending.discard(key)
                self.requests.task_done()

    def photo(self, tkroot, type_id: int, size: int = 32, download: bool = True):
        """给 tkinter 用的 PhotoImage。

        download=False 时**只读本地缓存、绝不联网** —— 渲染表格必须用这个模式：
        否则每行一次同步下载（单个超时 15 秒）会让主线程卡死几分钟（真实事故：
        拉到 4127 件库存后窗口「未响应」）。缺的图标交给后台 prefetch + 回填。
        """
        import tkinter as tk
        digest = self.index.get(str(type_id))
        key = digest or (int(type_id), 32)
        if key in self._photos:
            self._photos.move_to_end(key)
            return self._photos[key]
        try:
            if digest:
                image = tk.PhotoImage(master=tkroot, data=self.pack.read(digest), format="png")
            else:
                path = self.download(type_id,32) if download else self.path_for(type_id,32)
                if not path or not os.path.isfile(path):
                    return None
                image = tk.PhotoImage(master=tkroot,file=path)
        except (tk.TclError, OSError, KeyError, zipfile.BadZipFile):
            return None
        self._photos[key] = image
        if len(self._photos)>2048:
            self._photos.popitem(last=False)
        return image
