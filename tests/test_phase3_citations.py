import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

AGENT_DIR = Path(__file__).resolve().parents[1]
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from dsh import loop as dsh_loop  # noqa: E402
from dsh.config import settings as dsh_settings  # noqa: E402
from scripts import report_metrics as rm  # noqa: E402


class CitationAnswerTests(unittest.TestCase):
    def test_clean_final_answer_strips_tail_evidence_marker(self):
        from dsh.answer import clean_final_answer, extract_evidence_marker

        prompt = "只输出答案。"
        self.assertEqual(extract_evidence_marker("42 [EVIDENCE: 1,3]"), ["E1", "E3"])
        self.assertEqual(extract_evidence_marker("42 [EVIDENCE: E2, E4]"), ["E2", "E4"])
        self.assertEqual(extract_evidence_marker("42"), [])
        self.assertEqual(clean_final_answer("42 [EVIDENCE: 1,3]", prompt), clean_final_answer("42", prompt))
        self.assertEqual(clean_final_answer("42 [EVIDENCE: 1,3]", prompt), "42")
        self.assertEqual(clean_final_answer("a→b", prompt), "a→b")

    def _run_flow(self, replies, prompt, file_text, env_extra=None):
        calls = []

        def fake_call(base_url, key, model, messages, **kwargs):
            calls.append(messages)
            return replies[min(len(calls) - 1, len(replies) - 1)]

        env = {
            "HB_PLAN": "0",
            "HB_VERIFY": "0",
            "HB_REFLECTION": "0",
            "HB_SAMPLES": "1",
            "HB_MODEL_ROUTING": "0",
            "HB_EVIDENCE_STORE": "1",
            "HB_CITATIONS": "1",
        }
        if env_extra:
            env.update(env_extra)
        with tempfile.TemporaryDirectory() as td:
            old = os.getcwd()
            os.chdir(td)
            Path("data.txt").write_text(file_text, encoding="utf-8")
            debug_dir = Path(td) / "debug"
            env["HB_AGENT_DEBUG_DIR"] = str(debug_dir)
            try:
                dsh_settings.started = time.time()
                with mock.patch.object(dsh_loop, "discover_model", return_value="fake-model"), \
                        mock.patch.object(dsh_loop, "log", lambda *a, **k: None), \
                        mock.patch.object(dsh_loop, "call_model", side_effect=fake_call), \
                        mock.patch.object(dsh_settings, "strict_sandbox", False), \
                        mock.patch.dict(os.environ, env):
                    answer, _outputs, _trace, gate = dsh_loop.run_agent("http://unused", "key", prompt)
                debug_snapshot = {}
                if debug_dir.is_dir():
                    for p in debug_dir.iterdir():
                        if p.is_file():
                            debug_snapshot[p.name] = p.read_text(encoding="utf-8", errors="replace")
                return answer, gate, calls, debug_snapshot
            finally:
                os.chdir(old)

    def _tool_msg(self):
        return {
            "content": "",
            "tool_calls": [{
                "id": "call_1",
                "type": "function",
                "function": {"name": "read_file", "arguments": json.dumps({"path": "data.txt"})},
            }],
        }

    def test_structured_valid_citation_recorded(self):
        final = {
            "content": json.dumps({"answer": "zeta", "evidence_ids": ["E1"], "unsupported_fields": []}),
            "tool_calls": [],
        }
        answer, gate, _calls, debug = self._run_flow(
            [self._tool_msg(), final],
            "读取 data.txt 回答文件中的单词，只输出该单词。",
            "alpha beta zeta",
        )
        self.assertEqual(answer, "zeta")
        self.assertTrue(gate["ok"], gate)
        self.assertEqual(gate["answer_evidence_ids"], ["E1"])
        self.assertEqual(gate["evidence_coverage"], 1.0)
        self.assertNotIn("uncited_answer", gate.get("warnings") or [])
        self.assertIn("evidence_store.json", debug)
        store = json.loads(debug["evidence_store.json"])
        self.assertEqual(store["total"], len(store["entries"]))
        self.assertTrue(any(k.startswith("summary_") for k in debug))
        # Summary records evidence total/shown.
        summary_name = next(k for k in debug if k.startswith("summary_"))
        summary = json.loads(debug[summary_name])
        self.assertEqual(summary["evidence_total"], len(store["entries"]))
        self.assertGreaterEqual(summary["evidence_shown"], 1)

    def test_uncited_and_unknown_ids_warn_without_rejecting(self):
        cases = [
            (["E999"], "finalizer_unknown_evidence_id"),
            ([], "uncited_answer"),
        ]
        for ids, expected_warning in cases:
            final = {
                "content": json.dumps({"answer": "zeta", "evidence_ids": ids, "unsupported_fields": []}),
                "tool_calls": [],
            }
            answer, gate, calls, _debug = self._run_flow(
                [self._tool_msg(), final],
                "读取 data.txt 回答文件中的单词，只输出该单词。",
                "alpha beta zeta",
                env_extra={"HB_CITATIONS": "0"},
            )
            self.assertEqual(answer, "zeta")
            self.assertTrue(gate["ok"], gate)
            self.assertIn(expected_warning, gate.get("warnings") or [])
            self.assertEqual(gate.get("answer_evidence_ids"), [])
            self.assertEqual(gate.get("evidence_coverage"), 0.0)
            # No gate retry call after the rejected-looking envelope.
            self.assertEqual(len(calls), 2)

    def test_tail_marker_unstructured_flow_strips_and_records(self):
        answer, gate, calls, _debug = self._run_flow(
            [self._tool_msg(), {"content": "zeta [EVIDENCE: 1]", "tool_calls": []}],
            "读取 data.txt 回答文件中的单词，只输出该单词。",
            "alpha beta zeta",
        )
        self.assertEqual(answer, "zeta")
        self.assertTrue(gate["ok"], gate)
        self.assertEqual(gate["answer_evidence_ids"], ["E1"])
        self.assertEqual(gate["evidence_coverage"], 1.0)
        # One research tool call + one final assistant message; no gate retry.
        self.assertEqual(len(calls), 2)

    def test_env_off_no_evidence_store_file(self):
        answer, gate, calls, debug = self._run_flow(
            [self._tool_msg(), {"content": "zeta", "tool_calls": []}],
            "读取 data.txt 回答文件中的单词，只输出该单词。",
            "alpha beta zeta",
            env_extra={"HB_EVIDENCE_STORE": "0"},
        )
        self.assertEqual(answer, "zeta")
        self.assertNotIn("evidence_store.json", debug)


class CitationMetricsTests(unittest.TestCase):
    def test_report_metrics_citation_fields_and_markdown(self):
        raw = [
            {"id": "a", "category": "web", "answer": "x", "truth": "x",
             "answer_evidence_ids": ["E1"], "evidence_coverage": 1.0,
             "evidence_total": 2, "evidence_shown": 2},
            {"id": "b", "category": "web", "answer": "x", "truth": "x",
             "answer_evidence_ids": [], "evidence_coverage": 0.0,
             "evidence_total": 1, "evidence_shown": 1},
        ]
        records = rm.normalize_records(raw, {})
        metrics = rm.compute_metrics(records)
        self.assertAlmostEqual(metrics["primary"]["cited_evidence_rate"], 0.5)
        self.assertEqual(metrics["primary"]["uncited_answers"], 1)
        self.assertEqual(metrics["citations"]["cited_answers"], 1)
        self.assertEqual(metrics["citations"]["uncited_answers"], 1)
        md = rm.format_markdown(metrics)
        self.assertIn("Evidence citations", md)
        self.assertIn("cited_evidence_rate", md)


if __name__ == "__main__":
    unittest.main()