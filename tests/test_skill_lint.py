"""Tests for scripts/skill_lint.py."""

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import skill_lint as sl  # noqa: E402


def make_skill(root: Path, name: str, *, when: str = "When the task needs generic lookup.",
               body_extra: str = "", json_when: str | None = None, include_exit: bool = True) -> Path:
    d = root / name
    d.mkdir(parents=True)
    secs = [
        ("when_to_use", when),
        ("steps", "1. Do the generic step."),
        ("completion_criteria", "The result is verified."),
    ]
    if include_exit:
        secs.append(("exit_criteria", "Stop once verified."))
    secs.append(("anti_patterns", "- Do not guess."))
    md = "\n\n".join(f"## {k}\n{v}" for k, v in secs) + ("\n" + body_extra if body_extra else "") + "\n"
    (d / "playbook.md").write_text(md, encoding="utf-8")
    meta = {
        "name": name, "version": "1.0", "type": "playbook", "description": "test",
        "prompt": "playbook.md",
        "when_to_use": json_when if json_when is not None else when,
        "completion_criteria": "The result is verified.",
        "exit_criteria": "Stop once verified." if include_exit else "Stop once verified.",
        "anti_patterns": "- Do not guess.",
    }
    (d / "skill.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return d


class SkillLintTests(unittest.TestCase):
    def test_repository_playbooks_pass(self):
        checked, errors = sl.lint_all(REPO_ROOT / "skills")
        self.assertEqual(len(checked), 11)
        self.assertEqual(errors, [])

    def test_missing_section_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = make_skill(root, "bad_skill", include_exit=False)
            errs = sl.lint_playbook_dir(d)
            self.assertTrue(any("exit_criteria" in e for e in errs), errs)

    def test_when_to_use_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = make_skill(root, "bad_skill", json_when="Different trigger summary.")
            errs = sl.lint_playbook_dir(d)
            self.assertTrue(any("when_to_use" in e and "does not match" in e for e in errs), errs)

    def test_default_and_custom_blacklists_fail_case_clauses(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = make_skill(root, "case_skill", body_extra="2. Check 微博 mirror and most-liked answer.")
            errs = sl.lint_playbook_dir(d)
            self.assertTrue(any("platform_specific_case_terms" in e for e in errs), errs)
            self.assertTrue(any("case_phrases" in e for e in errs), errs)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = make_skill(root, "custom_skill", body_extra="2. Use custom_forbidden_term.")
            patterns = sl.load_blacklist(extra=["custom_forbidden_term"])
            errs = sl.lint_playbook_dir(d, patterns)
            self.assertTrue(any("custom_forbidden_term" in e for e in errs), errs)

    def test_provider_is_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "prov"
            d.mkdir()
            (d / "skill.json").write_text(json.dumps({"name": "prov", "type": "provider"}), encoding="utf-8")
            self.assertEqual(sl.lint_playbook_dir(d), [])

    def test_algorithm_puzzles_does_not_ignore_contradictions(self):
        corpus = [REPO_ROOT / "dsh" / "prompts.py"]
        corpus.extend(sorted((REPO_ROOT / "skills").glob("*/playbook.md")))
        corpus.extend(sorted((REPO_ROOT / "dsh").glob("*.py")))
        bad = re.compile(r"忽略检查|无视矛盾|忽略该检查")
        hits = []
        for path in corpus:
            for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if bad.search(line):
                    hits.append(f"{path}:{i}: {line[:160]}")
        self.assertEqual(hits, [])
        algo = (REPO_ROOT / "skills" / "algorithm_puzzles" / "playbook.md").read_text(encoding="utf-8")
        self.assertIn("不得忽略矛盾", algo)
        self.assertIn("边方向/权重重排/重复边/整数溢出", algo)
        self.assertIn("reduced-edge weight", algo)
        self.assertIn("min/max bound", algo)


if __name__ == "__main__":
    unittest.main()