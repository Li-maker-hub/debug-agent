"""Tests for scripts/contract_audit.py read-only fallback audit."""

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

import contract_audit as audit_mod  # noqa: E402


class ContractAuditTests(unittest.TestCase):
    def test_scan_counts_fallback_explicit_words_and_redacts_examples(self):
        with tempfile.TemporaryDirectory() as td:
            run_dir = Path(td) / "run"
            raw = run_dir / "raw"
            records = {
                "a": {
                    "id": "a", "category": "web", "contract_source": "fallback",
                    "prompt": "See https://example.com/x and output only the total.",
                },
                "b": {
                    "id": "b", "category": "code", "contract_source": "model",
                    "prompt": "Return the result in JSON.",
                },
                "c": {
                    "id": "c", "category": "reasoning", "contract_source": "fallback",
                    "prompt": "What is the capital city?",
                },
                "d": {
                    "id": "d", "category": "file", "contract_source": "fallback",
                    "prompt": "请只输出数字，不要解释。路径 /secret/a/b.txt",
                },
            }
            for task_id, item in records.items():
                d = raw / task_id
                d.mkdir(parents=True)
                (d / "result.json").write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8")
            audit = audit_mod.scan_run(run_dir)
            self.assertEqual(audit["total_tasks"], 4)
            self.assertEqual(audit["contract_model_tasks"], 1)
            self.assertEqual(audit["fallback_tasks"], 3)
            self.assertEqual(audit["fallback_with_explicit_format"], 2)
            self.assertAlmostEqual(audit["fallback_explicit_format_ratio"], 2 / 3, places=4)
            self.assertEqual(len(audit["examples"]), 2)
            for example in audit["examples"]:
                self.assertNotIn("https://example.com/x", example["prompt_redacted"])
                self.assertNotIn("/secret/a/b.txt", example["prompt_redacted"])
            self.assertTrue(any("<url>" in example["prompt_redacted"] for example in audit["examples"]))
            self.assertTrue(any("<path>" in example["prompt_redacted"] for example in audit["examples"]))
            self.assertIn("en_only_output", audit["keyword_counts"])
            self.assertIn("zh_only_output", audit["keyword_counts"])

            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                rc = audit_mod.main([str(run_dir)])
            self.assertEqual(rc, 0)
            md_path = run_dir / "contract_audit.md"
            json_path = run_dir / "contract_audit.json"
            self.assertTrue(md_path.is_file())
            self.assertTrue(json_path.is_file())
            report = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(report["fallback_with_explicit_format"], 2)
            markdown = md_path.read_text(encoding="utf-8")
            self.assertIn("Fallback tasks with explicit format words", markdown)
            self.assertIn("redacted", markdown)

    def test_missing_run_dir_returns_error(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            rc = audit_mod.main(["/definitely/not/a/run_dir"])
        self.assertEqual(rc, 2)
        self.assertIn("run directory not found", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()