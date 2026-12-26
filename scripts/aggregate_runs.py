#!/usr/bin/env python3
"""Aggregate metrics across multiple timestamped eval run directories.

Usage:
  python scripts/aggregate_runs.py evals/heldout_runs/20261226_211927 evals/heldout_runs/20261226_212000
  python scripts/aggregate_runs.py "evals/ood_runs/20261226_*" --out evals/ood_runs/aggregate.json

The table prints mean ± sample standard deviation and min-max per metric.
JSON contains per-run values plus the same summaries (sample std, ddof=1;
a single run has std=0.0).
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

OVERALL_METRICS = [
    "task_success_rate",
    "task_successes",
    "avg_rounds",
    "avg_tokens",
    "avg_elapsed_s",
    "contract_model_calls",
    "contract_call_task_ratio",
    "wall_time_s",
]
CATEGORY_METRICS = [
    "task_success_rate",
    "avg_rounds",
    "avg_tokens",
    "avg_elapsed_s",
]
PERCENT_METRICS = {"task_success_rate", "contract_call_task_ratio"}


def resolve_run_dirs(inputs: Iterable[str]) -> List[Path]:
    """Resolve explicit run dirs and glob patterns, keeping those with metrics.json."""
    found: List[Path] = []
    seen = set()
    for raw in inputs:
        text = str(raw).strip()
        if not text:
            continue
        path = Path(text)
        candidates: List[Path]
        if path.is_file() and path.name == "metrics.json":
            candidates = [path.parent]
        elif path.is_dir():
            candidates = [path]
        else:
            candidates = [Path(p) for p in sorted(glob.glob(text, recursive=True))]
        for candidate in candidates:
            if candidate.is_file() and candidate.name == "metrics.json":
                candidate = candidate.parent
            if not candidate.is_dir():
                continue
            metrics_path = candidate / "metrics.json"
            if not metrics_path.is_file():
                continue
            resolved = candidate.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            found.append(resolved)
    return found


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"invalid JSON {path}: {type(exc).__name__}: {exc}") from exc
    return data if isinstance(data, dict) else {}


def _extract_run(run_dir: Path) -> Dict[str, Any]:
    metrics = _read_json(run_dir / "metrics.json")
    primary = metrics.get("primary") if isinstance(metrics.get("primary"), dict) else {}
    by_category = metrics.get("by_category") if isinstance(metrics.get("by_category"), dict) else {}
    run_meta_path = run_dir / "run_meta.json"
    run_meta = _read_json(run_meta_path) if run_meta_path.is_file() else {}
    overall: Dict[str, Any] = {}
    for key in OVERALL_METRICS:
        value = run_meta.get("wall_time_s") if key == "wall_time_s" else primary.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            overall[key] = float(value)
    categories: Dict[str, Dict[str, float]] = {}
    for cat in sorted(by_category):
        entry = by_category.get(cat)
        if not isinstance(entry, dict):
            continue
        values: Dict[str, float] = {}
        for key in CATEGORY_METRICS:
            value = entry.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                values[key] = float(value)
        categories[str(cat)] = values
    return {
        "name": run_dir.name,
        "path": str(run_dir),
        "metrics": overall,
        "by_category": categories,
    }


def summarize_values(values: Iterable[float]) -> Optional[Dict[str, Any]]:
    clean = [float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    clean = [v for v in clean if not math.isnan(v)]
    if not clean:
        return None
    mean = sum(clean) / len(clean)
    std = statistics.stdev(clean) if len(clean) > 1 else 0.0
    rounded_values = [round(v, 6) for v in clean]
    return {
        "n": len(clean),
        "mean": round(mean, 6),
        "std": round(std, 6),
        "min": round(min(clean), 6),
        "max": round(max(clean), 6),
        "values": rounded_values,
    }


def aggregate_runs(run_dirs: List[Path]) -> Dict[str, Any]:
    runs = [_extract_run(Path(d)) for d in run_dirs]
    overall_summary: Dict[str, Any] = {}
    for key in OVERALL_METRICS:
        vals = [r["metrics"][key] for r in runs if key in r["metrics"]]
        summary = summarize_values(vals)
        if summary is not None:
            overall_summary[key] = summary

    category_summary: Dict[str, Dict[str, Any]] = {}
    all_categories = sorted({cat for r in runs for cat in r["by_category"]})
    for cat in all_categories:
        cat_entry: Dict[str, Any] = {}
        for key in CATEGORY_METRICS:
            vals = [
                r["by_category"][cat][key]
                for r in runs
                if cat in r["by_category"] and key in r["by_category"][cat]
            ]
            summary = summarize_values(vals)
            if summary is not None:
                cat_entry[key] = summary
        category_summary[cat] = cat_entry

    return {
        "n_runs": len(runs),
        "std_convention": "sample standard deviation (ddof=1); single run -> 0.0",
        "runs": runs,
        "summary": {
            "overall": overall_summary,
            "by_category": category_summary,
        },
    }


def _format_value(key: str, value: float) -> str:
    if key in PERCENT_METRICS:
        return f"{value * 100:.2f}%"
    if key.endswith("_s"):
        return f"{value:.3f}s"
    if key in {"avg_tokens", "contract_model_calls", "task_successes"}:
        return f"{value:.2f}"
    return f"{value:.4f}"


def format_markdown(aggregate: Dict[str, Any]) -> str:
    n_runs = aggregate.get("n_runs", 0)
    runs = aggregate.get("runs") or []
    runs_label = ", ".join(f"`{r.get('name')}`" for r in runs)
    lines = [
        f"## Stability aggregate (n_runs={n_runs}; sample std, ddof=1)",
        "",
        f"Runs: {runs_label}",
        "",
        "### Overall metrics",
        "| metric | mean ± std | min | max | values |",
        "|---|---:|---:|---:|---|",
    ]
    overall = (aggregate.get("summary") or {}).get("overall") or {}
    for key in OVERALL_METRICS:
        item = overall.get(key)
        if not item:
            continue
        mean_std = (
            f"{_format_value(key, item['mean'])} ± "
            f"{_format_value(key, item['std'])}"
        )
        values = ", ".join(_format_value(key, v) for v in item.get("values", []))
        lines.append(
            f"| {key} | {mean_std} | {_format_value(key, item['min'])} | "
            f"{_format_value(key, item['max'])} | {values} |"
        )

    categories = (aggregate.get("summary") or {}).get("by_category") or {}
    if categories:
        lines.extend([
            "",
            "### By category",
            "| category | metric | mean ± std | min | max | values |",
            "|---|---|---:|---:|---:|---|",
        ])
        for cat in sorted(categories):
            for key in CATEGORY_METRICS:
                item = categories[cat].get(key)
                if not item:
                    continue
                mean_std = (
                    f"{_format_value(key, item['mean'])} ± "
                    f"{_format_value(key, item['std'])}"
                )
                values = ", ".join(_format_value(key, v) for v in item.get("values", []))
                lines.append(
                    f"| {cat} | {key} | {mean_std} | {_format_value(key, item['min'])} | "
                    f"{_format_value(key, item['max'])} | {values} |"
                )
    lines.append("")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", help="Run directories, metrics.json paths, or glob patterns.")
    parser.add_argument("--out", "--json-out", dest="out", type=Path, default=None,
                        help="JSON output path (default: <common parent>/aggregate_runs.json).")
    args = parser.parse_args(argv)

    run_dirs = resolve_run_dirs(args.runs)
    if not run_dirs:
        print("no run directories with metrics.json matched the inputs", file=sys.stderr)
        return 2
    aggregate = aggregate_runs(run_dirs)
    print(format_markdown(aggregate), flush=True)
    if args.out is not None:
        out_path = args.out.resolve()
    else:
        parents = {d.parent for d in run_dirs}
        out_path = (next(iter(parents)) if len(parents) == 1 else Path.cwd()) / "aggregate_runs.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(aggregate, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[aggregate_runs] wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())