"""Unit tests for web_fetch -> browser fallback on blocked/JS-shell pages."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from dsh import fetching as dsh_fetching
from dsh import tools as dsh_tools
from dsh.config import settings


class _FakeBrowser:
    def __init__(self, available: bool = True, response: str | None = None):
        self.available = available
        self.calls = []
        self.response = response or (
            "BROWSER OPEN ok action=open url=https://example.com/page\n"
            "final_url=https://example.com/page\n"
            "title='Rendered Page'\n"
            "Saved HTML: downloads/browser_page_001_abc.html (123 chars)\n"
            "text_chars=44 elapsed_ms=100\n"
            "Rendered page content from browser"
        )

    def is_available(self) -> bool:
        return self.available

    def unavailable_reason(self) -> str:
        return "" if self.available else "playwright python package not installed"

    def execute(self, args):
        self.calls.append(dict(args))
        return self.response


def _resp(url: str, status: int, raw: bytes, ctype: str = "text/html; charset=utf-8"):
    return {
        "status": status,
        "final_url": url,
        "content_type": ctype,
        "raw": raw,
    }


class BrowserFallbackTests(unittest.TestCase):
    def setUp(self):
        self._orig_started = settings.started
        self._orig_enabled = settings.browser_fallback_enabled
        settings.started = time.time()

    def tearDown(self):
        settings.started = self._orig_started
        settings.browser_fallback_enabled = self._orig_enabled

    def _executor(self, td: str):
        ex = dsh_tools.ToolExecutor(Path(td))
        fake = _FakeBrowser()
        ex.fetch.browser = fake
        return ex, fake

    def test_403_triggers_browser_fallback_success(self):
        with tempfile.TemporaryDirectory() as td:
            ex, fake = self._executor(td)
            url = "https://example.com/blocked"
            with mock.patch.object(dsh_fetching, "is_private_host", return_value=False), \
                    mock.patch.object(ex.fetch, "_read_response", return_value=_resp(url, 403, b"<html>blocked</html>")):
                out = ex.fetch_one(url)
            self.assertEqual(len(fake.calls), 1)
            self.assertEqual(fake.calls[0]["action"], "open")
            self.assertEqual(fake.calls[0]["url"], url)
            self.assertIn("fallback=browser", out)
            self.assertIn("HTTP: 200", out)
            self.assertIn("Rendered page content from browser", out)
            self.assertIn("Title: Rendered Page", out)
            self.assertEqual(ex.fetch.providers.browser_fallbacks, 1)
            self.assertNotIn(url, ex.fetch.net_policy.dead_hosts)

    def test_js_shell_triggers_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            ex, fake = self._executor(td)
            url = "https://example.com/app"
            shell = (
                b"<html><head><title>Shell</title>"
                b"<script>window.__INITIAL_STATE__={\"x\":1}</script>"
                b"</head><body><div id='root'></div></body></html>"
            )
            with mock.patch.object(dsh_fetching, "is_private_host", return_value=False), \
                    mock.patch.object(ex.fetch, "_read_response", return_value=_resp(url, 200, shell)):
                out = ex.fetch_one(url)
            self.assertEqual(len(fake.calls), 1)
            self.assertIn("fallback=browser", out)
            self.assertIn("reason=js_shell", out)
            self.assertIn("Rendered page content from browser", out)

    def test_budget_under_15s_skips_browser(self):
        with tempfile.TemporaryDirectory() as td:
            ex, fake = self._executor(td)
            settings.started = time.time() - (settings.soft_deadline_seconds - 5.0)
            url = "https://example.com/late"
            with mock.patch.object(dsh_fetching, "is_private_host", return_value=False), \
                    mock.patch.object(ex.fetch, "_read_response", return_value=_resp(url, 403, b"<html>blocked</html>")):
                out = ex.fetch_one(url)
            self.assertEqual(fake.calls, [])
            self.assertNotIn("fallback=browser", out)
            self.assertIn("HTTP 403 for", out)

    def test_browser_unavailable_preserves_original_error(self):
        with tempfile.TemporaryDirectory() as td:
            ex, fake = self._executor(td)
            fake.available = False
            url = "https://example.com/unavailable"
            with mock.patch.object(dsh_fetching, "is_private_host", return_value=False), \
                    mock.patch.object(ex.fetch, "_read_response", return_value=_resp(url, 403, b"<html>blocked</html>")):
                out = ex.fetch_one(url)
            self.assertEqual(fake.calls, [])
            self.assertIn("HTTP 403 for", out)
            self.assertNotIn("fallback=browser", out)

    def test_browser_execute_failure_preserves_original_error(self):
        with tempfile.TemporaryDirectory() as td:
            ex, fake = self._executor(td)
            fake.response = "ERROR: browser unavailable: failed"
            url = "https://example.com/fail"
            with mock.patch.object(dsh_fetching, "is_private_host", return_value=False), \
                    mock.patch.object(ex.fetch, "_read_response", return_value=_resp(url, 403, b"<html>blocked</html>")):
                out = ex.fetch_one(url)
            self.assertEqual(len(fake.calls), 1)
            self.assertIn("HTTP 403 for", out)
            self.assertNotIn("fallback=browser", out)

    def test_env_switch_off_skips_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            ex, fake = self._executor(td)
            settings.browser_fallback_enabled = False
            url = "https://example.com/off"
            with mock.patch.object(dsh_fetching, "is_private_host", return_value=False), \
                    mock.patch.object(ex.fetch, "_read_response", return_value=_resp(url, 403, b"<html>blocked</html>")):
                out = ex.fetch_one(url)
            self.assertEqual(fake.calls, [])
            self.assertIn("HTTP 403 for", out)

    def test_max_two_browser_fallbacks_per_task(self):
        with tempfile.TemporaryDirectory() as td:
            ex, fake = self._executor(td)
            outs = []
            for i in range(3):
                url = f"https://example.com/page{i}"
                with mock.patch.object(dsh_fetching, "is_private_host", return_value=False), \
                        mock.patch.object(ex.fetch, "_read_response", return_value=_resp(url, 403, b"<html>blocked</html>")):
                    outs.append(ex.fetch_one(url))
            self.assertEqual(len(fake.calls), 2)
            self.assertIn("fallback=browser", outs[0])
            self.assertIn("fallback=browser", outs[1])
            self.assertNotIn("fallback=browser", outs[2])
            self.assertIn("HTTP 403 for", outs[2])

    def test_fallback_output_respects_truncation(self):
        with tempfile.TemporaryDirectory() as td:
            ex, fake = self._executor(td)
            fake.response = (
                "BROWSER OPEN ok action=open url=https://example.com/long\n"
                "final_url=https://example.com/long\n"
                "title='Long Page'\n"
                "text_chars=2000 elapsed_ms=100\n"
                + ("Rendered line of text. " * 200)
            )
            url = "https://example.com/long"
            with mock.patch.object(dsh_fetching, "is_private_host", return_value=False), \
                    mock.patch.object(ex.fetch, "_read_response", return_value=_resp(url, 403, b"<html>blocked</html>")):
                out = ex.fetch_one(url, "", 1500)
            self.assertLessEqual(len(out), 2700)
            self.assertIn("fallback=browser", out)


if __name__ == "__main__":
    unittest.main()