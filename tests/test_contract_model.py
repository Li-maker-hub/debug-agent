"""Tests for the model-first output contract turn (P1-1)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dsh import loop as dsh_loop  # noqa: E402
from dsh.config import settings as dsh_settings  # noqa: E402
from dsh.agent_contract import (
    OutputContract,
    contract_needs_model,
    derive_output_contract,
    parse_model_contract_response,
    validate_model_contract_payload,
)
from dsh.prompts import CONTRACT_PROMPT


class ModelContractParsingTests(unittest.TestCase):
    def test_valid_payload_overrides_heuristic_contract(self):
        prompt = "请写一份分析报告。"
        self.assertEqual(derive_output_contract(prompt).mode, "structured")
        raw = json.dumps({
            "mode": "concise",
            "numeric_only": False,
            "multi_field": False,
            "target_unit": "kg",
        })
        contract, errors = parse_model_contract_response(raw, prompt)
        self.assertEqual(errors, [])
        self.assertIsNotNone(contract)
        assert contract is not None
        self.assertEqual(contract.mode, "concise")
        self.assertFalse(contract.numeric_only)
        self.assertEqual(contract.target_unit, "kg")

    def test_model_payload_preserves_prompt_format_shape(self):
        prompt = "仅输出 HH:MM：活动开始时间。"
        raw = json.dumps({
            "mode": "concise", "numeric_only": True,
            "multi_field": False, "target_unit": None,
        })
        contract, errors = parse_model_contract_response(raw, prompt)
        self.assertEqual(errors, [])
        self.assertIsNotNone(contract)
        assert contract is not None
        self.assertEqual(contract.format_shape, "HH:MM")

    def test_invalid_json_and_enum_are_rejected(self):
        self.assertIsNone(parse_model_contract_response("not json", "q")[0])
        self.assertIn(
            "contract_invalid_mode",
            validate_model_contract_payload({
                "mode": "essay",
                "numeric_only": False,
                "multi_field": False,
                "target_unit": None,
            }),
        )
        self.assertIn(
            "contract_invalid_numeric_only",
            validate_model_contract_payload({
                "mode": "concise",
                "numeric_only": 1,
                "multi_field": False,
                "target_unit": None,
            }),
        )
        self.assertIn(
            "contract_missing_keys",
            validate_model_contract_payload({"mode": "concise"}),
        )


class ContractConfidenceTests(unittest.TestCase):
    def test_simple_numeric_task_uses_fallback_without_contract_call(self):
        for prompt in (
            "计算 1 到 100 的和。只输出数字。",
            "只输出整数：活动参加人数。",
            "仅输出 HH:MM：活动开始时间。",
            "仅输出 YYYY-MM-DD：活动日期。",
        ):
            contract = derive_output_contract(prompt)
            needs_model, signals = contract_needs_model(prompt, contract)
            self.assertFalse(needs_model, prompt)
            self.assertEqual(signals, [], prompt)

    def test_ambiguous_format_signals_trigger_contract_call(self):
        for prompt in (
            "请输出 JSON 结果。",
            "甲地和乙地分别是什么？",
            "请按照要求的格式输出结果。",
            "只输出整理后的结论。",
        ):
            needs_model, signals = contract_needs_model(prompt)
            self.assertTrue(needs_model, prompt)
            self.assertTrue(signals, prompt)

    def test_english_format_and_semantic_signals_trigger_contract_call(self):
        cases = {
            "Return the result in JSON.": "json_format",
            "Format: name | score": "format_template",
            "Output exactly `ALPHA BRAVO`.": "format_template",
            "Respond with the field names: alpha, bravo.": "multi_field_distribution",
            "Respond with the result in JSON.": "json_format",
            "Respond with exactly three fields: alpha | bravo | charlie.": "format_template",
            "Output only a summary of the findings.": "only_output_ambiguous",
            "Answer only the final conclusion.": "only_output_ambiguous",
        }
        for prompt, expected_signal in cases.items():
            needs_model, signals = contract_needs_model(prompt)
            self.assertTrue(needs_model, prompt)
            self.assertIn(expected_signal, signals, prompt)

        for prompt in (
            "Respond with only the number.",
            "Answer only the number.",
            "Reply with only the integer.",
        ):
            contract = derive_output_contract(prompt)
            needs_model, signals = contract_needs_model(prompt, contract)
            self.assertFalse(needs_model, prompt)
            self.assertEqual(signals, [], prompt)
            self.assertTrue(contract.numeric_only, prompt)

    def test_english_pure_single_value_output_only_uses_fallback(self):
        for prompt in (
            "Output only the number.",
            "Output only the integer.",
            "Output only the single line.",
            "Output only the uppercase plaintext.",
            "Answer only the total.",
        ):
            contract = derive_output_contract(prompt)
            needs_model, signals = contract_needs_model(prompt, contract)
            self.assertFalse(needs_model, prompt)
            self.assertEqual(signals, [], prompt)

    def test_fallback_field_conflict_triggers_contract_call(self):
        needs_model, signals = contract_needs_model(
            "题面",
            OutputContract(numeric_only=True, json_only=True, mode="json"),
        )
        self.assertTrue(needs_model)
        self.assertIn("mode_conflict_numeric", signals)


class ModelContractFlowTests(unittest.TestCase):
    def _run(self, prompt, fake_call):
        with tempfile.TemporaryDirectory() as td:
            old = os.getcwd()
            os.chdir(td)
            try:
                dsh_settings.started = __import__("time").time()
                debug_dir = Path(td) / "debug"
                with mock.patch.object(dsh_loop, "discover_model", return_value="fake-model"), \
                        mock.patch.object(dsh_loop, "log", lambda *a, **k: None), \
                        mock.patch.object(dsh_loop, "call_model", side_effect=fake_call), \
                        mock.patch.dict(os.environ, {"HB_AGENT_DEBUG_DIR": str(debug_dir)}):
                    answer, _outputs, _trace, gate = dsh_loop.run_agent("http://unused", "key", prompt)
                summaries = sorted(debug_dir.glob("summary_*.json"), key=lambda p: p.stat().st_mtime)
                summary = json.loads(summaries[-1].read_text(encoding="utf-8"))
                return answer, gate, summary
            finally:
                os.chdir(old)

    def test_model_contract_is_used_on_first_turn(self):
        prompt = "请写一份分析报告，并按照要求的格式输出。"
        calls = []

        def fake_call(base_url, key, model, messages, **kwargs):
            calls.append(messages)
            if len(calls) == 1:
                return {
                    "content": json.dumps({
                        "mode": "concise",
                        "numeric_only": False,
                        "multi_field": False,
                        "target_unit": "kg",
                    }),
                    "tool_calls": [],
                }
            if len(calls) == 2:
                return {"content": "7 kg", "tool_calls": []}
            return {
                "content": json.dumps({
                    "answer": "7 kg", "evidence_ids": [], "unsupported_fields": [],
                }),
                "tool_calls": [],
            }

        answer, gate, summary = self._run(prompt, fake_call)
        self.assertEqual(answer, "7 kg")
        self.assertTrue(gate["ok"], gate)
        self.assertEqual(calls[0][0]["content"], CONTRACT_PROMPT)
        self.assertEqual(summary["contract_source"], "model")
        self.assertEqual(summary["contract"]["mode"], "concise")
        self.assertEqual(summary["contract"]["target_unit"], "kg")
        phases = {c.get("phase") for c in summary["llm_calls"]}
        self.assertIn("contract", phases)
        self.assertIn("research", phases)

    def test_invalid_contract_falls_back_and_reuses_response(self):
        prompt = "请写一份分析报告，并按照要求的格式输出。"
        calls = []

        def fake_call(base_url, key, model, messages, **kwargs):
            calls.append(messages)
            if len(calls) == 1:
                return {"content": "42", "tool_calls": []}
            return {
                "content": json.dumps({
                    "answer": "42", "evidence_ids": [], "unsupported_fields": [],
                }),
                "tool_calls": [],
            }

        answer, gate, summary = self._run(prompt, fake_call)
        self.assertEqual(answer, "42")
        self.assertTrue(gate["ok"], gate)
        self.assertEqual(summary["contract_source"], "fallback")
        self.assertEqual(summary["contract"]["mode"], "structured")
        self.assertEqual(len(calls), 1)
        phases = [c.get("phase") for c in summary["llm_calls"]]
        self.assertNotIn("contract", phases)
        self.assertIn("research", phases)

    def test_budget_guard_skips_contract_model_turn(self):
        prompt = "请写一份分析报告，并按照要求的格式输出。"
        calls = []

        def fake_call(base_url, key, model, messages, **kwargs):
            calls.append(messages)
            if len(calls) == 1:
                return {"content": "42", "tool_calls": []}
            return {
                "content": json.dumps({
                    "answer": "42", "evidence_ids": [], "unsupported_fields": [],
                }),
                "tool_calls": [],
            }

        with mock.patch.object(dsh_settings, "hard_deadline_seconds", 40):
            answer, gate, summary = self._run(prompt, fake_call)
        self.assertEqual(answer, "42")
        self.assertTrue(gate["ok"], gate)
        self.assertNotEqual(calls[0][0]["content"], CONTRACT_PROMPT)
        self.assertEqual(summary["contract_source"], "fallback")
        self.assertEqual(summary["contract_skipped"], "budget")
        self.assertNotIn("contract", [c.get("phase") for c in summary["llm_calls"]])

    def test_simple_task_skips_contract_model_turn(self):
        prompt = "请直接回答：1+2 的结果，只输出数字。"
        calls = []

        def fake_call(base_url, key, model, messages, **kwargs):
            calls.append(messages)
            return {"content": "3", "tool_calls": []}

        answer, gate, summary = self._run(prompt, fake_call)
        self.assertEqual(answer, "3")
        self.assertTrue(gate["ok"], gate)
        self.assertEqual(len(calls), 1)
        self.assertEqual(summary["contract_source"], "fallback")
        phases = [c.get("phase") for c in summary["llm_calls"]]
        self.assertNotIn("contract", phases)
        self.assertEqual(phases, ["research"])


if __name__ == "__main__":
    unittest.main()