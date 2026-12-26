"""Lint skill playbooks: five sections, synced skill.json fields, no case-specific terms.

Default blacklist can be extended with ``--extra-blacklist <regex>`` or a JSON
file passed via ``--blacklist-file`` (a list of regexes or a name->regex map).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SKILLS_DIR = REPO_ROOT / "skills"

REQUIRED_MD_SECTIONS = [
    "when_to_use",
    "steps",
    "completion_criteria",
    "exit_criteria",
    "anti_patterns",
]
JSON_SYNC_FIELDS = [
    "when_to_use",
    "completion_criteria",
    "exit_criteria",
    "anti_patterns",
]

DEFAULT_BLACKLIST: Dict[str, str] = {
    "platform_specific_case_terms": (
        r"微博|知乎|B站|小红书|抖音|YouTube|Quora|Reddit|Weibo|Douyin|Bilibili|Xiaohongshu"
    ),
    "case_phrases": (
        r"most-liked answer|most-viewed video|highest-voted answer|最高赞回答|高赞回答|"
        r"三件套|学历题|财报中英术语"
    ),
    "concrete_answer_claims": r"(?:正确答案|标准答案|答案是|答案)\s*[:：]\s*\S+",
    "specific_account_cases": r"(?:具体账号|账号名)\s*[:：]\s*@?\S+|@[A-Za-z0-9_]{2,}",
}


def parse_sections(text: str) -> Dict[str, str]:
    sections: Dict[str, str] = {}
    current: Optional[str] = None
    buf: List[str] = []
    for line in str(text or "").splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            if current is not None:
                sections[current] = "\n".join(buf).strip()
            current = m.group(1).strip()
            buf = []
        elif current is not None:
            buf.append(line)
    if current is not None:
        sections[current] = "\n".join(buf).strip()
    return sections


def normalize_ws(text: Any) -> str:
    return " ".join(str(text or "").split())


def load_blacklist(blacklist_file: Optional[str] = None, extra: Optional[Iterable[str]] = None) -> Dict[str, str]:
    patterns = dict(DEFAULT_BLACKLIST)
    if blacklist_file:
        raw = json.loads(Path(blacklist_file).read_text(encoding="utf-8"))
        if isinstance(raw, list):
            for i, item in enumerate(raw):
                patterns[f"file_{i}"] = str(item)
        elif isinstance(raw, dict):
            for key, value in raw.items():
                patterns[str(key)] = str(value)
        else:
            raise ValueError("blacklist file must be a JSON list or object of regex strings")
    for i, pattern in enumerate(extra or []):
        if pattern:
            patterns[f"extra_{i}"] = str(pattern)
    for name, pattern in patterns.items():
        re.compile(pattern)  # validate early
    return patterns


def lint_playbook_dir(skill_dir: Path, blacklist: Optional[Dict[str, str]] = None) -> List[str]:
    """Lint one skill directory. Providers (non-playbook skills) are skipped."""
    errors: List[str] = []
    skill_dir = Path(skill_dir)
    skill_json_path = skill_dir / "skill.json"
    if not skill_json_path.exists():
        return [f"{skill_dir.name}: missing skill.json"]
    try:
        meta = json.loads(skill_json_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"{skill_dir.name}: invalid skill.json: {exc}"]
    if meta.get("type") != "playbook":
        return []
    name = str(meta.get("name") or skill_dir.name)
    if str(meta.get("name") or "") != skill_dir.name:
        errors.append(f"{name}: skill.json name does not match directory {skill_dir.name}")
    md_path = skill_dir / str(meta.get("prompt") or "playbook.md")
    if not md_path.exists():
        return errors + [f"{name}: missing playbook markdown {md_path.name}"]
    text = md_path.read_text(encoding="utf-8")
    sections = parse_sections(text)
    for section in REQUIRED_MD_SECTIONS:
        if not sections.get(section, "").strip():
            errors.append(f"{name}: playbook.md missing or empty section '## {section}'")
    for field in JSON_SYNC_FIELDS:
        value = meta.get(field)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{name}: skill.json missing non-empty field '{field}'")
            continue
        md_value = sections.get(field, "")
        if normalize_ws(value) != normalize_ws(md_value):
            errors.append(f"{name}: skill.json '{field}' does not match playbook.md '## {field}'")
    for pattern_name, pattern in (blacklist if blacklist is not None else DEFAULT_BLACKLIST).items():
        rx = re.compile(pattern)
        for lineno, line in enumerate(text.splitlines(), 1):
            if rx.search(line):
                errors.append(
                    f"{name}: playbook.md:{lineno} matches forbidden blacklist '{pattern_name}': {line.strip()[:120]}"
                )
    return errors


def lint_all(skills_dir: Optional[Path] = None, blacklist: Optional[Dict[str, str]] = None) -> Tuple[List[str], List[str]]:
    root = Path(skills_dir) if skills_dir else DEFAULT_SKILLS_DIR
    errs: List[str] = []
    checked: List[str] = []
    for skill_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        skill_json = skill_dir / "skill.json"
        if not skill_json.exists():
            continue
        meta = {}
        try:
            meta = json.loads(skill_json.read_text(encoding="utf-8"))
        except Exception:
            pass
        if meta.get("type") != "playbook":
            continue
        checked.append(skill_dir.name)
        errs.extend(lint_playbook_dir(skill_dir, blacklist))
    return checked, errs


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Lint skill playbooks and their skill.json five-field schema.")
    parser.add_argument("--skills-dir", default=str(DEFAULT_SKILLS_DIR), help="Directory containing skill subdirectories.")
    parser.add_argument("--blacklist-file", default="", help="JSON list/object of extra forbidden regex patterns.")
    parser.add_argument("--extra-blacklist", action="append", default=[], help="Extra forbidden regex pattern (repeatable).")
    parser.add_argument("--json", action="store_true", help="Print JSON report.")
    args = parser.parse_args(argv)
    try:
        blacklist = load_blacklist(args.blacklist_file or None, args.extra_blacklist)
    except Exception as exc:
        print(f"invalid blacklist: {exc}", file=sys.stderr)
        return 2
    checked, errors = lint_all(Path(args.skills_dir), blacklist)
    report = {"ok": not errors, "checked": checked, "errors": errors}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for name in checked:
            mine = [e for e in errors if e.startswith(name + ":")]
            print(f"[skill_lint] {name}: {'OK' if not mine else 'FAIL'}")
            for err in mine:
                print(f"  - {err}")
        print(f"[skill_lint] summary: {len(checked)} playbooks checked, {len(errors)} error(s)")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())