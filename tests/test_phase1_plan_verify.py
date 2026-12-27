"""Phase 1 tests: planner, verifier, Best-of-N, routing and reflection."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from dsh import loop as dsh_loop
from dsh import plan_verify as pv
from dsh.answer import is_refusal_candidate
from dsh.agent_contract import derive_output_contract
from dsh.config import settings as dsh_settings
from dsh.memory import WorkingMemory
from dsh.prompts import PLANNER_PROMPT, REFUSAL_RESCUE_PROMPT, SAMPLE_JUDGE_PROMPT, VERIFIER_PROMPT


_ENV_KEYS = (
    "HB_PLAN", "HB_VERIFY", "HB_SAMPLES", "HB_SAMPLES_SCOPE", "HB_MODEL_ROUTING",
    "HB_MODEL_SMALL", "HB_MODEL_LARGE", "HB_REFLECTION",
    "HB_REFLECTION_MAX_ATTEMPTS", "HB_ROUTED_HARD_TIME_BONUS",
    "HB_ROUTED_HARD_ROUND_BONUS", "HB_VERIFY_REVISE_GUARD", "HB_REFUSAL_RESCUE",
)


class Phase1Base(unittest.TestCase):
    def setUp(self) -> None:
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        self.addCleanup(self._env.stop)
        for key in _ENV_KEYS + ("HB_AGENT_DEBUG_DIR",):
            os.environ.pop(key, None)

    def _run(self, prompt: str, fake_call, env=None):
        calls = []

        def wrapped(base_url, key, model, messages, **kwargs):
            calls.append({"model": model, "messages": messages, "kwargs": kwargs})
            return fake_call(len(calls), base_url, key, model, messages, kwargs)

        with tempfile.TemporaryDirectory() as td:
            old = os.getcwd()
            os.chdir(td)
            try:
                dsh_settings.started = time.time()
                debug_dir = Path(td) / "debug"
                run_env = {"HB_AGENT_DEBUG_DIR": str(debug_dir)}
                if env:
                    run_env.update(env)
                with mock.patch.object(dsh_loop, "discover_model", return_value="base-model"), \
                        mock.patch.object(dsh_loop, "log", lambda *a, **k: None), \
                        mock.patch.object(dsh_loop, "call_model", side_effect=wrapped), \
                        mock.patch.dict(os.environ, run_env):
                    answer, outputs, trace, gate = dsh_loop.run_agent(
                        "http://unused", "key", prompt,
                    )
                summaries = sorted(
                    debug_dir.glob("summary_*.json"), key=lambda p: p.stat().st_mtime_ns,
                )
                summary = json.loads(summaries[-1].read_text(encoding="utf-8"))
                trace_text = Path(trace).read_text(encoding="utf-8")
                events_path = Path(trace).with_name("agent_events.jsonl")
                if events_path.exists():
                    trace_text += "\n" + events_path.read_text(encoding="utf-8")
                trace_events = [
                    json.loads(line) for line in trace_text.splitlines()
                    if line.strip()
                ]
                return answer, outputs, trace, gate, summary, calls, trace_events
            finally:
                os.chdir(old)


class PlannerTests(Phase1Base):
    def test_valid_plan_is_injected_into_system_tail_and_summary(self):
        plan = {
            "fields": ["计算结果"],
            "risks": ["可能输出解释文字"],
            "verification": {"how": "核对数字", "must_check": ["只输出数字"]},
        }

        def fake_call(n, *_args):
            if n == 1:
                return {"content": json.dumps(plan, ensure_ascii=False), "tool_calls": []}
            return {"content": "3", "tool_calls": []}

        answer, _out, _trace, gate, summary, calls, events = self._run(
            "请直接回答：1+2 的结果，只输出数字。", fake_call,
            env={"HB_PLAN": "1", "HB_SAMPLES": "1", "HB_VERIFY": "0"},
        )
        self.assertEqual(answer, "3")
        self.assertTrue(gate["ok"], gate)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["messages"][0]["content"], PLANNER_PROMPT)
        self.assertEqual(calls[0]["kwargs"].get("max_tokens"), 512)
        self.assertLessEqual(calls[0]["kwargs"].get("timeout", 99), 10.0)
        self.assertIsNone(calls[0]["kwargs"].get("tools"))
        system_text = calls[1]["messages"][0]["content"]
        self.assertIn("[TASK PLAN]", system_text)
        self.assertIn("Fields: 计算结果", system_text)
        self.assertIn("Must check: 只输出数字", system_text)
        self.assertTrue(system_text.rstrip().endswith("Must check: 只输出数字"))
        self.assertEqual(summary["plan"], plan)
        self.assertEqual(summary["plan_source"], "model")
        self.assertTrue(any(e.get("role") == "plan" and e.get("source") == "model" for e in events))

    def test_numeric_guardrail_drops_arithmetic_claims_but_keeps_safe_items(self):
        plan = {
            "fields": ["加权平均分"],
            "risks": ["单位换算"],
            "verification": {
                "how": "核对来源并重算",
                "must_check": [
                    "10*2 + 20*3 + 30*5 = 230",
                    "Result equals 23",
                    "核对题目要求的输出格式",
                ],
            },
        }
        cleaned, dropped = pv.apply_plan_numeric_guardrail(plan)
        self.assertIsNotNone(cleaned)
        self.assertEqual(cleaned["fields"], ["加权平均分"])
        self.assertEqual(cleaned["risks"], ["单位换算"])
        self.assertEqual(
            cleaned["verification"]["must_check"], ["核对题目要求的输出格式"],
        )
        self.assertEqual(len(dropped), 2)
        self.assertTrue(any("230" in item for item in dropped))

        rejected, dropped2 = pv.apply_plan_numeric_guardrail({
            "fields": ["总数 = 42"],
            "risks": [],
            "verification": {"how": "直接输出结果 42", "must_check": ["合计为 42"]},
        })
        self.assertIsNone(rejected)
        self.assertEqual(len(dropped2), 3)

    def test_numeric_guardrail_filters_plan_before_system_injection(self):
        plan = {
            "fields": ["计算结果"],
            "risks": ["可能有陷阱"],
            "verification": {
                "how": "重算并核对",
                "must_check": ["10*2+20*3+30*5=230", "核对单位与输出格式"],
            },
        }

        def fake_call(n, *_args):
            if n == 1:
                return {"content": json.dumps(plan, ensure_ascii=False), "tool_calls": []}
            return {"content": "3", "tool_calls": []}

        answer, _out, _trace, gate, summary, calls, events = self._run(
            "请直接回答：1+2 的结果，只输出数字。", fake_call,
            env={"HB_PLAN": "1", "HB_SAMPLES": "1", "HB_VERIFY": "0"},
        )
        self.assertEqual(answer, "3")
        system_text = calls[1]["messages"][0]["content"]
        self.assertIn("核对单位与输出格式", system_text)
        self.assertNotIn("230", system_text)
        self.assertEqual(
            summary["plan"]["verification"]["must_check"], ["核对单位与输出格式"],
        )
        plan_events = [e for e in events if e.get("role") == "plan"]
        self.assertTrue(any(e.get("guardrail_dropped") for e in plan_events))

    def test_invalid_plan_json_does_not_block_research(self):
        def fake_call(n, *_args):
            if n == 1:
                return {"content": "this is not json", "tool_calls": []}
            return {"content": "3", "tool_calls": []}

        answer, _out, _trace, gate, summary, calls, events = self._run(
            "请直接回答：1+2 的结果，只输出数字。", fake_call,
            env={"HB_PLAN": "1", "HB_SAMPLES": "1", "HB_VERIFY": "0"},
        )
        self.assertEqual(answer, "3")
        self.assertTrue(gate["ok"], gate)
        self.assertEqual(len(calls), 2)
        self.assertIsNone(summary["plan"])
        self.assertEqual(summary["plan_source"], "fallback")
        self.assertTrue(
            any(e.get("role") == "plan" and e.get("source") == "fallback" for e in events)
        )

    def test_plan_switch_off_skips_planner_call(self):
        def fake_call(_n, *_args):
            return {"content": "3", "tool_calls": []}

        answer, _out, _trace, _gate, summary, calls, _events = self._run(
            "请直接回答：1+2 的结果，只输出数字。", fake_call,
            env={"HB_PLAN": "0", "HB_SAMPLES": "1", "HB_VERIFY": "0"},
        )
        self.assertEqual(answer, "3")
        self.assertEqual(len(calls), 1)
        self.assertEqual(summary["plan_source"], "disabled")
        self.assertNotIn("[TASK PLAN]", calls[0]["messages"][0]["content"])
        self.assertNotIn("plan", [c.get("phase") for c in summary["llm_calls"]])

    def test_plan_parser_limits_and_token_budget(self):
        self.assertIn("pre-compute", PLANNER_PROMPT)
        raw = json.dumps({
            "fields": ["a", "b"],
            "risks": ["r1", "r2", "r3", "r4"],
            "verification": {"how": "h", "must_check": ["c1"]},
        })
        parsed = pv.parse_plan_response(raw)
        self.assertEqual(parsed["risks"], ["r1", "r2", "r3"])
        self.assertIsNone(pv.parse_plan_response('{"fields": []}'))
        huge = pv.parse_plan_response(json.dumps({
            "fields": ["字段" * 200],
            "risks": ["风险" * 200],
            "verification": {"how": "验证" * 200, "must_check": ["核对" * 200]},
        }))
        block = pv.format_plan_block(huge)
        self.assertIn("[TASK PLAN]", block)
        self.assertLessEqual(pv.estimate_tokens(block), 300)


class VerifierTests(Phase1Base):
    @contextlib.contextmanager
    def _prepared_loop(self, prompt: str = "只输出数字。"):
        with tempfile.TemporaryDirectory() as td:
            old = os.getcwd()
            os.chdir(td)
            loop = dsh_loop.AgentLoop("http://unused", "key", prompt)
            try:
                with mock.patch.object(dsh_loop, "discover_model", return_value="fake-model"), \
                        mock.patch.object(dsh_loop, "log", lambda *a, **k: None):
                    loop.prepare()
                loop.state.hard_deadline = time.time() + 60.0
                loop.state.soft_deadline = time.time() + 120.0
                yield loop
            finally:
                loop.state.trace.close()
                os.chdir(old)

    def test_verifier_revise_with_valid_correction_replaces_candidate(self):
        with self._prepared_loop() as loop:
            loop.state.answer = "4"
            reply = {"content": json.dumps({
                "verdict": "revise", "issues": ["计算错误"], "corrected": "5",
            }, ensure_ascii=False), "tool_calls": []}
            with mock.patch.object(dsh_loop, "call_model", return_value=reply) as called:
                report = loop._verify_candidate("4", "label=medium")
            self.assertEqual(loop.state.answer, "5")
            self.assertTrue(report["corrected_used"])
            self.assertEqual(report["verdict"], "revise")
            self.assertEqual(report["issues"], ["计算错误"])
            kwargs = called.call_args.kwargs
            self.assertEqual(kwargs.get("max_tokens"), 1024)
            self.assertLessEqual(kwargs.get("timeout", 99), 15.0)
            self.assertIsNone(kwargs.get("tools"))
            trace = loop.state.trace.events_path.read_text(encoding="utf-8")
            self.assertIn('"role": "verify"', trace)

    def test_verifier_revise_without_safe_correction_keeps_candidate(self):
        with self._prepared_loop() as loop:
            loop.state.answer = "4"
            for payload in (
                {"verdict": "revise", "issues": ["无法确认"], "corrected": None},
                {"verdict": "revise", "issues": ["坏修正"], "corrected": "无法确定"},
            ):
                reply = {"content": json.dumps(payload, ensure_ascii=False), "tool_calls": []}
                with mock.patch.object(dsh_loop, "call_model", return_value=reply):
                    report = loop._verify_candidate("4", "label=hard")
                self.assertEqual(loop.state.answer, "4")
                self.assertFalse(report["corrected_used"])
                self.assertEqual(report["verdict"], "pass")
                self.assertEqual(report["issues"], [])
                self.assertTrue(report.get("warnings"))

    def test_verifier_insufficient_evidence_downgrades_to_pass_with_warning(self):
        with self._prepared_loop() as loop:
            loop.state.answer = "S2:ABC:4"
            reply = {"content": json.dumps({
                "verdict": "revise",
                "issues": ["insufficient evidence digest: rules.json is truncated and not shown"],
                "corrected": None,
            }, ensure_ascii=False), "tool_calls": []}
            with mock.patch.object(dsh_loop, "call_model", return_value=reply) as called:
                report = loop._verify_candidate("S2:ABC:4", "label=hard")
            self.assertEqual(called.call_count, 1)
            self.assertEqual(report["verdict"], "pass")
            self.assertEqual(report["issues"], [])
            self.assertTrue(report.get("verifier_downgraded"))
            self.assertTrue(any("insufficient evidence" in w for w in report.get("warnings", [])))
            self.assertEqual(loop.state.answer, "S2:ABC:4")

    def test_verifier_true_contradiction_stays_revise_without_corrected(self):
        with self._prepared_loop() as loop:
            loop.state.answer = "4"
            issue = "证据原文显示合计应为 5，候选给出 4，数值矛盾"
            reply = {"content": json.dumps({
                "verdict": "revise", "issues": [issue], "corrected": None,
            }, ensure_ascii=False), "tool_calls": []}
            with mock.patch.object(dsh_loop, "call_model", return_value=reply):
                report = loop._verify_candidate("4", "label=hard")
            self.assertEqual(report["verdict"], "revise")
            self.assertEqual(report["issues"], [issue])
            self.assertFalse(report["corrected_used"])
            self.assertTrue(report.get("reflection_skipped"))
            self.assertTrue(any("revise_without_corrected" in w for w in report.get("warnings", [])))
            self.assertEqual(loop.state.answer, "4")
        self.assertTrue(pv.issue_shows_direct_contradiction([issue]))
        self.assertFalse(pv.issue_shows_direct_contradiction(["cannot independently confirm; digest truncated"]))

    def test_verifier_revise_without_corrected_does_not_trigger_reflection(self):
        with self._prepared_loop(prompt="只输出数字。候选带警告。") as loop:
            loop.state.answer = "答案：4"
            loop.state.final_messages = [
                {"role": "system", "content": "finalizer"},
                {"role": "user", "content": "answer now"},
            ]
            verifier = {"content": json.dumps({
                "verdict": "revise",
                "issues": ["证据原文显示合计应为 5，候选给出 4，数值矛盾"],
                "corrected": None,
            }, ensure_ascii=False), "tool_calls": []}
            with mock.patch.object(dsh_loop, "call_model", return_value=verifier) as called:
                loop._run_verify_phase()
            self.assertEqual(called.call_count, 1)
            self.assertEqual(loop.state.reflection_attempts, [])
            self.assertEqual(loop.state.answer, "答案：4")
            self.assertTrue(loop.state.verify_report.get("reflection_skipped"))
            self.assertTrue(loop.state.verify_report.get("warnings"))

    def test_verifier_invalid_json_keeps_candidate(self):
        with self._prepared_loop() as loop:
            loop.state.answer = "4"
            reply = {"content": "not json", "tool_calls": []}
            with mock.patch.object(dsh_loop, "call_model", return_value=reply):
                report = loop._verify_candidate("4", "label=hard")
            self.assertEqual(loop.state.answer, "4")
            self.assertEqual(report["verdict"], "invalid")
            self.assertFalse(report["corrected_used"])

    def test_verify_switch_off_skips_global_and_trigger_conditions(self):
        self.assertEqual(pv.verify_trigger_reason("simple", [], False), None)
        self.assertEqual(pv.verify_trigger_reason("simple", ["warning"], False), "candidate_warnings")
        self.assertEqual(pv.verify_trigger_reason("simple", [], True), "previous_gate_retry")
        self.assertEqual(pv.verify_trigger_reason("medium", [], False), "label=medium")
        with self._prepared_loop(prompt="只输出数字。候选带警告。") as loop:
            loop.state.answer = "答案：4"
            with mock.patch.dict(os.environ, {"HB_VERIFY": "0"}), \
                    mock.patch.object(dsh_loop, "call_model") as called:
                loop._run_verify_phase()
            called.assert_not_called()
            self.assertTrue(loop.state.verify_report["triggered"] is False)
            self.assertEqual(loop.state.verify_report["verdict"], "skipped")

    def test_warning_triggered_verify_runs_without_medium_label(self):
        with self._prepared_loop(prompt="只输出数字。") as loop:
            loop.state.answer = "答案：4"
            reply = {"content": json.dumps({
                "verdict": "pass", "issues": [], "corrected": None,
            }), "tool_calls": []}
            with mock.patch.object(dsh_loop, "call_model", return_value=reply) as called:
                loop._run_verify_phase()
            self.assertEqual(called.call_count, 1)
            self.assertEqual(called.call_args.args[3][0]["content"], VERIFIER_PROMPT)
            self.assertEqual(loop.state.verify_report["verdict"], "pass")
            self.assertEqual(loop.state.verify_report["trigger"], "candidate_warnings")
            loop._finish_gate({"ok": True, "reasons": [], "warnings": []})
            self.assertIn("verify", loop.state.gate_report)
            self.assertEqual(loop.state.gate_report["verify"]["verdict"], "pass")

    def test_verifier_revise_triggers_revision_plan_and_reflection_answer(self):
        with self._prepared_loop(prompt="只输出数字。") as loop:
            loop.state.answer = "答案：4"
            loop.state.final_messages = [
                {"role": "system", "content": "finalizer"},
                {"role": "user", "content": "answer now"},
            ]
            verifier = {"content": json.dumps({
                "verdict": "revise", "issues": ["格式不对"], "corrected": None,
            }, ensure_ascii=False), "tool_calls": []}
            revised = {"content": json.dumps({
                "answer": "5", "evidence_ids": [], "unsupported_fields": [],
            }, ensure_ascii=False), "tool_calls": []}
            with mock.patch.dict(os.environ, {"HB_VERIFY_REVISE_GUARD": "0"}), \
                    mock.patch.object(dsh_loop, "call_model", side_effect=[verifier, revised]) as called:
                loop._run_verify_phase()
            self.assertEqual(called.call_count, 2)
            self.assertIn("[REVISION PLAN", called.call_args_list[1].args[3][-1]["content"])
            self.assertEqual(loop.state.answer, "5")
            self.assertEqual(len(loop.state.reflection_attempts), 1)
            attempt = loop.state.reflection_attempts[0]
            self.assertEqual(attempt["stage"], "verify")
            self.assertTrue(attempt["accepted"])
            self.assertTrue(any(e.get("role") == "reflection" for e in [
                json.loads(line) for line in loop.state.trace.events_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]))


class BestOfNTests(Phase1Base):
    def test_majority_choice_and_sample_defaults(self):
        self.assertEqual(pv.resolve_sample_count("simple"), 1)
        self.assertEqual(pv.resolve_sample_count("medium"), 1)
        self.assertEqual(pv.resolve_sample_count("hard"), 3)
        with mock.patch.dict(os.environ, {"HB_SAMPLES": "1"}):
            self.assertEqual(pv.resolve_sample_count("hard"), 1)
        with mock.patch.dict(os.environ, {"HB_SAMPLES": "2"}):
            self.assertEqual(pv.resolve_sample_count("hard"), 2)
            self.assertEqual(pv.resolve_sample_count("medium"), 2)
            self.assertEqual(pv.majority_choice([
                {"answer": "3"}, {"answer": " 3 "},
            ])[0], 0)
            self.assertIsNone(pv.majority_choice([{"answer": "3"}, {"answer": "4"}]))
            self.assertEqual(
                pv.majority_choice([{"answer": "3"}, {"answer": "4"}, {"answer": "4"}])[0], 1,
            )

    def test_samples_scope_hard_only_keeps_non_hard_at_one(self):
        with mock.patch.dict(os.environ, {"HB_SAMPLES": "3", "HB_SAMPLES_SCOPE": "hard"}):
            self.assertEqual(pv.resolve_sample_count("hard"), 3)
            self.assertEqual(pv.resolve_sample_count("medium"), 1)
            self.assertEqual(pv.resolve_sample_count("simple"), 1)
        with mock.patch.dict(os.environ, {"HB_SAMPLES": "4", "HB_SAMPLES_SCOPE": "all"}):
            self.assertEqual(pv.resolve_sample_count("hard"), 4)
            self.assertEqual(pv.resolve_sample_count("medium"), 4)
        with mock.patch.dict(os.environ, {"HB_SAMPLES_SCOPE": "hard"}):
            os.environ.pop("HB_SAMPLES", None)
            self.assertEqual(pv.resolve_sample_count("hard"), 3)
            self.assertEqual(pv.resolve_sample_count("medium"), 1)

    def test_samples_one_matches_single_run(self):
        def fake_call(_n, *_args):
            return {"content": "3", "tool_calls": []}

        answer, _out, _trace, gate, summary, calls, _events = self._run(
            "请直接回答：1+2 的结果，只输出数字。", fake_call,
            env={"HB_SAMPLES": "1", "HB_PLAN": "0", "HB_VERIFY": "0"},
        )
        self.assertEqual(answer, "3")
        self.assertTrue(gate["ok"], gate)
        self.assertEqual(len(calls), 1)
        self.assertEqual(summary["samples"], {})

    def test_two_samples_agree_select_majority_without_judge(self):
        def fake_call(_n, *_args):
            return {"content": "3", "tool_calls": []}

        answer, _out, _trace, gate, summary, calls, _events = self._run(
            "请直接回答：1+2 的结果，只输出数字。", fake_call,
            env={"HB_SAMPLES": "2", "HB_PLAN": "0", "HB_VERIFY": "0"},
        )
        self.assertEqual(answer, "3")
        self.assertEqual(len(calls), 2)
        self.assertTrue(gate["ok"], gate)
        samples = summary["samples"]
        self.assertTrue(samples["enabled"])
        self.assertEqual(samples["count"], 2)
        self.assertEqual(samples["method"], "majority")
        self.assertEqual(samples["selected_index"], 1)
        self.assertTrue(samples["samples"][0]["selected"])
        self.assertFalse(samples["samples"][1]["selected"])

    def test_two_samples_disagree_use_verifier_judge(self):
        self.assertEqual(pv.parse_judge_choice('{"choice": 2}', 2), 1)
        self.assertEqual(pv.parse_judge_choice('{"index": 1}', 2), 0)
        self.assertEqual(pv.parse_judge_choice("2", 2), 1)
        self.assertIsNone(pv.parse_judge_choice('{"choice": 3}', 2))
        def fake_call(n, *_args):
            if n == 1:
                return {"content": "3", "tool_calls": []}
            if n == 2:
                return {"content": "4", "tool_calls": []}
            return {"content": json.dumps({"choice": 2, "reason": "更准确"}), "tool_calls": []}

        answer, _out, _trace, gate, summary, calls, _events = self._run(
            "请直接回答：1+2 的结果，只输出数字。", fake_call,
            env={"HB_SAMPLES": "2", "HB_PLAN": "0", "HB_VERIFY": "0"},
        )
        self.assertEqual(answer, "4")
        self.assertTrue(gate["ok"], gate)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[2]["messages"][0]["content"], SAMPLE_JUDGE_PROMPT)
        samples = summary["samples"]
        self.assertEqual(samples["method"], "verifier_judge")
        self.assertEqual(samples["selected_index"], 2)
        self.assertEqual(samples["samples"][0]["answer"], "3")
        self.assertEqual(samples["samples"][1]["answer"], "4")
        phases = [c.get("phase") for c in summary["llm_calls"]]
        self.assertIn("sample_judge", phases)


class ModelRoutingTests(Phase1Base):
    def test_route_selection_and_default_off(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for key in ("HB_MODEL_ROUTING", "HB_MODEL_SMALL", "HB_MODEL_LARGE"):
                os.environ.pop(key, None)
            off = pv.model_route("base", "hard")
        self.assertFalse(off["enabled"])
        self.assertEqual(off["active_model"], "base")
        with mock.patch.dict(os.environ, {
            "HB_MODEL_ROUTING": "1", "HB_MODEL_SMALL": "small", "HB_MODEL_LARGE": "large",
        }):
            simple = pv.model_route("base", "simple")
            medium = pv.model_route("base", "medium")
            hard = pv.model_route("base", "hard")
        self.assertEqual(simple["active_model"], "small")
        self.assertEqual(medium["active_model"], "base")
        self.assertEqual(hard["active_model"], "large")
        self.assertGreater(hard["round_bonus"], 0)
        self.assertGreater(hard["time_bonus_s"], 0)

    def test_routing_enabled_uses_small_model_for_simple_and_records_usage(self):
        def fake_call(_n, *_args):
            return {"content": "3", "tool_calls": []}

        answer, _out, _trace, _gate, summary, calls, _events = self._run(
            "请直接回答：1+2 的结果，只输出数字。", fake_call,
            env={
                "HB_SAMPLES": "1", "HB_PLAN": "0", "HB_VERIFY": "0",
                "HB_MODEL_ROUTING": "1", "HB_MODEL_SMALL": "small-model",
                "HB_MODEL_LARGE": "large-model",
            },
        )
        self.assertEqual(answer, "3")
        self.assertEqual(calls[0]["model"], "small-model")
        self.assertTrue(summary["model_routing"]["enabled"])
        self.assertEqual(summary["model_routing"]["tier"], "simple")
        self.assertEqual(summary["model_routing"]["active_model"], "small-model")
        self.assertEqual(summary["llm_calls"][0]["model"], "small-model")
        self.assertEqual(summary["model_usage"]["small-model"]["calls"], 1)

    def test_routing_default_off_keeps_base_model(self):
        def fake_call(_n, *_args):
            return {"content": "3", "tool_calls": []}

        answer, _out, _trace, _gate, summary, calls, _events = self._run(
            "请直接回答：1+2 的结果，只输出数字。", fake_call,
            env={"HB_SAMPLES": "1", "HB_PLAN": "0", "HB_VERIFY": "0"},
        )
        self.assertEqual(answer, "3")
        self.assertEqual(calls[0]["model"], "base-model")
        self.assertFalse(summary["model_routing"]["enabled"])
        self.assertEqual(summary["model_routing"]["active_model"], "base-model")
        self.assertEqual(summary["model_usage"]["base-model"]["calls"], 1)

    def test_hard_tier_selects_large_model_and_widens_budget(self):
        hard_prompt = "测" * 1400
        with tempfile.TemporaryDirectory() as td:
            old = os.getcwd()
            os.chdir(td)
            try:
                loop = dsh_loop.AgentLoop("http://unused", "key", hard_prompt)
                with mock.patch.dict(os.environ, {
                    "HB_MODEL_ROUTING": "1",
                    "HB_MODEL_SMALL": "small-model",
                    "HB_MODEL_LARGE": "large-model",
                }), mock.patch.object(dsh_loop, "discover_model", return_value="base-model"), \
                        mock.patch.object(dsh_loop, "log", lambda *a, **k: None):
                    loop.prepare()
                self.assertEqual(loop.state.task_score["label"], "hard")
                self.assertEqual(loop.state.model, "large-model")
                self.assertEqual(loop.state.model_routing["tier"], "hard")
                self.assertGreater(loop.state.model_routing["round_bonus"], 0)
                self.assertGreater(loop.state.model_routing["time_bonus_s"], 0)
            finally:
                loop.state.trace.close()
                os.chdir(old)


class ReflectionTests(Phase1Base):
    def test_gate_rejection_reflection_plans_and_accepts_second_attempt(self):
        def fake_call(n, *_args):
            if n == 1:
                return {"content": "答案是 2 哦", "tool_calls": []}
            if n == 2:
                return {"content": "abc", "tool_calls": []}
            if n == 3:
                return {"content": "def", "tool_calls": []}
            return {"content": "2", "tool_calls": []}

        answer, _out, _trace, gate, summary, calls, _events = self._run(
            "回答 1+1 的结果。只输出数字，不要解释。", fake_call,
            env={
                "HB_SAMPLES": "1", "HB_PLAN": "0", "HB_VERIFY": "0",
                "HB_REFLECTION": "1",
            },
        )
        self.assertEqual(answer, "2")
        self.assertTrue(gate["ok"], gate)
        self.assertEqual(len(calls), 4)
        self.assertIn("[REVISION PLAN", calls[2]["messages"][-1]["content"])
        self.assertIn("numeric_only_violated", calls[2]["messages"][-1]["content"])
        self.assertIn("attempt 2", calls[3]["messages"][-1]["content"])
        attempts = summary["reflection_attempts"]
        self.assertEqual(len(attempts), 2)
        self.assertFalse(attempts[0]["accepted"])
        self.assertTrue(attempts[1]["accepted"])
        self.assertEqual(attempts[0]["stage"], "gate")
        self.assertIn("plan", attempts[0])
        self.assertEqual(summary["finalization"]["reflection_calls"], 2)

    def test_reflection_max_two_attempts_then_fallback(self):
        def fake_call(n, *_args):
            if n == 1:
                return {"content": "答案是 2 哦", "tool_calls": []}
            return {"content": "not-a-number", "tool_calls": []}

        answer, _out, _trace, _gate, summary, calls, _events = self._run(
            "回答 1+1 的结果。只输出数字，不要解释。", fake_call,
            env={
                "HB_SAMPLES": "1", "HB_PLAN": "0", "HB_VERIFY": "0",
                "HB_REFLECTION": "1",
            },
        )
        self.assertEqual(len(calls), 4)  # research + finalizer + 2 reflection attempts
        self.assertNotEqual(answer, "2")
        self.assertEqual(len(summary["reflection_attempts"]), 2)
        self.assertFalse(any(a.get("accepted") for a in summary["reflection_attempts"]))

    def test_reflection_switch_off_keeps_single_legacy_retry(self):
        def fake_call(n, *_args):
            if n == 1:
                return {"content": "答案是 2 哦", "tool_calls": []}
            if n == 2:
                return {"content": "abc", "tool_calls": []}
            return {"content": "def", "tool_calls": []}

        answer, _out, _trace, _gate, summary, calls, _events = self._run(
            "回答 1+1 的结果。只输出数字，不要解释。", fake_call,
            env={
                "HB_SAMPLES": "1", "HB_PLAN": "0", "HB_VERIFY": "0",
                "HB_REFLECTION": "0",
            },
        )
        self.assertEqual(len(calls), 3)
        self.assertEqual(summary["reflection_attempts"], [])
        self.assertEqual(summary["finalization"]["gate_retry_calls"], 1)


class RefusalRescueTests(Phase1Base):
    @contextlib.contextmanager
    def _make_loop(self, prompt: str, answer: str = "无法确定", evidence: str = "结果 = 42"):
        with tempfile.TemporaryDirectory() as td:
            old = os.getcwd()
            os.chdir(td)
            loop = None
            try:
                loop = dsh_loop.AgentLoop("http://unused", "key", prompt)
                st = loop.state
                st.contract = derive_output_contract(prompt)
                st.memory = WorkingMemory(prompt, st.contract)
                st.hard_deadline = time.time() + 60.0
                st.soft_deadline = time.time() + 50.0
                st.answer = answer
                st.tool_round_done = True
                if evidence:
                    st.memory.add_tool_result(
                        "run_python", {"code": "print(42)"}, evidence,
                    )
                yield loop
            finally:
                if loop is not None:
                    try:
                        loop.state.trace.close()
                    except Exception:
                        pass
                    try:
                        loop.state.executor.close()
                    except Exception:
                        pass
                os.chdir(old)

    def test_refusal_rescue_adopts_valid_answer_and_passes_gate(self):
        prompt = "请运行脚本计算并回答结果，只输出数字。"
        with self._make_loop(prompt) as loop:
            calls = []

            def fake_call(base_url, key, model, messages, **kwargs):
                calls.append({"messages": messages, "kwargs": kwargs})
                return {
                    "content": json.dumps({
                        "answer": "42",
                        "evidence_ids": ["E1"],
                        "reason": "evidence shows result",
                    }, ensure_ascii=False),
                    "tool_calls": [],
                }

            with mock.patch.object(dsh_loop, "call_model", side_effect=fake_call), \
                    mock.patch.object(dsh_loop, "log", lambda *a, **k: None):
                loop._run_refusal_rescue()
                st = loop.state
                report = st.gate_report["refusal_rescue"]
                self.assertTrue(report["triggered"])
                self.assertTrue(report["accepted"])
                self.assertEqual(report["rescued_answer"], "42")
                self.assertEqual(report["reason"], "accepted")
                self.assertEqual(st.answer, "42")
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0]["messages"][0]["content"], REFUSAL_RESCUE_PROMPT)
                kwargs = calls[0]["kwargs"]
                self.assertIsNone(kwargs.get("tools"))
                self.assertEqual(kwargs.get("tool_choice"), "none")
                self.assertEqual(kwargs.get("max_tokens"), 2048)
                self.assertEqual(kwargs.get("temperature"), 0.0)
                self.assertTrue(kwargs.get("disable_thinking"))
                self.assertLessEqual(kwargs.get("timeout", 99), 20.0)
                self.assertIn("Original abstaining candidate", calls[0]["messages"][-1]["content"])
                self.assertIn("E1", calls[0]["messages"][-1]["content"])

                loop._run_final_gate()
                self.assertTrue(st.gate_report["ok"], st.gate_report)
                self.assertEqual(st.gate_report["refusal_rescue"]["rescued_answer"], "42")
            events = [
                json.loads(line) for line in loop.state.trace.events_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertTrue(any(e.get("role") == "refusal_rescue" for e in events))
            self.assertEqual(loop.state.llm_calls[-1].get("phase"), "refusal_rescue")

    def test_refusal_rescue_no_evidence_does_not_trigger(self):
        prompt = "请回答结果，只输出数字。"
        with self._make_loop(prompt, evidence="") as loop:
            with mock.patch.object(dsh_loop, "call_model", side_effect=AssertionError("must not call")), \
                    mock.patch.object(dsh_loop, "log", lambda *a, **k: None):
                loop._run_refusal_rescue()
            report = loop.state.gate_report["refusal_rescue"]
            self.assertFalse(report["triggered"])
            self.assertFalse(report["accepted"])
            self.assertEqual(report["reason"], "no_evidence")
            self.assertEqual(loop.state.answer, "无法确定")

    def test_refusal_rescue_still_refusal_keeps_candidate(self):
        prompt = "请回答结果，只输出数字。"
        with self._make_loop(prompt) as loop:
            def fake_call(*_args, **_kwargs):
                return {
                    "content": json.dumps({
                        "answer": "不确定", "evidence_ids": ["E1"], "reason": "no",
                    }, ensure_ascii=False),
                    "tool_calls": [],
                }

            with mock.patch.object(dsh_loop, "call_model", side_effect=fake_call), \
                    mock.patch.object(dsh_loop, "log", lambda *a, **k: None):
                loop._run_refusal_rescue()
            report = loop.state.gate_report["refusal_rescue"]
            self.assertTrue(report["triggered"])
            self.assertFalse(report["accepted"])
            self.assertEqual(report["reason"], "still_refusal")
            self.assertEqual(loop.state.answer, "无法确定")

    def test_refusal_rescue_invalid_json_keeps_candidate(self):
        prompt = "请回答结果，只输出数字。"
        with self._make_loop(prompt) as loop:
            def fake_call(*_args, **_kwargs):
                return {"content": "not-json at all", "tool_calls": []}

            with mock.patch.object(dsh_loop, "call_model", side_effect=fake_call), \
                    mock.patch.object(dsh_loop, "log", lambda *a, **k: None):
                loop._run_refusal_rescue()
            report = loop.state.gate_report["refusal_rescue"]
            self.assertTrue(report["triggered"])
            self.assertFalse(report["accepted"])
            self.assertEqual(report["reason"], "invalid_json")
            self.assertEqual(loop.state.answer, "无法确定")

    def test_refusal_rescue_env_off_skips_without_call(self):
        prompt = "请回答结果，只输出数字。"
        with self._make_loop(prompt) as loop:
            with mock.patch.dict(os.environ, {"HB_REFUSAL_RESCUE": "0"}), \
                    mock.patch.object(dsh_loop, "call_model", side_effect=AssertionError("must not call")), \
                    mock.patch.object(dsh_loop, "log", lambda *a, **k: None):
                loop._run_refusal_rescue()
            report = loop.state.gate_report["refusal_rescue"]
            self.assertFalse(report["triggered"])
            self.assertFalse(report["accepted"])
            self.assertEqual(report["reason"], "disabled")
            self.assertEqual(loop.state.answer, "无法确定")

    def test_refusal_rescue_budget_exhausted_marks_skipped_budget(self):
        prompt = "请回答结果，只输出数字。"
        with self._make_loop(prompt) as loop:
            loop.state.hard_deadline = time.time() + 1.0
            with mock.patch.object(dsh_loop, "call_model", side_effect=AssertionError("must not call")), \
                    mock.patch.object(dsh_loop, "log", lambda *a, **k: None):
                loop._run_refusal_rescue()
            report = loop.state.gate_report["refusal_rescue"]
            self.assertTrue(report["triggered"])
            self.assertFalse(report["accepted"])
            self.assertEqual(report["reason"], "skipped_budget")
            self.assertEqual(loop.state.answer, "无法确定")

    def test_refusal_candidate_detection_handles_variants(self):
        for text in ("无法确定", "不确定", "unknown", "unable to determine.", "不知道"):
            self.assertTrue(is_refusal_candidate(text), text)
        self.assertFalse(is_refusal_candidate("年龄：无法确定；所在地：湖南长沙"))
        self.assertFalse(is_refusal_candidate("42"))


if __name__ == "__main__":
    unittest.main()