"""Offline unit tests for search providers (mocked HTTP fixtures)."""

from __future__ import annotations

import unittest
from unittest import mock

from dsh import providers as dsh_providers


BING_RSS_FIXTURE = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Bing</title>
<item>
  <title>Federal Reserve issues FOMC statement on October 28, 2026</title>
  <link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm</link>
  <description>The FOMC decided to maintain the target range for the federal funds rate.</description>
</item>
<item>
  <title>FOMC statement October 28 2026 target range analysis</title>
  <link>https://www.federalreserve.gov/newsevents/pressreleases/other.htm</link>
  <description>Full statement text and target range decision.</description>
</item>
<item>
  <title>Completely unrelated novel recommendation</title>
  <link>https://example.com/unrelated</link>
  <description>Nothing to do with the query.</description>
</item>
</channel></rss>"""

BING_HTML_CN_FIXTURE = """<html><body><ol id="b_results">
<li class="b_algo">
  <h2><a href="https://www.gov.cn/zhengce/content/2026holiday.htm">国务院办公厅关于2026年部分节假日安排的通知</a></h2>
  <div class="b_caption"><p>国务院办公厅关于2026年部分节假日安排的通知，放假调休日期安排。</p></div>
</li>
<li class="b_algo">
  <h2><a href="https://www.gov.cn/zhengce/2026holiday.html">2026年部分节假日安排通知全文</a></h2>
  <p>国务院办公厅关于2026年部分节假日安排的通知。</p>
</li>
<li class="b_algo">
  <h2><a href="https://example.com/unrelated">完全无关的小说推荐</a></h2>
  <p>与查询没有关系的提要。</p>
</li>
</ol></body></html>"""

BING_EMPTY_RSS_FIXTURE = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Bing</title></channel></rss>"""

SO360_RESULT_FIXTURE = """<html><head><title>360搜索</title></head><body>
<ul>
<li class="res-list">
  <h3><a href="https://www.gov.cn/zhengce/2026holiday.htm">国务院办公厅关于2026年部分节假日安排的通知</a></h3>
  <p>2026年部分节假日安排通知全文。</p>
</li>
<li class="res-list">
  <h3><a href="https://example.com/other">其他结果</a></h3>
  <p>无关内容。</p>
</li>
</ul>
</body></html>"""

SO360_CAPTCHA_FIXTURE = """<html><head><title>访问异常页面</title></head>
<body><p>访问异常页面，请完成验证验证码。</p></body></html>"""


class _FakeResponse:
    def __init__(self, status_code: int = 200, text: str = "", url: str = "https://example.com/"):
        self.status_code = status_code
        self.text = text
        self.url = url


class BingProviderTests(unittest.TestCase):
    def test_bing_rss_parses_relevant_items_without_ensearch_flag(self):
        calls = []

        def fake_get(url, **kwargs):
            calls.append((url, kwargs))
            return _FakeResponse(200, BING_RSS_FIXTURE, kwargs.get("params", {}).get("q", ""))

        with mock.patch.object(dsh_providers.requests, "get", side_effect=fake_get):
            out = dsh_providers.bing_search("FOMC statement October 28 2026 target range", max_results=5)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["source"], "bing")
        self.assertTrue(out[0]["url"].startswith("https://www.federalreserve.gov/"))
        params = calls[0][1]["params"]
        self.assertNotIn("ensearch", params)
        self.assertEqual(params["format"], "rss")

    def test_bing_cjk_uses_html_list_parser(self):
        calls = []

        def fake_get(url, **kwargs):
            calls.append((url, kwargs))
            return _FakeResponse(200, BING_HTML_CN_FIXTURE, "https://cn.bing.com/search")

        with mock.patch.object(dsh_providers.requests, "get", side_effect=fake_get):
            out = dsh_providers.bing_search("国务院办公厅关于2026年部分节假日安排的通知", max_results=5)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["source"], "bing")
        self.assertTrue(out[0]["url"].startswith("https://www.gov.cn/"))
        self.assertEqual(calls[0][1]["params"]["mkt"], "zh-CN")

    def test_bing_non_rss_and_exception_return_empty(self):
        with mock.patch.object(dsh_providers.requests, "get", return_value=_FakeResponse(200, "<html>blocked</html>")):
            self.assertEqual(dsh_providers.bing_search("test query"), [])
        with mock.patch.object(dsh_providers.requests, "get", side_effect=RuntimeError("boom")):
            self.assertEqual(dsh_providers.bing_search("test query"), [])


class So360ProviderTests(unittest.TestCase):
    def test_so360_captcha_redirect_returns_empty(self):
        resp = _FakeResponse(
            200, SO360_CAPTCHA_FIXTURE,
            "https://qcaptcha.so.com/?ret=https%3A%2F%2Fwww.so.com%2Fs%3Fq%3Dtest",
        )
        with mock.patch.object(dsh_providers.requests, "get", return_value=resp):
            self.assertEqual(dsh_providers.so360_search("国务院办公厅关于2026年部分节假日安排的通知"), [])

    def test_so360_parses_normal_results(self):
        resp = _FakeResponse(200, SO360_RESULT_FIXTURE, "https://www.so.com/s?q=test")
        with mock.patch.object(dsh_providers.requests, "get", return_value=resp):
            out = dsh_providers.so360_search("国务院办公厅关于2026年部分节假日安排的通知", max_results=5)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["source"], "so360")
        self.assertEqual(out[0]["url"], "https://www.gov.cn/zhengce/2026holiday.htm")

    def test_so360_exception_returns_empty(self):
        with mock.patch.object(dsh_providers.requests, "get", side_effect=TimeoutError("timeout")):
            self.assertEqual(dsh_providers.so360_search("test"), [])


if __name__ == "__main__":
    unittest.main()