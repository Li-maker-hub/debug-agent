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
from dsh.agent_contract import (  # noqa: E402
    OutputContract,
    derive_output_contract,
    is_arrow_numeric_like,
    normalize_arrow_numeric_answer,
    prompt_requires_arrow_output,
    validate_answer,
)
from dsh.config import settings as dsh_settings  # noqa: E402


class ArrowNumericNormalizationTests(unittest.TestCase):
    def setUp(self):
        self.numeric_contract = derive_output_contract("只输出数字，不要解释。")
        self.assertTrue(self.numeric_contract.numeric_only)

    def test_generic_arrow_samples_normalize_to_right_side(self):
        self.assertEqual(
            normalize_arrow_numeric_answer("10→20", self.numeric_contract),
            ("20", True),
        )
        self.assertEqual(
            normalize_arrow_numeric_answer("甲->3.5", self.numeric_contract),
            ("3.5", True),
        )
        self.assertEqual(
            normalize_arrow_numeric_answer("x=>1,234", self.numeric_contract),
            ("1,234", True),
        )
        self.assertEqual(
            normalize_arrow_numeric_answer("orig -> mid -> 42", self.numeric_contract),
            ("42", True),
        )

    def test_non_numeric_or_non_arrow_unchanged(self):
        self.assertEqual(normalize_arrow_numeric_answer("a→b", self.numeric_contract), ("a→b", False))
        self.assertEqual(normalize_arrow_numeric_answer("42", self.numeric_contract), ("42", False))
        self.assertEqual(normalize_arrow_numeric_answer("a > 3", self.numeric_contract), ("a > 3", False))
        self.assertEqual(
            normalize_arrow_numeric_answer("甲->3.5", derive_output_contract("解释一下。")),
            ("甲->3.5", False),
        )
        self.assertEqual(
            normalize_arrow_numeric_answer("line1\n1→2", self.numeric_contract),
            ("line1\n1→2", False),
        )

    def test_arrow_format_prompt_preserves_required_pair(self):
        prompt = (
            "请先查原值，再查勘误后的数值；输出格式为“原值→更正后数值”，"
            "只输出数字，中间用全角右箭头“→”连接，只输出这一项。"
        )
        contract = OutputContract(numeric_only=True, mode="concise")
        self.assertTrue(prompt_requires_arrow_output(prompt))
        self.assertTrue(is_arrow_numeric_like("172→156"))
        self.assertFalse(is_arrow_numeric_like("172→abc"))
        # Prompt explicitly requires this exact arrow format: preserve it.
        self.assertEqual(
            normalize_arrow_numeric_answer("172→156", contract, prompt),
            ("172→156", False),
        )
        check = validate_answer("172→156", contract, prompt_for_contract=prompt)
        self.assertTrue(check["ok"], check)
        # Without the arrow-format prompt context, generic numeric-only still rejects it.
        check_plain = validate_answer("172→156", self.numeric_contract, prompt_for_contract="只输出数字。")
        self.assertIn("numeric_only_violated", check_plain["reasons"])


class ArrowNumericGateFlowTests(unittest.TestCase):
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
                env = {
                    "HB_AGENT_DEBUG_DIR": str(debug_dir),
                    "HB_PLAN": "0",
                    "HB_VERIFY": "0",
                    "HB_REFLECTION": "0",
                    "HB_SAMPLES": "1",
                    "HB_MODEL_ROUTING": "0",
                }
                with mock.patch.object(dsh_loop, "discover_model", return_value="fake-model"), \
                        mock.patch.object(dsh_loop, "log", lambda *a, **k: None), \
                        mock.patch.object(dsh_loop, "call_model", side_effect=fake_call), \
                        mock.patch.object(dsh_settings, "strict_sandbox", False), \
                        mock.patch.dict(os.environ, env):
                    answer, _outputs, _trace, gate = dsh_loop.run_agent("http://unused", "key", prompt)
                return answer, gate, calls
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

    def test_generic_arrow_candidate_normalized_and_recorded(self):
        answer, gate, _calls = self._run(
            [self._tool_msg(), {"content": "原值甲->3.5", "tool_calls": []}],
            "读取 data.txt 并计算，只输出数字，不要解释。",
            "raw 3.5",
        )
        self.assertEqual(answer, "3.5")
        self.assertTrue(gate["ok"], gate)
        self.assertTrue(gate.get("arrow_numeric_normalized"))

    def test_prompt_required_arrow_format_preserved_and_accepted(self):
        prompt = (
            "读取 data.txt 中的原值和更正后数值；输出格式为“原值→更正后数值”，"
            "只输出数字，中间用全角右箭头“→”连接，只输出这一项。"
        )
        self.assertTrue(derive_output_contract(prompt).numeric_only)
        answer, gate, _calls = self._run(
            [self._tool_msg(), {"content": "172→156", "tool_calls": []}],
            prompt,
            "原值 172，更正后 156，只输出原值→更正后数值",
        )
        self.assertEqual(answer, "172→156")
        self.assertTrue(gate["ok"], gate)
        self.assertNotIn("numeric_only_violated", gate.get("reasons") or [])
        self.assertFalse(gate.get("arrow_numeric_normalized"))


if __name__ == "__main__":
    unittest.main()