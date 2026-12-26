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


if __name__ == "__main__":
    unittest.main()