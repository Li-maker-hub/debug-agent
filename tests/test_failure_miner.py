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


if __name__ == "__main__":
    unittest.main()
