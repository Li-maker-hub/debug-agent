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
from dsh.answer import auto_cite_evidence, citations_enabled  # noqa: E402
from dsh.config import settings as dsh_settings  # noqa: E402


class AutoCitationTests(unittest.TestCase):
    def test_auto_cite_unit_conservative_rules(self):
        entries = [
            {"id": "E1", "source": "run_python", "quote": "result=42"},
            {"id": "E2", "source": "web_fetch", "quote": "The capital is Paris."},
            {"id": "E3", "source": "run_python", "quote": "northgate"},
        ]
        self.assertEqual(auto_cite_evidence("42", entries), ["E1"])
        self.assertEqual(auto_cite_evidence("Paris", entries), ["E2"])
        # Must not match a substring inside a longer word ("gate" in northgate).
        self.assertEqual(auto_cite_evidence("gate", entries), [])
        self.assertEqual(auto_cite_evidence("无法确定", entries), [])
        self.assertEqual(auto_cite_evidence("3.20", [{"id": "E4", "quote": "3.2"}]), ["E4"])

    def _run_flow(self, replies, prompt, file_text, env_extra=None):
        calls = []

        def fake_call(base_url, key, model, messages, **kwargs):
            calls.append(messages)
            return replies[min(len(calls) - 1, len(replies) - 1)]

        env = {
            "HB_PLAN": "0", "HB_VERIFY": "0", "HB_REFLECTION": "0",
            "HB_SAMPLES": "1", "HB_MODEL_ROUTING": "0",
            "HB_EVIDENCE_STORE": "1", "HB_CITATIONS": "1",
        }
        if env_extra:
            env.update(env_extra)
        with tempfile.TemporaryDirectory() as td:
            old = os.getcwd()
            os.chdir(td)
            Path("data.txt").write_text(file_text, encoding="utf-8")
            env["HB_AGENT_DEBUG_DIR"] = str(Path(td) / "debug")
            try:
                dsh_settings.started = time.time()
                with mock.patch.object(dsh_loop, "discover_model", return_value="fake-model"), \
                        mock.patch.object(dsh_loop, "log", lambda *a, **k: None), \
                        mock.patch.object(dsh_loop, "call_model", side_effect=fake_call), \
                        mock.patch.object(dsh_settings, "strict_sandbox", False), \
                        mock.patch.dict(os.environ, env):
                    answer, _out, _trace, gate = dsh_loop.run_agent("http://unused", "key", prompt)
                return answer, gate, calls
            finally:
                os.chdir(old)

    def _tool_msg(self):
        return {
            "content": "",
            "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": "read_file", "arguments": json.dumps({"path": "data.txt"})},
            }],
        }

    def test_direct_answer_auto_maps_evidence_id(self):
        answer, gate, _calls = self._run_flow(
            [self._tool_msg(), {"content": "zeta", "tool_calls": []}],
            "读取 data.txt 回答文件中的单词，只输出该单词。",
            "alpha beta zeta",
        )
        self.assertEqual(answer, "zeta")
        self.assertTrue(gate["ok"], gate)
        self.assertEqual(gate["answer_evidence_ids"], ["E1"])
        self.assertEqual(gate["evidence_coverage"], 1.0)
        self.assertEqual(gate["citation_source"], "auto")
        self.assertNotIn("uncited_answer", gate.get("warnings") or [])

    def test_direct_answer_no_match_stays_uncited(self):
        answer, gate, _calls = self._run_flow(
            [self._tool_msg(), {"content": "omega", "tool_calls": []}],
            "读取 data.txt 回答文件中的单词，只输出该单词。",
            "alpha beta zeta",
        )
        self.assertEqual(answer, "omega")
        self.assertTrue(gate["ok"], gate)
        self.assertEqual(gate["answer_evidence_ids"], [])
        self.assertEqual(gate["evidence_coverage"], 0.0)
        self.assertIn("uncited_answer", gate.get("warnings") or [])

    def test_structured_explicit_citation_survives(self):
        final = {"content": json.dumps({
            "answer": "zeta", "evidence_ids": ["E1"], "unsupported_fields": [],
        }), "tool_calls": []}
        answer, gate, _calls = self._run_flow(
            [self._tool_msg(), final],
            "读取 data.txt 回答文件中的单词，只输出该单词。",
            "alpha beta zeta",
        )
        self.assertEqual(answer, "zeta")
        self.assertEqual(gate["answer_evidence_ids"], ["E1"])
        self.assertEqual(gate["citation_source"], "explicit")

    def test_citations_switch_off_restores_uncited(self):
        answer, gate, _calls = self._run_flow(
            [self._tool_msg(), {"content": "zeta", "tool_calls": []}],
            "读取 data.txt 回答文件中的单词，只输出该单词。",
            "alpha beta zeta",
            env_extra={"HB_CITATIONS": "0"},
        )
        self.assertEqual(answer, "zeta")
        self.assertEqual(gate["answer_evidence_ids"], [])
        self.assertEqual(gate["evidence_coverage"], 0.0)
        self.assertIn("uncited_answer", gate.get("warnings") or [])
        with mock.patch.dict(os.environ, {"HB_CITATIONS": "0"}):
            self.assertFalse(citations_enabled())


class ToolErrorVerifierHardeningTests(unittest.TestCase):
    def test_answer_is_tool_error_detects_sandbox_failure_text(self):
        from dsh.answer import answer_is_tool_error

        failed = [
            "a\nb\nTraceback (most recent call last):\n"
            "  File \"<string>\", line 77\n"
            "PermissionError: strict sandbox blocked path: ..\n"
        ]
        self.assertTrue(answer_is_tool_error("PermissionError: strict sandbox blocked path: ..", failed))
        self.assertTrue(answer_is_tool_error("TOOL ERROR (run_python): permission denied", [
            "TOOL ERROR (run_python): permission denied while writing",
        ]))
        self.assertFalse(answer_is_tool_error("42", failed))
        self.assertFalse(answer_is_tool_error("zeta", failed))
        self.assertFalse(answer_is_tool_error("PermissionError in a story", failed))

    def test_gate_rejects_candidate_copied_from_failed_tool_and_finalizer_recovers(self):
        calls = []

        def fake_call(base_url, key, model, messages, **kwargs):
            calls.append(messages)
            if len(calls) == 1:
                return {
                    "content": "",
                    "tool_calls": [{
                        "id": "call_1", "type": "function",
                        "function": {"name": "read_file", "arguments": json.dumps({"path": "missing.txt"})},
                    }],
                }
            if len(calls) == 2:
                return {"content": "ERROR: no such file: missing.txt", "tool_calls": []}
            return {"content": "zeta", "tool_calls": []}

        env = {
            "HB_PLAN": "0", "HB_VERIFY": "0", "HB_REFLECTION": "0",
            "HB_SAMPLES": "1", "HB_MODEL_ROUTING": "0",
            "HB_EVIDENCE_STORE": "1", "HB_CITATIONS": "1",
        }
        with tempfile.TemporaryDirectory() as td:
            old = os.getcwd()
            os.chdir(td)
            Path("data.txt").write_text("alpha beta zeta", encoding="utf-8")
            env["HB_AGENT_DEBUG_DIR"] = str(Path(td) / "debug")
            try:
                dsh_settings.started = time.time()
                with mock.patch.object(dsh_loop, "discover_model", return_value="fake-model"), \
                        mock.patch.object(dsh_loop, "log", lambda *a, **k: None), \
                        mock.patch.object(dsh_loop, "call_model", side_effect=fake_call), \
                        mock.patch.object(dsh_settings, "strict_sandbox", False), \
                        mock.patch.dict(os.environ, env):
                    answer, _out, _trace, gate = dsh_loop.run_agent(
                        "http://unused", "key", "只回答一个单词。",
                    )
                self.assertEqual(answer, "zeta")
                self.assertTrue(gate["ok"], gate)
                self.assertGreaterEqual(len(calls), 3)
                rejected = gate.get("rejected_candidates") or []
                self.assertTrue(any(
                    "answer_is_tool_error" in (r.get("reasons") or []) for r in rejected
                ), rejected)
            finally:
                os.chdir(old)

    def _prepared_loop(self, prompt="只输出数字。"):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        old = os.getcwd()
        os.chdir(td.name)
        self.addCleanup(os.chdir, old)
        loop = dsh_loop.AgentLoop("http://unused", "key", prompt)
        with mock.patch.object(dsh_loop, "discover_model", return_value="fake-model"), \
                mock.patch.object(dsh_loop, "log", lambda *a, **k: None):
            loop.prepare()
        loop.state.hard_deadline = time.time() + 60.0
        loop.state.soft_deadline = time.time() + 120.0
        self.addCleanup(loop.state.trace.close)
        return loop

    def test_verify_skips_when_remaining_budget_under_8s(self):
        loop = self._prepared_loop()
        loop.state.answer = "4"
        loop.state.hard_deadline = time.time() + 7.0
        with mock.patch.object(dsh_loop, "call_model") as called:
            report = loop._verify_candidate("4", "label=hard")
        called.assert_not_called()
        self.assertEqual(report["verdict"], "skipped_budget")

    def test_verify_retries_once_on_empty_or_invalid_json(self):
        loop = self._prepared_loop()
        loop.state.answer = "4"
        bad = {"content": "", "tool_calls": []}
        good = {"content": json.dumps({
            "verdict": "pass", "issues": [], "corrected": None,
        }), "tool_calls": []}
        with mock.patch.object(dsh_loop, "call_model", side_effect=[bad, good]) as called:
            report = loop._verify_candidate("4", "label=hard")
        self.assertEqual(called.call_count, 2)
        self.assertEqual(report["verdict"], "pass")
        self.assertEqual(report["attempts"], 2)
        self.assertEqual(called.call_args_list[1].kwargs.get("max_tokens"), 2048)


if __name__ == "__main__":
    unittest.main()