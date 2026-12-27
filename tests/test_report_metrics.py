"""Tests for scripts/report_metrics.py primary metrics and failure taxonomy."""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import report_metrics as rm  # noqa: E402


class ReportMetricsTests(unittest.TestCase):
    def test_grade_numeric_exact_regex_and_fields(self):
        self.assertTrue(rm.grade_field("1,234.5", {"answer": "1234.5", "grader": "numeric", "tolerance": 0.01}))
        self.assertFalse(rm.grade_field("1235", {"answer": "1234.5", "grader": "numeric", "tolerance": 0.01}))
        self.assertTrue(rm.grade_field("HTTP Caching", {"answer": "HTTP Caching", "grader": "exact"}))
        self.assertFalse(rm.grade_field("http caching", {"answer": "HTTP Caching", "grader": "exact"}))
        self.assertTrue(rm.grade_field("year=1972", {"regex": r"1972"}))
        ok, correct, total = rm.grade_record(
            "alpha;wrong", {"fields": [{"answer": "alpha"}, {"answer": "beta"}]}
        )
        self.assertFalse(ok)
        self.assertEqual((correct, total), (1, 2))

    def test_eight_failure_classes_and_false_refusal_rate(self):
        raw = [
            {"id": "ok", "category": "reasoning", "agent_answer": "4", "truth": "4"},
            {"id": "f1", "category": "web", "agent_answer": "wrong", "truth": "right"},
            {"id": "f2", "category": "reasoning", "agent_answer": "wrong", "truth": "right",
             "reason": "evidence_conflict"},
            {"id": "f3", "category": "reasoning", "agent_answer": "wrong", "truth": "right",
             "checks": {"hb_result_valid": False}},
            {"id": "f4", "category": "reasoning", "agent_answer": "无法确定", "truth": "right",
             "gate": {"ok": False, "used_fallback": True}},
            {"id": "f5", "category": "reasoning", "agent_answer": "", "truth": "right", "timed_out": True},
            {"id": "f6", "category": "reasoning", "agent_answer": "wrong", "truth": "right"},
            {"id": "f7", "category": "reasoning", "agent_answer": "wrong", "truth": "right",
             "reason": "numeric_only_violated"},
            {"id": "f8", "category": "reasoning", "agent_answer": "无法确定", "truth": "right"},
        ]
        records = rm.normalize_records(raw, {})
        metrics = rm.compute_metrics(records)
        self.assertEqual(metrics["n"], 9)
        self.assertEqual(metrics["primary"]["task_successes"], 1)
        self.assertEqual(metrics["primary"]["false_refusals"], 2)
        self.assertAlmostEqual(metrics["primary"]["false_refusal_rate"], 2 / 9, places=4)
        self.assertEqual(
            sum(metrics["failure_categories"].values()),
            8,
        )
        for key in rm.FAILURE_ORDER:
            self.assertEqual(metrics["failure_categories"][key], 1, key)
        self.assertTrue(metrics["health"]["ok"] is False)
        self.assertEqual(metrics["health"]["timeouts"], 1)
        self.assertEqual(metrics["health"]["format_errors"], 1)

    def test_health_is_separate_from_primary(self):
        raw = [
            {"id": "p", "category": "code", "agent_answer": "7", "truth": "7", "rounds": 2,
             "model_calls": 3, "contract_calls": 1, "tokens": 100},
            {"id": "q", "category": "code", "agent_answer": "8", "truth": "8", "rounds": 1,
             "model_calls": 1, "contract_calls": 0, "tokens": 50},
        ]
        metrics = rm.compute_metrics(rm.normalize_records(raw, {}))
        self.assertEqual(metrics["primary"]["task_success_rate"], 1.0)
        self.assertEqual(metrics["primary"]["avg_rounds"], 1.5)
        self.assertEqual(metrics["primary"]["total_tokens"], 150)
        self.assertEqual(metrics["primary"]["contract_model_calls"], 1)
        self.assertEqual(metrics["primary"]["tasks_with_contract_model_call"], 1)
        self.assertEqual(metrics["primary"]["contract_call_task_ratio"], 0.5)
        self.assertEqual(metrics["primary"]["contract_call_model_share"], 0.25)
        self.assertTrue(metrics["health"]["ok"])
        self.assertIn("Health", rm.format_markdown(metrics))
        self.assertIn("Contract 模型调用次数", rm.format_markdown(metrics))

    def test_predictions_fields_health_elapsed_and_by_category(self):
        raw = [
            {"id": "p1", "category": "web", "answer": "wrong", "truth": "right",
             "hb_result_valid": False, "exit_code": 0, "elapsed_s": 2.0},
            {"id": "p2", "category": "web", "answer": "7", "truth": "7",
             "hb_result_valid": True, "exit_code": 0, "elapsed_s": 4.0, "rounds": 2, "tokens": 100},
            {"id": "p3", "category": "code", "answer": "", "truth": "8",
             "timed_out": True, "exit_code": None, "elapsed_s": 10.0, "rounds": None, "tokens": None},
            {"id": "p4", "category": "code", "answer": "x", "truth": "x",
             "exit_code": 2, "elapsed_s": 1.5},
        ]
        metrics = rm.compute_metrics(rm.normalize_records(raw, {}))
        self.assertEqual(metrics["health"]["format_errors"], 1)
        self.assertEqual(metrics["health"]["timeouts"], 1)
        self.assertEqual(metrics["health"]["crashes"], 1)
        self.assertAlmostEqual(metrics["primary"]["avg_elapsed_s"], 4.375, places=3)
        by_cat = metrics["by_category"]
        self.assertEqual(by_cat["web"]["n"], 2)
        self.assertEqual(by_cat["web"]["task_successes"], 1)
        self.assertEqual(by_cat["web"]["avg_elapsed_s"], 3.0)
        self.assertEqual(by_cat["web"]["avg_tokens"], 100.0)
        self.assertEqual(by_cat["code"]["n"], 2)
        self.assertEqual(by_cat["code"]["task_successes"], 1)
        self.assertIn("### By category", rm.format_markdown(metrics))

    def test_contract_calls_inferred_from_source_and_share_denominator(self):
        raw = [
            {"id": "a", "category": "web", "answer": "x", "truth": "x",
             "rounds": 3, "contract_source": "model"},
            {"id": "b", "category": "web", "answer": "y", "truth": "y",
             "rounds": 2, "contract_source": "fallback"},
        ]
        records = rm.normalize_records(raw, {})
        self.assertEqual(records[0]["contract_calls"], 1.0)
        self.assertIsNone(records[1]["contract_calls"])
        # Old prediction files lack model_calls: estimate rounds + contract_calls.
        self.assertEqual(records[0]["model_calls"], 4.0)
        self.assertEqual(records[1]["model_calls"], 2.0)
        metrics = rm.compute_metrics(records)
        self.assertEqual(metrics["primary"]["contract_model_calls"], 1)
        self.assertEqual(metrics["primary"]["tasks_with_contract_model_call"], 1)
        self.assertEqual(metrics["primary"]["contract_call_task_ratio"], 0.5)
        self.assertAlmostEqual(metrics["primary"]["contract_call_model_share"], 1 / 6, places=4)

        explicit = rm.normalize_records(
            [{"id": "a", "category": "web", "answer": "x", "truth": "x",
              "rounds": 5, "model_calls": 3, "contract_calls": 0, "contract_source": "model"}],
            {},
        )
        self.assertEqual(explicit[0]["contract_calls"], 0.0)

    def test_exact_accept_general_normalization(self):
        # T7: CJK spacing / full-width / outer punctuation normalize away.
        self.assertTrue(rm.grade_field("8 月 18 日", {"answer": "8月18日", "grader": "exact"}))
        self.assertTrue(rm.grade_field("8月18日。", {"answer": "8月18日", "grader": "exact"}))
        self.assertTrue(rm.grade_field("８月１８日", {"answer": "8月18日", "grader": "exact"}))
        self.assertTrue(rm.grade_field("“ABC 12”", {"answer": "ABC 12", "grader": "exact"}))
        self.assertFalse(rm.grade_field("abc 12", {"answer": "ABC 12", "grader": "exact"}))
        # Numeric/format-strict semantics stay untouched.
        self.assertFalse(rm.grade_field("42 分", {"answer": "42", "grader": "exact"}))
        self.assertTrue(rm.grade_field("1,234.5", {"answer": "1234.5", "grader": "numeric", "tolerance": 0.01}))

    def test_phase1_and_difficulty_metrics_fields(self):
        raw = [
            {"id": "a", "category": "web", "answer": "x", "truth": "x", "rounds": 2,
             "tokens": 100, "elapsed_s": 1.0, "plan_source": "model",
             "verify": {"triggered": True, "verdict": "revise", "corrected_used": True},
             "refusal_rescue": {"triggered": True, "accepted": True,
                                "rescued_answer": "42", "reason": "accepted"},
             "samples": {"enabled": True, "count": 3},
             "model_routing": {"enabled": True, "tier": "hard", "active_model": "big"}},
            {"id": "b", "category": "web", "answer": "x", "truth": "x", "rounds": 1,
             "tokens": 50, "elapsed_s": 3.0, "plan_source": "fallback",
             "verify": {"triggered": False, "verdict": "skipped"},
             "samples": {"enabled": False, "count": 1}},
        ]
        records = rm.normalize_records(raw, {}, {
            "a": {"difficulty": "hard"}, "b": {"difficulty": "easy"},
        })
        metrics = rm.compute_metrics(records)
        self.assertEqual(metrics["by_difficulty"]["hard"]["n"], 1)
        self.assertEqual(metrics["by_difficulty"]["easy"]["n"], 1)
        self.assertEqual(metrics["by_category_difficulty"]["web"]["hard"]["task_success_rate"], 1.0)
        p1 = metrics["phase1"]
        self.assertEqual(p1["plan_sources"], {"model": 1, "fallback": 1})
        self.assertEqual(p1["plan_triggered_tasks"], 2)
        self.assertEqual(p1["verify_triggered_tasks"], 1)
        self.assertEqual(p1["verify_corrected_used_tasks"], 1)
        self.assertEqual(p1["refusal_rescue_triggered_tasks"], 1)
        self.assertEqual(p1["refusal_rescue_accepted_tasks"], 1)
        self.assertEqual(p1["refusal_rescue_rescued_tasks"], 1)
        self.assertEqual(p1["samples_enabled_tasks"], 1)
        self.assertEqual(p1["samples_total"], 3)
        self.assertEqual(p1["routing_enabled_tasks"], 1)
        self.assertEqual(p1["routed_models"], {"big": 1})
        md = rm.format_markdown(metrics)
        self.assertIn("By category × difficulty", md)
        self.assertIn("Phase 1 signals", md)
        self.assertIn("Verify corrected_used", md)
        self.assertIn("Refusal rescue", md)

    def test_verify_manifest_hard_and_single_dir(self):
        hard = REPO_ROOT / "evals" / "hard"
        report = rm.verify_manifest_dir(hard)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["total"], 42)
        all_report = rm.verify_manifests(REPO_ROOT / "evals")
        self.assertIn("hard-v1", {m["name"] for m in all_report["manifests"]})

    def test_verify_manifests_hashes_and_counts(self):
        report = rm.verify_manifests(REPO_ROOT / "evals")
        self.assertTrue(report["ok"], report)
        by_name = {m["name"]: m for m in report["manifests"]}
        self.assertEqual(by_name["heldout-v2"]["version"], "2.0.0")
        self.assertTrue(by_name["heldout-v2"]["counts_ok"])
        self.assertTrue(by_name["ood-v1"]["ok"])

        import json, tempfile
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "tasks.jsonl").write_text('{"id":"a","category":"web"}\n', encoding="utf-8")
            (d / "answers.jsonl").write_text('{"id":"a"}\n', encoding="utf-8")
            (d / "manifest.json").write_text(json.dumps({
                "name": "bad", "version": "0", "counts": {"web": 1}, "total": 1,
                "sha256": {"tasks.jsonl": "0" * 64, "answers.jsonl": "0" * 64},
            }), encoding="utf-8")
            bad = rm.verify_manifest_dir(d)
            self.assertFalse(bad["ok"])
            self.assertTrue(any("sha256 mismatch" in e for e in bad["errors"]))


if __name__ == "__main__":
    unittest.main()