#!/usr/bin/env python3
"""Report DecisionRecorder.score_task label distribution for task JSONL files.

Usage:
  python scripts/label_distribution.py evals/hard/tasks.jsonl
  python scripts/label_distribution.py evals/hard --json-out evals/hard/label_distribution.json
  python scripts/label_distribution.py evals/hard/tasks.jsonl --min-medium-hard 0.5
"""

from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dsh.decision import DecisionRecorder  # noqa: E402

LABELS = ("simple", "medium", "hard")


def resolve_task_files(inputs: List[str]) -> List[Path]:
    files: List[Path] = []
    seen = set()
    for raw in inputs:
        text = str(raw).strip()
        if not text:
            continue
        path = Path(text)
        candidates: List[Path]
        if path.is_file():
            candidates = [path]
        elif path.is_dir():
            candidates = [path / "tasks.jsonl"]
        else:
            candidates = [Path(p) for p in sorted(glob.glob(text, recursive=True))]
        for candidate in candidates:
            if candidate.is_dir():
                candidate = candidate / "tasks.jsonl"
            if not candidate.is_file() or candidate.name != "tasks.jsonl":
                continue
            resolved = candidate.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            files.append(resolved)
    return files


def label_distribution(tasks: List[Dict[str, Any]]) -> Dict[str, Any]:
    counts = {label: 0 for label in LABELS}
    by_category: Dict[str, Dict[str, int]] = {}
    scores: List[float] = []
    for task in tasks:
        result = DecisionRecorder(str(task.get("prompt") or "")).score_task()
        label = str(result.get("label") or "simple")
        if label not in counts:
            label = "simple"
        counts[label] += 1
        scores.append(float(result.get("score") or 0.0))
        category = str(task.get("category") or "unknown")
        by_category.setdefault(category, {k: 0 for k in LABELS})
        by_category[category][label] += 1
    total = len(tasks)
    medium_hard = counts["medium"] + counts["hard"]
    return {
        "total": total,
        "counts": counts,
        "ratios": {
            label: round(counts[label] / total, 4) if total else 0.0
            for label in LABELS
        },
        "medium_hard_count": medium_hard,
        "medium_hard_ratio": round(medium_hard / total, 4) if total else 0.0,
        "by_category": by_category,
        "avg_score": round(sum(scores) / len(scores), 4) if scores else 0.0,
    }


def format_markdown(report: Dict[str, Any]) -> str:
    counts = report.get("counts") or {}
    ratios = report.get("ratios") or {}
    lines = [
        f"## score_task label distribution (n={report.get('total', 0)})",
        "",
        "| label | count | ratio |",
        "|---|---:|---:|",
    ]
    for label in LABELS:
        lines.append(
            f"| {label} | {counts.get(label, 0)} | {ratios.get(label, 0.0) * 100:.1f}% |"
        )
    lines.extend([
        "",
        f"medium/hard: {report.get('medium_hard_count', 0)}/{report.get('total', 0)} "
        f"({report.get('medium_hard_ratio', 0.0) * 100:.1f}%), "
        f"avg score={report.get('avg_score', 0.0)}",
        "",
        "### By category",
        "| category | simple | medium | hard |",
        "|---|---:|---:|---:|",
    ])
    for cat, cat_counts in sorted((report.get("by_category") or {}).items()):
        lines.append(
            f"| {cat} | {cat_counts.get('simple', 0)} | "
            f"{cat_counts.get('medium', 0)} | {cat_counts.get('hard', 0)} |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", help="tasks.jsonl files, eval dirs, or glob patterns.")
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument(
        "--min-medium-hard", type=float, default=None,
        help="Return non-zero if medium/hard ratio is below this threshold (0..1).",
    )
    args = parser.parse_args(argv)
    files = resolve_task_files(args.inputs)
    if not files:
        print("no tasks.jsonl matched the inputs", file=sys.stderr)
        return 2
    tasks: List[Dict[str, Any]] = []
    for path in files:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except Exception:
                continue
            if isinstance(item, dict):
                tasks.append(item)
    if not tasks:
        print("no tasks found in inputs", file=sys.stderr)
        return 2
    report = label_distribution(tasks)
    report["files"] = [str(p) for p in files]
    print(format_markdown(report), flush=True)
    if args.json_out is not None:
        out_path = args.json_out.resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[label_distribution] wrote {out_path}")
    if args.min_medium_hard is not None:
        if report["medium_hard_ratio"] + 1e-12 < args.min_medium_hard:
            print(
                f"medium/hard ratio {report['medium_hard_ratio']:.4f} is below "
                f"threshold {args.min_medium_hard:.4f}",
                file=sys.stderr,
            )
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())