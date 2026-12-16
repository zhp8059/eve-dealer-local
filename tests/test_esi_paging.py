"""ESI 分页缓存测试：缓存命中时必须带回 X-Pages 响应头。"""

from __future__ import annotations

import email.message
import email.utils
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import config as cfgmod                              # noqa: E402
from app.esi import ESI                                      # noqa: E402
from app.store import Store                                  # noqa: E402


class FakeResponse:
    def __init__(self, payload, pages=2):
        self._body = json.dumps(payload).encode("utf-8")
        self.status = 200
        self.headers = email.message.Message()
        self.headers["X-Pages"] = str(pages)
        self.headers["Expires"] = email.utils.formatdate(
            time.time() + 3600, usegmt=True)
        self.headers["ETag"] = '"test-etag"'

    def read(self, size=None):
        return self._body if size is None else self._body[:size]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class ESIPagingCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eve-esi-paging-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "esi.db"))
        self.config = dict(cfgmod.DEFAULT_CONFIG)
        self.config.update({"respect_expires": True, "max_retries": 0})
        self.esi = ESI(self.store, self.config)
        self.network_calls = []

    def fake_urlopen(self, req, timeout=None):
        self.network_calls.append(req.full_url)
        query = urllib.parse.parse_qs(
            urllib.parse.urlsplit(req.full_url).query)
        page = int((query.get("page") or ["1"])[0])
        return FakeResponse([{"item_id": page}], pages=2)

    def test_cached_pages_still_report_page_count(self):
        with mock.patch("app.esi.urllib.request.urlopen",
                        side_effect=self.fake_urlopen):
            first = self.esi.get_paged("/characters/1/assets/")
            second = self.esi.get_paged("/characters/1/assets/")
        self.assertEqual([item["item_id"] for item in first], [1, 2])
        self.assertEqual([item["item_id"] for item in second], [1, 2])
        self.assertEqual(len(self.network_calls), 2)
        self.assertEqual(self.esi.stats["requests"], 2)
        self.assertEqual(self.esi.stats["cache_hits"], 2)
        cached_row = self.store.q1(
            "SELECT headers FROM http_cache WHERE url LIKE ?"
            " AND url LIKE ? ORDER BY fetched_at LIMIT 1",
            ("%/characters/1/assets/%", "%page=1%"))
        cached = dict(cached_row) if cached_row else {}
        self.assertIsNotNone(cached)
        headers = json.loads(cached.get("headers") or "{}")
        self.assertEqual(headers.get("X-Pages"), "2")


if __name__ == "__main__":
    unittest.main()
