#!/usr/bin/env python3
"""Audit fallback contract tasks for explicit format words (read-only).

Scans ``raw/*/result.json`` in a run directory, selects tasks whose
``contract_source`` is fallback, and counts prompts containing explicit format
cues (只输出 / 仅输出 / 格式 / json / format / answer only / output only /
exactly / ...).  It writes ``contract_audit.json`` and ``contract_audit.md``
under the run directory.  It never changes metrics, prompts, answers, or the
contract trigger logic.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

EXPLICIT_FORMAT_PATTERNS = [
    ("zh_only_output", re.compile(r"只(?:要|需|请)?(?:输出|返回|给出|回复|写|填)|仅(?:输出|返回|给出|需)")),
    ("zh_no_explanation", re.compile(r"(?:不要|无需|不用)(?:解释|说明|分析|过程)")),
    ("zh_format", re.compile(r"格式|模板|样式")),
    ("json", re.compile(r"(?<![A-Za-z0-9_./])json(?![A-Za-z0-9_./])", re.I)),
    ("format", re.compile(r"\bformat\b|\bformat\s*[:：]", re.I)),
    ("en_only_output", re.compile(
        r"\b(?:answer|output|respond(?:\s+with)?|reply(?:\s+with)?|return)\s+only\b"
        r"|\bonly\s+(?:output|answer|respond|reply|return)\b",
        re.I,
    )),
    ("exactly", re.compile(r"\bexactly\b", re.I)),
    ("field_names", re.compile(r"\bfield\s+names?\b|\b(?:key|column)\s+names?\b", re.I)),
]
_URL_RE = re.compile(r"https?://[^\s<>\"'，。；;！!？）)】\]]+")
_ABS_PATH_RE = re.compile(r"(?:[A-Za-z]:\\[^\s，。；;]+|/(?:[A-Za-z0-9._-]+/){2,}[A-Za-z0-9._-]*)")


def redact_prompt(text: str, limit: int = 160) -> str:
    flat = re.sub(r"\s+", " ", str(text or "")).strip()
    flat = _URL_RE.sub("<url>", flat)
    flat = _ABS_PATH_RE.sub("<path>", flat)
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1].rstrip() + "…"


def scan_run(run_dir: Path) -> Dict[str, Any]:
    run_dir = Path(run_dir)
    raw_dir = run_dir / "raw"
    records: List[Dict[str, Any]] = []
    if raw_dir.is_dir():
        for result_path in sorted(raw_dir.glob("*/result.json")):
            try:
                item = json.loads(result_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if isinstance(item, dict):
                records.append(item)
    fallback: List[Dict[str, Any]] = []
    model_count = 0
    for item in records:
        source = str(item.get("contract_source") or "").strip().lower()
        if source == "model":
            model_count += 1
        if source in {"fallback", "heuristic", "default"}:
            fallback.append(item)

    keyword_counts: Dict[str, int] = {}
    explicit: List[Dict[str, Any]] = []
    mode_counts: Dict[str, int] = {}
    explicit_concise_count = 0
    numeric_only_count = 0
    for item in fallback:
        summary_file = item.get("summary_file")
        if summary_file:
            summary_path = Path(str(summary_file))
            if summary_path.is_file():
                try:
                    summary = json.loads(summary_path.read_text(encoding="utf-8"))
                except Exception:
                    summary = {}
                contract = summary.get("contract") if isinstance(summary, dict) else None
                if isinstance(contract, dict):
                    mode = str(contract.get("mode") or "unknown")
                    mode_counts[mode] = mode_counts.get(mode, 0) + 1
                    if contract.get("explicit_concise"):
                        explicit_concise_count += 1
                    if contract.get("numeric_only"):
                        numeric_only_count += 1
        prompt = str(item.get("prompt") or "")
        matched: List[str] = []
        for name, pattern in EXPLICIT_FORMAT_PATTERNS:
            if pattern.search(prompt):
                matched.append(name)
                keyword_counts[name] = keyword_counts.get(name, 0) + 1
        if matched:
            explicit.append({
                "id": str(item.get("id") or ""),
                "category": str(item.get("category") or "unknown"),
                "matched_keywords": matched,
                "prompt_redacted": redact_prompt(prompt),
            })

    total = len(records)
    fallback_count = len(fallback)
    explicit_count = len(explicit)
    return {
        "run_dir": str(run_dir.resolve()),
        "total_tasks": total,
        "contract_model_tasks": model_count,
        "fallback_tasks": fallback_count,
        "fallback_with_explicit_format": explicit_count,
        "fallback_explicit_format_ratio": round(explicit_count / fallback_count, 4) if fallback_count else 0.0,
        "fallback_explicit_format_ratio_of_all": round(explicit_count / total, 4) if total else 0.0,
        "fallback_resolved_modes": dict(sorted(mode_counts.items())),
        "fallback_explicit_concise_tasks": explicit_concise_count,
        "fallback_numeric_only_tasks": numeric_only_count,
        "keyword_counts": dict(sorted(keyword_counts.items())),
        "examples": explicit[:3],
        "note": (
            "Read-only audit: explicit format words in fallback prompts are candidates "
            "for review, not proof of a missed model contract call; contracts resolved "
            "to concise/numeric-only by deterministic fallback are high-confidence by design."
        ),
    }


def format_markdown(audit: Dict[str, Any]) -> str:
    lines = [
        "# Contract fallback audit",
        "",
        f"- Run dir: `{audit.get('run_dir')}`",
        f"- Total tasks scanned: {audit.get('total_tasks', 0)}",
        f"- Contract source=model: {audit.get('contract_model_tasks', 0)}",
        f"- Contract source=fallback: {audit.get('fallback_tasks', 0)}",
        f"- Fallback tasks with explicit format words: {audit.get('fallback_with_explicit_format', 0)} "
        f"({audit.get('fallback_explicit_format_ratio', 0.0) * 100:.2f}% of fallback; "
        f"{audit.get('fallback_explicit_format_ratio_of_all', 0.0) * 100:.2f}% of all)",
        f"- Fallback resolved contract modes (from debug summaries): {audit.get('fallback_resolved_modes') or {}}",
        f"- Fallback explicit_concise=true: {audit.get('fallback_explicit_concise_tasks', 0)}; "
        f"numeric_only=true: {audit.get('fallback_numeric_only_tasks', 0)}",
        "",
        "## Keyword counts (fallback prompts)",
        "| keyword | count |",
        "|---|---:|",
    ]
    counts = audit.get("keyword_counts") or {}
    if counts:
        for key, value in counts.items():
            lines.append(f"| {key} | {value} |")
    else:
        lines.append("| (none) | 0 |")
    lines.extend(["", "## Sample fallback prompts (redacted, up to 3)", ""])
    examples = audit.get("examples") or []
    if not examples:
        lines.append("- (none)")
    for example in examples:
        keywords = ", ".join(example.get("matched_keywords") or [])
        lines.append(
            f"- **{example.get('id')}** ({example.get('category')}; keywords: {keywords}): "
            f"{example.get('prompt_redacted')}"
        )
    lines.extend(["", f"> {audit.get('note')}", ""])
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path, help="Run directory containing raw/*/result.json")
    parser.add_argument("--out-md", type=Path, default=None, help="Markdown output path")
    parser.add_argument("--out-json", type=Path, default=None, help="JSON output path")
    args = parser.parse_args(argv)
    run_dir = args.run_dir.resolve()
    if not run_dir.is_dir():
        print(f"run directory not found: {run_dir}", file=sys.stderr)
        return 2
    audit = scan_run(run_dir)
    out_md = args.out_md or (run_dir / "contract_audit.md")
    out_json = args.out_json or (run_dir / "contract_audit.json")
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(format_markdown(audit), encoding="utf-8")
    out_json.write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        f"[contract_audit] total={audit['total_tasks']} fallback={audit['fallback_tasks']} "
        f"explicit_format={audit['fallback_with_explicit_format']} "
        f"ratio={audit['fallback_explicit_format_ratio']:.4f} "
        f"out={out_md}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())