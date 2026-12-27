import json
import tempfile
import unittest
from pathlib import Path

from scripts import failure_miner


class FailureMinerTests(unittest.TestCase):
    def test_mines_failure_category_features_and_redacts_answer(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run = root / "run1"
            (run / "raw" / "task_a" / "debug").mkdir(parents=True)
            answers = root / "answers.jsonl"
            answers.write_text(
                json.dumps({"id": "task_a", "answer": "42", "grader": "exact"}) + "\n",
                encoding="utf-8",
            )
            (run / "run_meta.json").write_text(
                json.dumps({
                    "tasks_file": str(root / "tasks.jsonl"),
                    "answers_file": str(answers),
                }),
                encoding="utf-8",
            )
            (run / "metrics.json").write_text(
                json.dumps({"primary": {"task_success_rate": 0.0}, "failure_categories": {"contract_misjudge": 1}}),
                encoding="utf-8",
            )
            (run / "predictions.jsonl").write_text(
                json.dumps({
                    "id": "task_a", "category": "code", "answer": "SECRET_ANSWER_123",
                    "rounds": 3, "tokens": 100, "elapsed_s": 1.0,
                    "gate": {"ok": False, "reasons": ["numeric_only_violated"]},
                }) + "\n",
                encoding="utf-8",
            )
            (run / "raw" / "task_a" / "result.json").write_text(
                json.dumps({
                    "id": "task_a", "category": "code",
                    "prompt": "A very long prompt " * 20,
                    "answer": "SECRET_ANSWER_123",
                    "gate": {"ok": False, "reasons": ["numeric_only_violated"]},
                }),
                encoding="utf-8",
            )
            (run / "raw" / "task_a" / "debug" / "summary_1.json").write_text(
                json.dumps({
                    "verify": {"triggered": True, "verdict": "revise"},
                    "tool_failures": [
                        {"tool": "run_python", "status": "sandbox_blocked"},
                        {"tool": "read_file", "status": "tool_error"},
                    ],
                }),
                encoding="utf-8",
            )
            md, js, rep = failure_miner.mine([run], root / "out", timestamp="20260101_000000")
            self.assertTrue(md.exists() and js.exists())
            data = json.loads(js.read_text(encoding="utf-8"))
            self.assertEqual(data["runs"][0]["n"], 1)
            self.assertEqual(data["runs"][0]["failed"], 1)
            self.assertEqual(sum(data["aggregate"]["failure_counts"].values()), 1)
            self.assertEqual(data["aggregate"]["failure_counts"]["contract_misjudge"], 1)
            feats = dict(data["runs"][0]["top_features"])
            self.assertIn("mode:sandbox_blocked", feats)
            self.assertIn("stage:verify:revise", feats)
            # answer text must not leak into samples/report
            self.assertNotIn("SECRET_ANSWER_123", js.read_text(encoding="utf-8"))
            self.assertNotIn("SECRET_ANSWER_123", md.read_text(encoding="utf-8"))
            # prompt is truncated
            self.assertTrue(data["runs"][0]["samples"]["contract_misjudge"][0]["prompt_snippet"].endswith("…"))

    def test_wrong_answer_subtypes_classified_without_leaking_answers(self):
        self.assertEqual(failure_miner.classify_wrong_answer("NORTHGATE", "NORTH GATE"), "format_whitespace")
        self.assertEqual(failure_miner.classify_wrong_answer("取到红球的概率是 2/5", "2/5"), "format")
        self.assertEqual(failure_miner.classify_wrong_answer("b'abc\\r\\n'", "ABC"), "format")
        self.assertEqual(failure_miner.classify_wrong_answer("3.58", "14.25"), "numeric")
        self.assertEqual(failure_miner.classify_wrong_answer("12 km", "12 mi"), "unit")
        self.assertEqual(failure_miner.classify_wrong_answer("a;b", "a;b;c"), "multi_field")
        self.assertEqual(failure_miner.classify_wrong_answer("REVLIS REVIR", "SILVER RIVER"), "reasoning")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run = root / "run2"
            (run / "raw" / "task_w" / "debug").mkdir(parents=True)
            answers = root / "answers.jsonl"
            answers.write_text(
                json.dumps({"id": "task_w", "category": "crypto", "answer": "BLUE SKY", "grader": "exact"}) + "\n",
                encoding="utf-8",
            )
            (run / "run_meta.json").write_text(
                json.dumps({"tasks_file": str(root / "tasks.jsonl"), "answers_file": str(answers)}),
                encoding="utf-8",
            )
            (run / "metrics.json").write_text(
                json.dumps({"primary": {"task_success_rate": 0.0}, "failure_categories": {"wrong_answer": 1}}),
                encoding="utf-8",
            )
            (run / "predictions.jsonl").write_text(
                json.dumps({"id": "task_w", "category": "crypto", "answer": "BLUESKY"}) + "\n",
                encoding="utf-8",
            )
            (run / "raw" / "task_w" / "result.json").write_text(
                json.dumps({"id": "task_w", "category": "crypto", "prompt": "short prompt", "answer": "BLUESKY"}),
                encoding="utf-8",
            )
            md, js, rep = failure_miner.mine([run], root / "out", timestamp="20260101_000001")
            sub = rep["aggregate"]["wrong_answer_subtypes"]
            self.assertEqual(sub["format_whitespace"], 1)
            self.assertEqual(rep["runs"][0]["failures"][0]["wrong_answer_subtype"], "format_whitespace")
            self.assertEqual(rep["runs"][0]["failure_counts"]["wrong_answer"], 1)
            self.assertNotIn("BLUESKY", js.read_text(encoding="utf-8"))
            self.assertNotIn("BLUE SKY", js.read_text(encoding="utf-8"))
            self.assertIn("Wrong-answer subtypes", md.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
