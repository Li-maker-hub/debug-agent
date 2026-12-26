"""Tests for scripts/verify_live_web.py (read-only live_web checklist)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import verify_live_web  # noqa: E402


class VerifyLiveWebTests(unittest.TestCase):
    def test_parse_draft_answers_extracts_required_fields(self):
        text = (
            "# draft\n\n"
            "## lw01 — sample one\n\n"
            "- Draft answer: ALPHA BRAVO\n"
            "- Source URLs: https://example.com/a ; https://example.com/b\n"
            "- Evidence excerpt: quoted evidence from the official page.\n"
            "- Human verification steps: open both URLs and compare the quoted evidence.\n\n"
            "## lw02 — sample two\n\n"
            "- Draft answer: CHARLIE\n"
            "- Source URL: https://example.com/c\n"
            "- Evidence excerpt: short\n"
        )
        sections = verify_live_web.parse_draft_answers(text)
        self.assertEqual(sections["lw01"]["source_urls"], [
            "https://example.com/a",
            "https://example.com/b",
        ])
        self.assertEqual(sections["lw01"]["answer"], "ALPHA BRAVO")
        self.assertIn("official page", sections["lw01"]["evidence"])
        self.assertIn("open both URLs", sections["lw01"]["steps"])
        self.assertEqual(sections["lw02"]["steps"], "")

    def test_offline_cli_writes_checklist_without_mutating_inputs(self):
        with tempfile.TemporaryDirectory() as td:
            live_dir = Path(td)
            tasks = [
                {"id": "lw01", "category": "web", "prompt": "Sample prompt one?"},
                {"id": "lw02", "category": "web", "prompt": "Sample prompt two?"},
            ]
            tasks_path = live_dir / "tasks.jsonl"
            tasks_path.write_text(
                "\n".join(json.dumps(t, ensure_ascii=False) for t in tasks) + "\n",
                encoding="utf-8",
            )
            draft_path = live_dir / "draft_answers.md"
            draft_path.write_text(
                "# draft answers\n\n"
                "## lw01 — sample one\n\n"
                "- Draft answer: ALPHA BRAVO\n"
                "- Source URL: https://example.com/a\n"
                "- Evidence excerpt: quoted evidence from the official page.\n"
                "- Human verification steps: open the URL and compare the evidence.\n\n"
                "## lw02 — sample two\n\n"
                "- Draft answer: CHARLIE\n"
                "- Source URL: https://example.com/b\n"
                "- Evidence excerpt: quoted evidence from the second page.\n"
                "- Human verification steps: open the URL and verify CHARLIE.\n",
                encoding="utf-8",
            )
            manifest_path = live_dir / "manifest.json"
            manifest_path.write_text(json.dumps({"status": "draft", "frozen": False}), encoding="utf-8")
            before = {
                p.name: p.read_bytes()
                for p in (tasks_path, draft_path, manifest_path)
            }
            result = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "verify_live_web.py"),
                    "--live-dir", str(live_dir),
                    "--offline",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            checklist = (live_dir / "VERIFY_CHECKLIST.md").read_text(encoding="utf-8")
            self.assertIn("- [ ] **lw01 — sample one**", checklist)
            self.assertIn("结构预检：✅", checklist)
            self.assertIn("⏭️ 未检查", checklist)
            self.assertIn("未冻结", checklist)
            for p in (tasks_path, draft_path, manifest_path):
                self.assertEqual(p.read_bytes(), before[p.name])

    def test_non_2xx_url_marked_warning_with_detail(self):
        task = {"id": "lw01", "category": "web", "prompt": "Sample prompt?"}
        section = {
            "id": "lw01",
            "title": "sample one",
            "answer": "ALPHA BRAVO",
            "source_urls": ["https://example.com/denied"],
            "evidence": "quoted evidence from official page",
            "steps": "open the URL and compare",
        }
        results = {
            "https://example.com/denied": verify_live_web._url_result(
                ok=False,
                status=403,
                final_url="https://example.com/denied-final",
                error="HTTP 403",
                error_type="HTTPStatus",
                skipped=False,
            )
        }
        checklist = verify_live_web.render_checklist(
            [task], {"lw01": section}, results, offline=False
        )
        self.assertIn("⚠️ 待主人人工打开确认/替换来源", checklist)
        self.assertIn("HTTP 403", checklist)
        self.assertIn("final_url=https://example.com/denied-final", checklist)
        self.assertIn("error_type=HTTPStatus", checklist)
        self.assertNotIn("- ❌ HTTP 403", checklist)

    def test_missing_required_fields_marked_failed_and_nonzero_exit(self):
        with tempfile.TemporaryDirectory() as td:
            live_dir = Path(td)
            (live_dir / "tasks.jsonl").write_text(
                json.dumps({"id": "lw01", "prompt": "Sample prompt?"}) + "\n",
                encoding="utf-8",
            )
            (live_dir / "draft_answers.md").write_text(
                "# draft\n\n## lw01 — incomplete\n\n- Draft answer: ALPHA\n",
                encoding="utf-8",
            )
            output = live_dir / "VERIFY_CHECKLIST.md"
            code = verify_live_web.main([
                "--live-dir", str(live_dir),
                "--output", str(output),
                "--offline",
            ])
            self.assertEqual(code, 1)
            checklist = output.read_text(encoding="utf-8")
            self.assertIn("结构预检：❌", checklist)
            self.assertIn("missing source URL", checklist)
            self.assertIn("missing evidence excerpt", checklist)
            self.assertIn("missing human verification steps", checklist)


if __name__ == "__main__":
    unittest.main()