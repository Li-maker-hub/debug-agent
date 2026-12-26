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
from dsh.agent_contract import (  # noqa: E402
    parse_finalizer_output,
    validate_finalizer_payload,
)


class StructuredFinalizerPayloadTests(unittest.TestCase):
    def test_valid_envelope_parses_and_validates(self):
        payload = parse_finalizer_output(json.dumps({
            "answer": "伦敦",
            "evidence_ids": ["E1"],
            "unsupported_fields": [],
        }))
        self.assertTrue(payload["structured"])
        self.assertEqual(payload["answer"], "伦敦")
        self.assertEqual(payload["evidence_ids"], ["E1"])
        self.assertEqual(validate_finalizer_payload(payload, ["E1"]), [])

    def test_unknown_evidence_id_and_wrong_types_are_rejected(self):
        payload = parse_finalizer_output(json.dumps({
            "answer": "伦敦",
            "evidence_ids": ["E404"],
            "unsupported_fields": [],
        }))
        self.assertIn(
            "finalizer_unknown_evidence_id",
            validate_finalizer_payload(payload, ["E1"]),
        )
        bad = parse_finalizer_output(
            '{"answer": 2, "evidence_ids": ["E1"], "unsupported_fields": []}'
        )
        self.assertIn(
            "finalizer_answer_not_string",
            validate_finalizer_payload(bad, ["E1"]),
        )
        bad_ids = parse_finalizer_output(
            '{"answer": "x", "evidence_ids": "E1", "unsupported_fields": []}'
        )
        self.assertIn(
            "finalizer_evidence_ids_type",
            validate_finalizer_payload(bad_ids, ["E1"]),
        )
        missing = parse_finalizer_output(
            '{"answer": "x", "evidence_ids": ["E1"]}'
        )
        self.assertIn(
            "finalizer_schema_missing_keys",
            validate_finalizer_payload(missing, ["E1"]),
        )

    def test_plain_json_answer_is_not_misread_as_envelope(self):
        payload = parse_finalizer_output('{"answer": 2}')
        self.assertFalse(payload["structured"])
        self.assertEqual(payload["answer"], '{"answer": 2}')


class StructuredFinalizerFlowTests(unittest.TestCase):
    def _run(self, replies, prompt, file_text):
        calls = []

        def fake_call(base_url, key, model, messages, **kwargs):
            calls.append(messages)
            return replies[min(len(calls) - 1, len(replies) - 1)]

        with tempfile.TemporaryDirectory() as td:
            old = os.getcwd()
            os.chdir(td)
            Path("data.txt").write_text(file_text, encoding="utf-8")
            try:
                dsh_settings.started = time.time()
                debug_dir = Path(td) / "debug"
                with mock.patch.object(dsh_loop, "discover_model", return_value="fake-model"), \
                        mock.patch.object(dsh_loop, "log", lambda *a, **k: None), \
                        mock.patch.object(dsh_loop, "call_model", side_effect=fake_call), \
                        mock.patch.object(dsh_settings, "strict_sandbox", False), \
                        mock.patch.dict(os.environ, {"HB_AGENT_DEBUG_DIR": str(debug_dir)}):
                    answer, _outputs, _trace, gate = dsh_loop.run_agent("http://unused", "key", prompt)
                return answer, gate, calls
            finally:
                os.chdir(old)

    def test_structured_answer_accepted_without_lexical_overlap(self):
        tool_msg = {
            "content": "",
            "tool_calls": [{
                "id": "call_1",
                "type": "function",
                "function": {"name": "read_file", "arguments": json.dumps({"path": "data.txt"})},
            }],
        }
        process_msg = {"content": "让我先搜索一下相关资料。", "tool_calls": []}
        final_msg = {
            "content": json.dumps({
                "answer": "zeta",
                "evidence_ids": ["E1"],
                "unsupported_fields": [],
            }),
            "tool_calls": [],
        }
        answer, gate, _calls = self._run(
            [tool_msg, process_msg, final_msg],
            "读取 data.txt 并回答文件中的单词。只输出该单词。",
            "官方未披露 alpha alpha",
        )
        self.assertEqual(answer, "zeta")
        self.assertTrue(gate["ok"], gate)
        self.assertTrue(gate["structured_finalizer"])
        self.assertEqual(gate["evidence_ids"], ["E1"])

    def test_unknown_evidence_id_triggers_gate_retry(self):
        tool_msg = {
            "content": "",
            "tool_calls": [{
                "id": "call_1",
                "type": "function",
                "function": {"name": "read_file", "arguments": json.dumps({"path": "data.txt"})},
            }],
        }
        process_msg = {"content": "让我先搜索一下相关资料。", "tool_calls": []}
        bad_final = {
            "content": json.dumps({
                "answer": "zeta",
                "evidence_ids": ["E999"],
                "unsupported_fields": [],
            }),
            "tool_calls": [],
        }
        good_final = {
            "content": json.dumps({
                "answer": "zeta",
                "evidence_ids": ["E1"],
                "unsupported_fields": [],
            }),
            "tool_calls": [],
        }
        answer, gate, calls = self._run(
            [tool_msg, process_msg, bad_final, good_final],
            "读取 data.txt 并回答文件中的单词。只输出该单词。",
            "alpha alpha alpha",
        )
        self.assertEqual(answer, "zeta")
        self.assertTrue(gate["ok"], gate)
        self.assertGreaterEqual(len(calls), 4)
        retry_prompt = calls[3][-1]["content"]
        self.assertIn("finalizer_unknown_evidence_id", retry_prompt)


if __name__ == "__main__":
    unittest.main()