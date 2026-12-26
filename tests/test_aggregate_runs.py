"""Tests for scripts/aggregate_runs.py stability summaries."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import aggregate_runs as agg  # noqa: E402


def _write_run(root: Path, name: str, success_rate: float, successes: int,
               avg_rounds: float, avg_tokens: float, avg_elapsed: float,
               contract_calls: int, web_success: float, wall: float) -> Path:
    run_dir = root / name
    run_dir.mkdir(parents=True)
    metrics = {
        "n": 10,
        "primary": {
            "task_success_rate": success_rate,
            "task_successes": successes,
            "avg_rounds": avg_rounds,
            "avg_tokens": avg_tokens,
            "avg_elapsed_s": avg_elapsed,
            "contract_model_calls": contract_calls,
            "contract_call_task_ratio": contract_calls / 10,
        },
        "by_category": {
            "web": {
                "n": 10,
                "task_success_rate": web_success,
                "avg_rounds": avg_rounds,
                "avg_tokens": avg_tokens,
                "avg_elapsed_s": avg_elapsed,
            }
        },
    }
    (run_dir / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
    (run_dir / "run_meta.json").write_text(json.dumps({"wall_time_s": wall}), encoding="utf-8")
    return run_dir


class AggregateRunsTests(unittest.TestCase):
    def test_aggregate_mean_std_minmax_and_glob(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_run(root, "run_a", 0.9, 9, 3.0, 100.0, 4.0, 1, 0.8, 50.0)
            _write_run(root, "run_b", 1.0, 10, 4.0, 200.0, 6.0, 3, 1.0, 70.0)
            resolved = agg.resolve_run_dirs([str(root / "run_*")])
            self.assertEqual([p.name for p in resolved], ["run_a", "run_b"])
            aggregate = agg.aggregate_runs(resolved)
            self.assertEqual(aggregate["n_runs"], 2)
            overall = aggregate["summary"]["overall"]
            self.assertAlmostEqual(overall["task_success_rate"]["mean"], 0.95)
            self.assertAlmostEqual(overall["task_success_rate"]["std"], 0.070711, places=5)
            self.assertEqual(overall["task_success_rate"]["min"], 0.9)
            self.assertEqual(overall["task_success_rate"]["max"], 1.0)
            self.assertAlmostEqual(overall["contract_model_calls"]["mean"], 2.0)
            self.assertAlmostEqual(overall["contract_model_calls"]["std"], 1.414214, places=5)
            self.assertAlmostEqual(overall["avg_tokens"]["mean"], 150.0)
            self.assertAlmostEqual(overall["wall_time_s"]["mean"], 60.0)
            web = aggregate["summary"]["by_category"]["web"]
            self.assertAlmostEqual(web["task_success_rate"]["mean"], 0.9)
            self.assertAlmostEqual(web["avg_elapsed_s"]["mean"], 5.0)

            out_path = root / "agg.json"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                rc = agg.main([
                    str(root / "run_*"),
                    "--out", str(out_path),
                ])
            self.assertEqual(rc, 0)
            payload = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["n_runs"], 2)
            self.assertIn("mean ± std", stdout.getvalue())
            self.assertIn("category", stdout.getvalue())

    def test_category_difficulty_and_unstable_tasks(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            answers = root / "answers.jsonl"
            answers.write_text(
                "\n".join([
                    json.dumps({"id": "t1", "category": "web", "answer": "A", "grader": "exact"}),
                    json.dumps({"id": "t2", "category": "web", "answer": "B", "grader": "exact"}),
                ]) + "\n",
                encoding="utf-8",
            )
            runs = []
            for name, a1, a2 in [("r1", "A", "B"), ("r2", "A", "wrong")]:
                run_dir = root / name
                run_dir.mkdir(parents=True)
                metrics = {
                    "n": 2,
                    "primary": {"task_success_rate": 0.5, "task_successes": 1},
                    "by_category": {"web": {"n": 2, "task_success_rate": 0.5}},
                    "by_category_difficulty": {
                        "web": {"hard": {"n": 2, "task_success_rate": 0.5}},
                    },
                }
                (run_dir / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
                (run_dir / "predictions.jsonl").write_text(
                    json.dumps({"id": "t1", "answer": a1}) + "\n" +
                    json.dumps({"id": "t2", "answer": a2}) + "\n",
                    encoding="utf-8",
                )
                runs.append(run_dir)
            unstable = agg.find_unstable_tasks(runs, answers)
            self.assertEqual([u["id"] for u in unstable], ["t2"])
            self.assertEqual(unstable[0]["results"], [True, False])
            aggregate = agg.aggregate_runs(runs, unstable_tasks=unstable)
            self.assertAlmostEqual(
                aggregate["summary"]["by_category_difficulty"]["web"]["hard"]["task_success_rate"]["mean"],
                0.5,
            )
            out_path = root / "agg.json"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                rc = agg.main([str(root / "r*"), "--answers", str(answers), "--out", str(out_path)])
            self.assertEqual(rc, 0)
            self.assertIn("By category × difficulty", stdout.getvalue())
            self.assertIn("Unstable tasks across runs", stdout.getvalue())
            payload = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["unstable_tasks"][0]["id"], "t2")

    def test_single_run_and_missing_metrics(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            r1 = _write_run(root, "only", 1.0, 10, 3.0, 120.0, 4.0, 0, 1.0, 40.0)
            aggregate = agg.aggregate_runs([r1])
            overall = aggregate["summary"]["overall"]
            self.assertEqual(overall["task_success_rate"]["std"], 0.0)
            self.assertEqual(overall["task_success_rate"]["min"], 1.0)
            empty = root / "empty_dir"
            empty.mkdir()
            stdout = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                rc = agg.main([str(empty)])
            self.assertEqual(rc, 2)
            self.assertIn("no run directories", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()