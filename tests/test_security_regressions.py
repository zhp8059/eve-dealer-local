"""Regression tests for security and resource-lifecycle fixes."""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

from app import secure
from app import server as servermod
from app.store import Store
from desktop.login import _failure_page


class SecureFailClosedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eve-secure-fail-closed-")
        self.old_config = secure._config
        self.old_key = secure._key_cache
        self.old_key_file = secure.key_file_path
        self.old_env = os.environ.pop(secure.KEY_ENV, None)
        secure.key_file_path = lambda: os.path.join(self.tmp, "token.key")
        secure.configure({"token_encryption": "aes-gcm"})

    def tearDown(self):
        secure.key_file_path = self.old_key_file
        secure.configure(self.old_config or {})
        secure._key_cache = self.old_key
        if self.old_env is not None:
            os.environ[secure.KEY_ENV] = self.old_env
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_aes_failure_never_returns_plaintext_envelope(self):
        with mock.patch.object(secure.aesgcm, "gcm_encrypt", side_effect=RuntimeError("simulated crypto failure")):
            with self.assertRaises(secure.TokenKeyMissing):
                secure.seal(b"refresh-token-secret", 123, "refresh")
        self.assertFalse(os.path.exists(secure.key_file_path()) and
                         open(secure.key_file_path(), "rb").read().startswith(secure.PLAIN_MAGIC))

    def test_plaintext_requires_explicit_opt_out(self):
        secure.configure({"token_encryption": "auto"})
        # Windows normally uses DPAPI before the fallback. Simulate both unavailable.
        with mock.patch.object(secure, "dpapi_available", return_value=False), mock.patch.object(
                secure, "_fallback_backend", return_value="plaintext"):
            with self.assertRaises(secure.TokenKeyMissing):
                secure.seal(b"refresh-token-secret", 123, "refresh")
        secure.configure({"token_encryption": "none"})
        self.assertTrue(secure.seal(b"x", 123, "refresh").startswith(secure.PLAIN_MAGIC))


class HtmlEscapingTests(unittest.TestCase):
    def test_web_result_page_escapes_callback_content(self):
        payload = '<img src=x onerror="alert(1)">'
        page = servermod._result_page(False, "登录失败", payload)
        self.assertNotIn(payload, page)
        self.assertIn("&lt;img", page)
        self.assertIn("&quot;alert(1)&quot;", page)

    def test_desktop_callback_page_escapes_callback_content(self):
        payload = '<svg onload="alert(1)">'
        page = _failure_page(payload)
        self.assertNotIn(payload, page)
        self.assertIn("&lt;svg", page)
        self.assertIn("&quot;alert(1)&quot;", page)


class LocalServerBindingTests(unittest.TestCase):
    def test_non_loopback_binding_is_rejected_before_app_initialization(self):
        with mock.patch.object(servermod, "App") as app_factory:
            with self.assertRaisesRegex(ValueError, "只能绑定 loopback"):
                servermod.create_server({"host": "0.0.0.0", "port": 8420})
            app_factory.assert_not_called()


class StoreConnectionLifecycleTests(unittest.TestCase):
    def test_close_closes_connections_created_by_worker_threads(self):
        tmp = tempfile.mkdtemp(prefix="eve-store-close-")
        try:
            store = Store(os.path.join(tmp, "test.db"))
            worker_conn = []
            replacement_conn = []
            ready = threading.Event()
            release = threading.Event()

            def worker():
                conn = store.conn()
                worker_conn.append(conn)
                ready.set()
                release.wait(5)
                replacement_conn.append(store.conn())
                replacement_conn[0].execute("SELECT 1")

            thread = threading.Thread(target=worker)
            thread.start()
            self.assertTrue(ready.wait(5))
            store.close_all()
            release.set()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            with self.assertRaises(Exception):
                worker_conn[0].execute("SELECT 1")
            self.assertEqual(replacement_conn[0].execute("SELECT 1").fetchone()[0], 1)
            store.close_all()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
