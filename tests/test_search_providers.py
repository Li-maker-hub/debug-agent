"""Offline unit tests for search providers (mocked HTTP fixtures)."""

from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dsh import fetching as dsh_fetching
from dsh import providers as dsh_providers
from dsh import tools as dsh_tools


REPO_ROOT = Path(__file__).resolve().parent.parent


def load_skill_provider(skill_name: str):
    path = REPO_ROOT / "skills" / skill_name / "provider.py"
    spec = importlib.util.spec_from_file_location(f"test_provider_{skill_name}", str(path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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
    def __init__(self, status_code: int = 200, text: str = "", url: str = "https://example.com/",
                 headers: dict | None = None, json_data: dict | None = None):
        self.status_code = status_code
        self.text = text
        self.url = url
        self.headers = headers or {"content-type": "text/html; charset=utf-8"}
        self._json = json_data

    def json(self):
        if self._json is not None:
            return self._json
        import json
        return json.loads(self.text)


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


DDG_HTML_FIXTURE = """<html><body>
<div class="result">
  <h2><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.gov.cn%2Fzhengce%2F2026holiday.htm%3Fa%3D1%26utm_source%3Dx">国务院办公厅关于2026年部分节假日安排的通知</a></h2>
  <a class="result__snippet">2026年部分节假日安排放假通知。</a>
</div>
<div class="result">
  <h2><a class="result__a" href="https://example.com/second">Second result</a></h2>
  <a class="result__snippet">Second snippet</a>
</div>
</body></html>"""

NEWS_RSS_FIXTURE = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>News</title>
<item>
  <title>FOMC statement October 28 2026 target range</title>
  <link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm</link>
  <description>Federal Reserve issues FOMC statement and target range.</description>
</item>
<item>
  <title>Second news item</title>
  <link>https://example.com/news2</link>
  <description>Another report.</description>
</item>
</channel></rss>"""


class _FakeSession:
    def __init__(self, post_response=None, get_responses=None):
        self.post_response = post_response
        self.get_responses = list(get_responses or [])
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        if isinstance(self.post_response, Exception):
            raise self.post_response
        return self.post_response

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        item = self.get_responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class DuckDuckGoProviderTests(unittest.TestCase):
    def test_parses_and_decodes_uddg_redirect(self):
        mod = load_skill_provider("duckduckgo_search")
        mod._LAST_REQUEST_AT = 0.0
        fake = _FakeSession(post_response=_FakeResponse(200, DDG_HTML_FIXTURE))
        with mock.patch.object(mod.time, "sleep", lambda _s: None):
            out = mod.search("国务院办公厅 2026 节假日", max_results=5, session=fake)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["url"], "https://www.gov.cn/zhengce/2026holiday.htm?a=1&utm_source=x")
        self.assertEqual(out[0]["source"], "duckduckgo")
        self.assertEqual(out[1]["url"], "https://example.com/second")

    def test_exception_returns_empty(self):
        mod = load_skill_provider("duckduckgo_search")
        mod._LAST_REQUEST_AT = 0.0
        fake = _FakeSession(post_response=TimeoutError("timeout"))
        with mock.patch.object(mod.time, "sleep", lambda _s: None):
            self.assertEqual(mod.search("test", session=fake), [])


class SearxngProviderTests(unittest.TestCase):
    def test_rotation_cooldown_and_env_override(self):
        mod = load_skill_provider("searxng_search")
        mod._INSTANCE_COOLDOWN_UNTIL.clear()
        mod._NEXT_INSTANCE_INDEX = 0
        good_json = {"results": [{"url": "https://example.com/good", "title": "Good", "content": "Body", "engine": "google"}]}
        dead = _FakeResponse(503, "", "https://dead.example/search")
        good = _FakeResponse(200, "", "https://good.example/search", headers={"content-type": "application/json"}, json_data=good_json)
        fake = _FakeSession(get_responses=[dead, good, good])
        out1 = mod.search("test query", instances=["https://dead.example", "https://good.example"], session=fake)
        self.assertEqual(len(out1), 1)
        self.assertEqual(out1[0]["url"], "https://example.com/good")
        self.assertEqual(len(fake.calls), 2)
        self.assertGreaterEqual(mod._INSTANCE_COOLDOWN_UNTIL.get("https://dead.example", 0), 1)
        out2 = mod.search("test query", instances=["https://dead.example", "https://good.example"], session=fake)
        self.assertEqual(len(out2), 1)
        self.assertEqual(len(fake.calls), 3)
        with mock.patch.dict(os.environ, {"SEARXNG_URL": "https://x.example, https://y.example/"}, clear=False):
            self.assertEqual(mod._resolve_instances(), ["https://x.example", "https://y.example"])


class NewsRssProviderTests(unittest.TestCase):
    def test_bing_news_rss_parses_and_source(self):
        mod = load_skill_provider("bing_news_rss")
        resp = _FakeResponse(200, NEWS_RSS_FIXTURE)
        with mock.patch.object(mod.requests, "get", return_value=resp) as get:
            out = mod.search("FOMC statement October 28 2026 target range", max_results=5)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["source"], "bing_news_rss")
        self.assertTrue(out[0]["url"].startswith("https://www.federalreserve.gov/"))
        self.assertIn("format", get.call_args.kwargs["params"])

    def test_google_news_rss_parses_and_exception_empty(self):
        mod = load_skill_provider("google_news_rss")
        resp = _FakeResponse(200, NEWS_RSS_FIXTURE)
        with mock.patch.object(mod.requests, "get", return_value=resp):
            out = mod.search("FOMC statement", max_results=5)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["source"], "google_news_rss")
        with mock.patch.object(mod.requests, "get", side_effect=TimeoutError("timeout")):
            self.assertEqual(mod.search("FOMC statement"), [])
        with mock.patch.object(mod.requests, "get", return_value=_FakeResponse(200, "<html>not rss</html>")):
            self.assertEqual(mod.search("FOMC statement"), [])


class OptionalKeyedProviderTests(unittest.TestCase):
    def test_brave_no_key_skips_without_request(self):
        mod = load_skill_provider("brave_search")
        env = {k: v for k, v in os.environ.items() if k != "BRAVE_API_KEY"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(mod.requests, "get") as get:
            self.assertEqual(mod.search("test"), [])
            get.assert_not_called()

    def test_brave_with_key_parses(self):
        mod = load_skill_provider("brave_search")
        resp = _FakeResponse(200, "", json_data={"web": {"results": [{"url": "https://example.com/b", "title": "Brave hit", "description": "desc"}]}})
        with mock.patch.dict(os.environ, {"BRAVE_API_KEY": "k"}, clear=False), \
                mock.patch.object(mod.requests, "get", return_value=resp):
            out = mod.search("test")
        self.assertEqual(out[0]["source"], "brave")
        self.assertEqual(out[0]["url"], "https://example.com/b")

    def test_tavily_no_key_skips_and_with_key_parses(self):
        mod = load_skill_provider("tavily_search")
        env = {k: v for k, v in os.environ.items() if k != "TAVILY_API_KEY"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(mod.requests, "post") as post:
            self.assertEqual(mod.search("test"), [])
            post.assert_not_called()
        resp = _FakeResponse(200, "", json_data={"results": [{"url": "https://example.com/t", "title": "Tavily hit", "content": "body"}]})
        with mock.patch.dict(os.environ, {"TAVILY_API_KEY": "k"}, clear=False), \
                mock.patch.object(mod.requests, "post", return_value=resp):
            out = mod.search("test")
        self.assertEqual(out[0]["source"], "tavily")

    def test_plugin_jobs_skip_missing_env_and_respect_disable(self):
        fake = {
            "providers": {
                "keyed": {"meta": {"requires_env": "MISSING_TEST_KEY"}, "func": lambda q, **k: []},
                "plain": {"meta": {"timeout": 2}, "func": lambda q, **k: []},
                "disabled": {"meta": {}, "func": lambda q, **k: []},
            }
        }
        env = {k: v for k, v in os.environ.items() if k != "MISSING_TEST_KEY"}
        env["HB_SEARCH_DISABLE_PROVIDERS"] = "disabled"
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.dict(dsh_providers.SKILL_REGISTRY, fake, clear=True):
            jobs = dsh_providers.plugin_search_jobs("test", 5)
        self.assertEqual([name for name, _ in jobs], ["plain"])


class ProviderHealthAndMergeTests(unittest.TestCase):
    def test_health_counts_and_cooldown_env(self):
        with mock.patch.dict(os.environ, {"HB_PROVIDER_COOLDOWN_S": "20"}, clear=False):
            with tempfile.TemporaryDirectory() as td:
                ex = dsh_tools.ToolExecutor(Path(td))
                ex._note_provider_result("p", False, "empty")
                ex._note_provider_result("p", False, "empty")
                state = ex.fetch.providers.health["p"]
                self.assertEqual(state["ok"], 0)
                self.assertEqual(state["fail"], 2)
                self.assertEqual(state["empty"], 2)
                self.assertEqual(state["consecutive_failures"], 2)
                self.assertFalse(ex._provider_available("p"))
                self.assertGreater(state["cooldown_until"] - __import__("time").time(), 10)
                self.assertLessEqual(state["cooldown_until"] - __import__("time").time(), 25)
                ex._note_provider_result("p", True, "ok")
                self.assertEqual(state["ok"], 1)
                self.assertEqual(state["consecutive_failures"], 0)
                self.assertTrue(ex._provider_available("p"))
                ex._note_provider_result("q", False, "timeout")
                self.assertEqual(ex.fetch.providers.health["q"]["timeout"], 1)
                ex._note_provider_result("r", False, "captcha")
                self.assertEqual(ex.fetch.providers.health["r"]["captcha"], 1)
                self.assertFalse(ex._provider_available("r"))

    def test_cooldown_provider_skipped_in_fanout(self):
        with tempfile.TemporaryDirectory() as td:
            ex = dsh_tools.ToolExecutor(Path(td))
            ex._note_provider_result("baidu", False, "empty")
            ex._note_provider_result("baidu", False, "empty")
            baidu = mock.Mock(return_value=[{"url": "https://baidu.example/1", "title": "test query", "snippet": "x", "source": "baidu"}])
            bing = mock.Mock(return_value=[{"url": "https://bing.example/1", "title": "test query", "snippet": "y", "source": "bing"}])
            with mock.patch.object(dsh_fetching, "plugin_search_jobs", return_value=[]), \
                    mock.patch.object(dsh_fetching, "baidu_search", baidu), \
                    mock.patch.object(dsh_fetching, "bing_search", bing), \
                    mock.patch.object(dsh_fetching, "toutiao_search", return_value=[]), \
                    mock.patch.object(dsh_fetching, "so360_search", return_value=[]), \
                    mock.patch.object(dsh_fetching, "wikipedia_search", return_value=[]):
                out = ex.fetch._run_search_query("测试查询 test query", 6)[1]
            self.assertFalse(baidu.called)
            self.assertTrue(bing.called)
            self.assertIn("https://bing.example/1", out)

    def test_empty_and_timeout_count_as_fail(self):
        with tempfile.TemporaryDirectory() as td:
            ex = dsh_tools.ToolExecutor(Path(td))
            jobs = [("slow", lambda: [])]
            with mock.patch.object(dsh_fetching, "plugin_search_jobs", return_value=jobs), \
                    mock.patch.object(dsh_fetching, "baidu_search", return_value=[]), \
                    mock.patch.object(dsh_fetching, "bing_search", return_value=[]), \
                    mock.patch.object(dsh_fetching, "run_jobs_bounded", return_value={"baidu": []}):
                ex.fetch._run_search_query("test query", 4)
            slow_state = ex.fetch.providers.health["slow"]
            self.assertEqual(slow_state["timeout"], 1)
            self.assertGreaterEqual(slow_state["fail"], 1)
            self.assertGreaterEqual(ex.fetch.providers.health["baidu"]["empty"], 1)

    def test_dedup_sources_and_authority_weight(self):
        results = {
            "baidu": [
                {"url": "https://random.example/report?utm_source=x", "title": "test query report", "snippet": "test query", "source": "baidu"},
                {"url": "https://www.gov.cn/report?utm_source=a", "title": "test query report", "snippet": "test query", "source": "baidu"},
            ],
            "bing": [
                {"url": "https://www.gov.cn/report", "title": "test query report", "snippet": "test query", "source": "bing"},
            ],
        }
        merged = dsh_fetching.merge_search_results("test query", results, ["baidu", "bing"], 10)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["url"], "https://www.gov.cn/report?utm_source=a")
        self.assertEqual(merged[0]["sources"], ["baidu", "bing"])
        self.assertEqual(merged[0]["source"], "baidu")
        self.assertNotIn("sources", merged[1])


if __name__ == "__main__":
    unittest.main()