"""Tests for scripts/label_distribution.py score_task label reporting."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import label_distribution as ld  # noqa: E402


class LabelDistributionTests(unittest.TestCase):
    def test_distribution_counts_and_medium_hard_ratio(self):
        tasks = [
            {"id": "a", "category": "web", "prompt": "短问题"},
            {"id": "b", "category": "table", "prompt": "多步计算表格 " * 60},
            {"id": "c", "category": "code", "prompt": "多步代码验证 " * 120},
        ]
        report = ld.label_distribution(tasks)
        self.assertEqual(report["total"], 3)
        self.assertEqual(sum(report["counts"].values()), 3)
        self.assertEqual(report["counts"]["simple"], 1)
        self.assertGreaterEqual(report["medium_hard_count"], 1)
        self.assertAlmostEqual(
            report["medium_hard_ratio"],
            report["medium_hard_count"] / 3,
            places=4,
        )
        self.assertIn("table", report["by_category"])
        self.assertIn("score_task label distribution", ld.format_markdown(report))

    def test_cli_threshold_and_json_out(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tasks_path = root / "tasks.jsonl"
            tasks_path.write_text(
                "\n".join([
                    json.dumps({"id": "a", "category": "web", "prompt": "短问题"}),
                    json.dumps({"id": "b", "category": "table", "prompt": "多步计算表格 " * 60}),
                ]) + "\n",
                encoding="utf-8",
            )
            out_path = root / "dist.json"
            rc = ld.main([str(tasks_path), "--json-out", str(out_path), "--min-medium-hard", "0.5"])
            self.assertEqual(rc, 0)
            payload = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["total"], 2)
            rc_low = ld.main([str(tasks_path), "--min-medium-hard", "0.9"])
            self.assertEqual(rc_low, 1)

    def test_resolve_dir_and_glob(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "tasks.jsonl").write_text('{"id":"a","category":"web","prompt":"x"}\n', encoding="utf-8")
            self.assertEqual(
                [p.name for p in ld.resolve_task_files([str(root)])],
                ["tasks.jsonl"],
            )
            self.assertEqual(
                [p.name for p in ld.resolve_task_files([str(root / "*")])],
                ["tasks.jsonl"],
            )


if __name__ == "__main__":
    unittest.main()