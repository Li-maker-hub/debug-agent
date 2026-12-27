"""Unit tests for fallback query simplification and retry in web_search."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dsh import fetching as dsh_fetching
from dsh import tools as dsh_tools
from dsh.config import settings


def _executor(td: str):
    return dsh_tools.ToolExecutor(Path(td)).fetch


class QueryDegradeTests(unittest.TestCase):
    def test_simplify_search_query_caps_and_strips(self):
        cn = dsh_fetching.simplify_search_query(
            "“国务院办公厅”关于2026年部分节假日安排的通知？？",
        )
        self.assertNotIn("“", cn)
        self.assertNotIn("”", cn)
        self.assertNotIn("？", cn)
        self.assertLessEqual(len(cn), 24)
        en = dsh_fetching.simplify_search_query(
            '"FOMC" statement, October 28 2026 target range?? extra words',
        )
        self.assertEqual(len(en.split()), 6)
        self.assertNotIn('"', en)
        self.assertNotIn(",", en)
        self.assertEqual(dsh_fetching.simplify_search_query("--- ?? !!"), "")

    def test_empty_result_degrades_once_and_returns_hits(self):
        q = "“国务院办公厅”关于2026年部分节假日安排的通知？"
        simplified = dsh_fetching.simplify_search_query(q)
        baidu_queries = []
        hit = {
            "title": "国务院办公厅关于2026年部分节假日安排的通知",
            "url": "https://www.gov.cn/zhengce/2026holiday.htm",
            "snippet": "国务院办公厅关于2026年部分节假日安排的通知全文。",
            "source": "baidu",
        }

        def fake_baidu(query, *args, **kwargs):
            baidu_queries.append(query)
            if query == simplified:
                return [hit]
            return []

        with tempfile.TemporaryDirectory() as td:
            fetch = _executor(td)
            with mock.patch.object(settings, "search_query_degrade_enabled", True), \
                    mock.patch.object(dsh_fetching, "plugin_search_jobs", return_value=[]), \
                    mock.patch.object(dsh_fetching, "baidu_search", side_effect=fake_baidu), \
                    mock.patch.object(dsh_fetching, "bing_search", return_value=[]), \
                    mock.patch.object(dsh_fetching, "toutiao_search", return_value=[]), \
                    mock.patch.object(dsh_fetching, "so360_search", return_value=[]), \
                    mock.patch.object(dsh_fetching, "wikipedia_search", return_value=[]):
                out = fetch.web_search({"query": q})
        self.assertIn("https://www.gov.cn/zhengce/2026holiday.htm", out)
        self.assertIn(f"Query: {q} (degraded: {simplified})", out)
        self.assertEqual(baidu_queries.count(q), 1)
        self.assertEqual(baidu_queries.count(simplified), 1)

    def test_empty_and_degraded_still_empty_returns_original_with_log(self):
        q = "“完全不存在的结果词”测试？？"
        simplified = dsh_fetching.simplify_search_query(q)
        baidu_queries = []

        def fake_baidu(query, *args, **kwargs):
            baidu_queries.append(query)
            return []

        with tempfile.TemporaryDirectory() as td:
            fetch = _executor(td)
            with mock.patch.object(settings, "search_query_degrade_enabled", True), \
                    mock.patch.object(dsh_fetching, "log") as log_mock, \
                    mock.patch.object(dsh_fetching, "plugin_search_jobs", return_value=[]), \
                    mock.patch.object(dsh_fetching, "baidu_search", side_effect=fake_baidu), \
                    mock.patch.object(dsh_fetching, "bing_search", return_value=[]), \
                    mock.patch.object(dsh_fetching, "toutiao_search", return_value=[]), \
                    mock.patch.object(dsh_fetching, "so360_search", return_value=[]), \
                    mock.patch.object(dsh_fetching, "wikipedia_search", return_value=[]):
                out = fetch.web_search({"query": q})
            log_text = "\n".join(str(c.args[0]) if c.args else "" for c in log_mock.call_args_list)
        self.assertIn(f"Query: {q}", out)
        self.assertIn("(no results from available search providers)", out)
        self.assertEqual(baidu_queries.count(q), 1)
        self.assertEqual(baidu_queries.count(simplified), 1)
        self.assertEqual(len(baidu_queries), 2)
        self.assertIn("search query degraded", log_text)

    def test_low_relevance_degrades_and_returns_relevant_hits(self):
        q = "FOMC statement October 28 2026 target range"
        simplified = dsh_fetching.simplify_search_query(q)
        bing_queries = []
        irrelevant = {
            "title": "Completely unrelated novel recommendation",
            "url": "https://example.com/unrelated",
            "snippet": "Nothing to do with the query.",
            "source": "bing",
        }
        relevant = {
            "title": "FOMC statement target range decision",
            "url": "https://www.federalreserve.gov/monetarypolicy/fomc.htm",
            "snippet": "FOMC statement October 28 2026 target range.",
            "source": "bing",
        }

        def fake_bing(query, *args, **kwargs):
            bing_queries.append(query)
            if query == simplified:
                return [relevant]
            return [irrelevant]

        with tempfile.TemporaryDirectory() as td:
            fetch = _executor(td)
            with mock.patch.object(settings, "search_query_degrade_enabled", True), \
                    mock.patch.object(dsh_fetching, "plugin_search_jobs", return_value=[]), \
                    mock.patch.object(dsh_fetching, "baidu_search", return_value=[]), \
                    mock.patch.object(dsh_fetching, "bing_search", side_effect=fake_bing), \
                    mock.patch.object(dsh_fetching, "wikipedia_search", return_value=[]):
                out = fetch.web_search({"query": q})
        self.assertIn("https://www.federalreserve.gov/monetarypolicy/fomc.htm", out)
        self.assertIn(f"Query: {q} (degraded: {simplified})", out)
        self.assertEqual(bing_queries.count(q), 1)
        self.assertEqual(bing_queries.count(simplified), 1)

    def test_switch_off_skips_degrade_retry(self):
        q = "“国务院办公厅”关于2026年部分节假日安排的通知？"
        baidu_queries = []

        def fake_baidu(query, *args, **kwargs):
            baidu_queries.append(query)
            return []

        with tempfile.TemporaryDirectory() as td:
            fetch = _executor(td)
            with mock.patch.object(settings, "search_query_degrade_enabled", False), \
                    mock.patch.object(dsh_fetching, "plugin_search_jobs", return_value=[]), \
                    mock.patch.object(dsh_fetching, "baidu_search", side_effect=fake_baidu), \
                    mock.patch.object(dsh_fetching, "bing_search", return_value=[]), \
                    mock.patch.object(dsh_fetching, "toutiao_search", return_value=[]), \
                    mock.patch.object(dsh_fetching, "so360_search", return_value=[]), \
                    mock.patch.object(dsh_fetching, "wikipedia_search", return_value=[]):
                out = fetch.web_search({"query": q})
        self.assertEqual(baidu_queries, [q])
        self.assertIn("(no results from available search providers)", out)

    def test_already_simple_query_does_not_retry_itself(self):
        q = "FOMC"
        bing_queries = []

        def fake_bing(query, *args, **kwargs):
            bing_queries.append(query)
            return []

        with tempfile.TemporaryDirectory() as td:
            fetch = _executor(td)
            with mock.patch.object(settings, "search_query_degrade_enabled", True), \
                    mock.patch.object(dsh_fetching, "plugin_search_jobs", return_value=[]), \
                    mock.patch.object(dsh_fetching, "baidu_search", return_value=[]), \
                    mock.patch.object(dsh_fetching, "bing_search", side_effect=fake_bing), \
                    mock.patch.object(dsh_fetching, "wikipedia_search", return_value=[]):
                out = fetch.web_search({"query": q})
        self.assertEqual(bing_queries, [q])
        self.assertIn("(no results from available search providers)", out)


if __name__ == "__main__":
    unittest.main()