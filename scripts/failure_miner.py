"""Aggregate failed tasks across evaluation runs (Phase 5 T14).

Reads one or more run directories (predictions.jsonl, metrics.json,
raw/*/result.json + debug/summary_*.json), classifies failures into the eight
canonical categories via report_metrics, extracts stage/mode features, and
emits at most 3 anonymized samples per category (truncated prompt, never the
answer text).

Outputs ``evals/diagnostics/failure_miner_<timestamp>.{md,json}``.
Does not modify prompts or playbooks.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import report_metrics as rm  # noqa: E402

DEFAULT_OUT_DIR = REPO_ROOT / "evals" / "diagnostics"
FAILURE_ORDER = list(rm.FAILURE_ORDER)
FAILURE_LABELS = dict(rm.FAILURE_LABELS)
WRONG_SUBTYPE_ORDER = [
    "format_whitespace",
    "format",
    "unit",
    "multi_field",
    "numeric",
    "reasoning",
]
UNCLASSIFIED_SUBTYPE = "unclassified"
METRICS_ONLY_SUBTYPE = "metrics_only_unclassified"

_NUM_WITH_UNIT_RE = re.compile(
    r"^\s*([+-]?(?:\d+(?:[.,]\d+)?|\.\d+))\s*([A-Za-z%°℃/]+)?\s*$"
)
_MULTI_FIELD_SPLIT_RE = re.compile(r"[\n;|,\t]+")


def _normalize_text(value: Any) -> str:
    return str(value or "").strip()


def _norm_compact(value: str) -> str:
    return re.sub(r"\s+", "", value).casefold()


def classify_wrong_answer(answer: Any, gold: Any) -> str:
    """Classify a wrong-answer mismatch into one of 6 generic subtypes.

    Returns a subtype name only (never echoes answer/gold text).
    """
    a = _normalize_text(answer)
    g = _normalize_text(gold)
    if not g:
        return UNCLASSIFIED_SUBTYPE
    if not a:
        return "format"
    if a != g and _norm_compact(a) == _norm_compact(g):
        return "format_whitespace"
    # Numeric / unit mismatches: what-if only (generic comparison, never task-specific).
    ma = _NUM_WITH_UNIT_RE.match(a)
    mg = _NUM_WITH_UNIT_RE.match(g)
    if ma and mg:
        if ma.group(2) and mg.group(2) and ma.group(2).casefold() != mg.group(2).casefold():
            return "unit"
        if not ma.group(2) or not mg.group(2):
            try:
                va = float(ma.group(1).replace(",", ""))
                vg = float(mg.group(1).replace(",", ""))
                if abs(va - vg) > 1e-12:
                    return "numeric"
            except ValueError:
                pass
    # Multi-field: gold has multiple explicit fields, candidate has a different
    # field count or misses a field.
    g_parts = [p.strip() for p in _MULTI_FIELD_SPLIT_RE.split(g) if p.strip()]
    a_parts = [p.strip() for p in _MULTI_FIELD_SPLIT_RE.split(a) if p.strip()]
    if len(g_parts) >= 2 and len(a_parts) != len(g_parts):
        return "multi_field"
    # Format/wrapper/prose: python bytes repr, quotes, or candidate embedding gold
    # with extra explanatory text.
    if re.match(r"^b['\"]", a) or a.startswith(("'", '"')) and a.endswith(("'", '"')):
        return "format"
    if g.casefold() in a.casefold() and _norm_compact(a) != _norm_compact(g):
        return "format"
    return "reasoning"


def _subtype_counts_zero() -> Dict[str, int]:
    counts = {k: 0 for k in WRONG_SUBTYPE_ORDER}
    counts[UNCLASSIFIED_SUBTYPE] = 0
    counts[METRICS_ONLY_SUBTYPE] = 0
    return counts


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not Path(path).is_file():
        return out
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
            if isinstance(item, dict):
                out.append(item)
        except Exception:
            continue
    return out


def _resolve_answers(run_dir: Path, meta: Dict[str, Any]) -> Optional[Path]:
    candidates: List[Path] = []
    af = meta.get("answers_file")
    if af:
        p = Path(str(af))
        candidates.append(p if p.is_absolute() else REPO_ROOT / p)
        candidates.append(run_dir / p)
    tf = meta.get("tasks_file")
    if tf:
        p = Path(str(tf))
        base = p if p.is_absolute() else REPO_ROOT / p
        candidates.append(base.parent / "answers.jsonl")
    for c in candidates:
        if c.is_file():
            return c
    return None


def _gold_text(answers: Dict[str, Any], tid: str) -> str:
    gold = answers.get(tid)
    if isinstance(gold, dict):
        gold = gold.get("answer", "")
    return _normalize_text(gold)


def _summary_for_task(run_dir: Path, tid: str) -> Dict[str, Any]:
    """Load raw/<tid>/debug/summary_*.json (latest) when present."""
    d = run_dir / "raw" / tid / "debug"
    if not d.is_dir():
        return {}
    files = sorted(d.glob("summary_*.json"), key=lambda p: p.stat().st_mtime)
    if not files:
        return {}
    return _read_json(files[-1])


def _prompt_snippet(run_dir: Path, tid: str, max_len: int = 110) -> str:
    res = _read_json(run_dir / "raw" / tid / "result.json")
    prompt = str(res.get("prompt") or "").strip()
    prompt = re.sub(r"\s+", " ", prompt)
    return (prompt[:max_len] + "…") if len(prompt) > max_len else prompt


def _features_for(
    norm: Dict[str, Any], raw: Dict[str, Any], summary: Dict[str, Any]
) -> List[str]:
    feats: List[str] = []
    failure = str(norm.get("failure") or "")
    if norm.get("refused"):
        feats.append("refusal")
    if norm.get("timeout"):
        feats.append("timeout")
    if norm.get("format_error"):
        feats.append("format")
    gate = raw.get("gate") if isinstance(raw.get("gate"), dict) else (
        summary.get("gate") if isinstance(summary.get("gate"), dict) else {}
    )
    if gate:
        if gate.get("ok") is False:
            feats.append("stage:gate")
        if gate.get("used_fallback") or gate.get("submission_blocked"):
            feats.append("stage:gate_fallback")
        reasons = " ".join(str(x) for x in (gate.get("reasons") or [])).lower()
        if any(k in reasons for k in ("numeric_only", "strict_output_format", "format", "whitespace", "空格")):
            feats.append("mode:format_whitespace")
        if any(k in reasons for k in ("contract", "schema", "multi_field")):
            feats.append("mode:contract")
    verify = summary.get("verify") if isinstance(summary.get("verify"), dict) else (
        raw.get("verify") if isinstance(raw.get("verify"), dict) else {}
    )
    if verify and verify.get("triggered"):
        verdict = str(verify.get("verdict") or "").lower()
        if verdict in ("revise", "invalid", "error", "skipped_budget"):
            feats.append(f"stage:verify:{verdict}")
        if verify.get("corrected_used"):
            feats.append("stage:verify_corrected")
    tool_failures = summary.get("tool_failures") or raw.get("tool_failures") or []
    if isinstance(tool_failures, list):
        for tf in tool_failures:
            if not isinstance(tf, dict):
                continue
            status = str(tf.get("status") or "").lower()
            if status and status != "ok":
                feats.append(f"tool:{tf.get('tool') or 'unknown'}:{status}")
                if "sandbox" in status or "blocked" in status:
                    feats.append("mode:sandbox_blocked")
    answer = str(norm.get("answer") or raw.get("answer") or "")
    if not answer.strip():
        feats.append("mode:empty_answer")
    reasons_text = rm._reasons_text(raw).lower()
    if any(k in reasons_text for k in ("无法确定", "unable to determine", "fallback")):
        feats.append("mode:fallback_or_refusal")
    if failure:
        feats.append(f"failure:{failure}")
    # de-dup preserving order
    out: List[str] = []
    for f in feats:
        if f not in out:
            out.append(f)
    return out


def _load_run(
    run_dir: Path, label: Optional[str] = None
) -> Dict[str, Any]:
    run_dir = Path(run_dir)
    meta = _read_json(run_dir / "run_meta.json")
    metrics = _read_json(run_dir / "metrics.json")
    answers_path = _resolve_answers(run_dir, meta)
    answers = rm._load_answers(answers_path) if answers_path else {}
    # load_records enriches raw result records with summary fields; fallback to predictions.
    raw_records = rm.load_records([run_dir])
    if not raw_records:
        raw_records = _read_jsonl(run_dir / "predictions.jsonl")
    task_meta: Dict[str, Dict[str, Any]] = {}
    if meta.get("tasks_file"):
        tf = Path(str(meta["tasks_file"]))
        tf = tf if tf.is_absolute() else REPO_ROOT / tf
        if tf.is_file():
            task_meta = rm._load_task_meta(tf)
    normalized = rm.normalize_records(raw_records, answers, task_meta)
    pred_by_id = {str(p.get("id")): p for p in _read_jsonl(run_dir / "predictions.jsonl")}

    counts: Counter[str] = Counter()
    subtype_counts = _subtype_counts_zero()
    subtype_by_category: Dict[str, Counter[str]] = defaultdict(Counter)
    feature_counts: Counter[str] = Counter()
    feature_by_failure: Dict[str, Counter[str]] = defaultdict(Counter)
    samples: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    failures: List[Dict[str, Any]] = []
    n = len(normalized)
    passed = 0
    for item in normalized:
        if item.get("success"):
            passed += 1
            continue
        tid = str(item.get("id") or "")
        failure = str(item.get("failure") or "wrong_answer")
        if failure not in FAILURE_LABELS:
            failure = "wrong_answer"
        counts[failure] += 1
        summary = _summary_for_task(run_dir, tid)
        raw = pred_by_id.get(tid) or _read_json(run_dir / "raw" / tid / "result.json")
        subtype = ""
        if failure == "wrong_answer":
            subtype = classify_wrong_answer(raw.get("answer", ""), _gold_text(answers, tid))
            subtype_counts[subtype] += 1
            subtype_by_category[subtype][str(item.get("category") or "unknown")] += 1
        # attach gate/verify/answer from summary/raw for feature extraction
        merged = dict(raw)
        if summary:
            merged.setdefault("verify", summary.get("verify"))
            merged.setdefault("gate", summary.get("gate"))
            merged.setdefault("tool_failures", summary.get("tool_failures"))
        feats = _features_for({**item, "answer": raw.get("answer", item.get("answer", ""))}, merged, summary)
        for f in feats:
            feature_counts[f] += 1
            feature_by_failure[failure][f] += 1
        rec = {
            "id": tid,
            "category": item.get("category") or "unknown",
            "failure": failure,
            "features": feats,
            "prompt_snippet": _prompt_snippet(run_dir, tid),
        }
        if subtype:
            rec["wrong_answer_subtype"] = subtype
        failures.append(rec)
        if len(samples[failure]) < 3:
            sample = {
                "category": rec["category"],
                "features": feats,
                "prompt_snippet": rec["prompt_snippet"],
            }
            if subtype:
                sample["wrong_answer_subtype"] = subtype
            samples[failure].append(sample)

    metrics_primary = metrics.get("primary") if isinstance(metrics.get("primary"), dict) else {}
    metrics_fail = metrics.get("failure_categories") if isinstance(metrics.get("failure_categories"), dict) else {}
    grading_mismatch = False
    note = ""
    metric_successes = metrics_primary.get("task_successes")
    if isinstance(metric_successes, (int, float)) and n and int(metric_successes) != passed:
        grading_mismatch = True
        passed = int(metric_successes)
        if metrics_fail:
            counts = Counter({k: int(metrics_fail.get(k, 0)) for k in FAILURE_ORDER})
        failures = []
        samples = defaultdict(list)
        feature_counts = Counter()
        feature_by_failure = defaultdict(Counter)
        subtype_counts = _subtype_counts_zero()
        if counts.get("wrong_answer", 0):
            subtype_counts[METRICS_ONLY_SUBTYPE] = int(counts.get("wrong_answer", 0))
        subtype_by_category = defaultdict(Counter)
        note = (
            "metrics.json success count differs from re-grading current answers file "
            "(answers likely evolved after this run); aggregate failure counts taken from metrics.json; "
            "per-task samples omitted."
        )
    return {
        "label": label or f"{run_dir.parent.name}/{run_dir.name}",
        "run_dir": str(run_dir),
        "tasks_file": meta.get("tasks_file", ""),
        "answers_file": str(answers_path) if answers_path else "",
        "n": n,
        "passed": passed,
        "failed": n - passed,
        "success_rate": round(passed / n, 4) if n else 0.0,
        "grading_mismatch": grading_mismatch,
        "note": note,
        "failure_counts": {k: int(counts.get(k, 0)) for k in FAILURE_ORDER},
        "wrong_answer_subtypes": {k: int(subtype_counts.get(k, 0)) for k in subtype_counts},
        "wrong_answer_subtype_categories": {
            k: dict(v) for k, v in subtype_by_category.items()
        },
        "metrics_failure_counts": {k: int(metrics_fail.get(k, 0)) for k in FAILURE_ORDER if metrics_fail},
        "metrics_success_rate": metrics_primary.get("task_success_rate"),
        "top_features": feature_counts.most_common(15),
        "feature_by_failure": {
            k: v.most_common(10) for k, v in feature_by_failure.items()
        },
        "samples": {k: samples.get(k, []) for k in FAILURE_ORDER if samples.get(k)},
        "failures": failures,
    }


def mine(
    run_dirs: List[Path],
    out_dir: Path = DEFAULT_OUT_DIR,
    timestamp: Optional[str] = None,
    labels: Optional[List[str]] = None,
) -> tuple[Path, Path, Dict[str, Any]]:
    runs = [
        _load_run(Path(d), labels[i] if labels and i < len(labels) else None)
        for i, d in enumerate(run_dirs)
    ]
    agg_counts: Counter[str] = Counter()
    agg_subtypes: Counter[str] = Counter()
    agg_subtype_categories: Dict[str, Counter[str]] = defaultdict(Counter)
    agg_features: Counter[str] = Counter()
    for r in runs:
        for k, v in r["failure_counts"].items():
            agg_counts[k] += v
        for k, v in (r.get("wrong_answer_subtypes") or {}).items():
            agg_subtypes[k] += v
        for k, cats in (r.get("wrong_answer_subtype_categories") or {}).items():
            for cat, cnt in (cats or {}).items():
                agg_subtype_categories[k][cat] += int(cnt)
        for k, v in r["top_features"]:
            agg_features[k] += v
    total_failed = sum(agg_counts.values())
    classified_wrong = sum(int(agg_subtypes.get(k, 0)) for k in WRONG_SUBTYPE_ORDER)
    subtype_out = {k: int(agg_subtypes.get(k, 0)) for k in WRONG_SUBTYPE_ORDER}
    subtype_out[UNCLASSIFIED_SUBTYPE] = int(agg_subtypes.get(UNCLASSIFIED_SUBTYPE, 0))
    subtype_out[METRICS_ONLY_SUBTYPE] = int(agg_subtypes.get(METRICS_ONLY_SUBTYPE, 0))
    subtype_shares = {
        k: round(subtype_out[k] / classified_wrong, 4) if classified_wrong else 0.0
        for k in WRONG_SUBTYPE_ORDER
    }
    format_family = subtype_out["format_whitespace"] + subtype_out["format"]
    report = {
        "generated_at": timestamp or time.strftime("%Y%m%d_%H%M%S"),
        "runs": runs,
        "aggregate": {
            "runs": len(runs),
            "tasks": sum(r["n"] for r in runs),
            "passed": sum(r["passed"] for r in runs),
            "failed": total_failed,
            "failure_counts": {k: int(agg_counts.get(k, 0)) for k in FAILURE_ORDER},
            "failure_shares": {
                k: round(agg_counts.get(k, 0) / total_failed, 4) if total_failed else 0.0
                for k in FAILURE_ORDER
            },
            "wrong_answer_subtypes": subtype_out,
            "wrong_answer_subtype_shares": subtype_shares,
            "wrong_answer_classified_total": classified_wrong,
            "wrong_answer_unclassified_total": subtype_out[UNCLASSIFIED_SUBTYPE] + subtype_out[METRICS_ONLY_SUBTYPE],
            "wrong_answer_format_family_total": format_family,
            "wrong_answer_format_family_share": round(format_family / classified_wrong, 4) if classified_wrong else 0.0,
            "wrong_answer_subtype_categories": {k: dict(v) for k, v in agg_subtype_categories.items()},
            "top_features": agg_features.most_common(20),
        },
    }
    ts = report["generated_at"]
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"failure_miner_{ts}.json"
    md_path = out_dir / f"failure_miner_{ts}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return md_path, json_path, report


def render_markdown(report: Dict[str, Any]) -> str:
    agg = report["aggregate"]
    lines = [
        f"# Failure miner report ({report['generated_at']})",
        "",
        f"- runs: {agg['runs']} / tasks: {agg['tasks']} / passed: {agg['passed']} / failed: {agg['failed']}",
        "",
        "## Aggregate failure categories (8 classes)",
        "",
        "| class | label | count | share |",
        "|---|---|---:|---:|",
    ]
    for k in FAILURE_ORDER:
        cnt = agg["failure_counts"].get(k, 0)
        share = agg["failure_shares"].get(k, 0.0)
        lines.append(f"| {k} | {FAILURE_LABELS[k]} | {cnt} | {share*100:.1f}% |")
    lines += ["", "## Wrong-answer subtypes", ""]
    ws = agg.get("wrong_answer_subtypes") or {}
    wshares = agg.get("wrong_answer_subtype_shares") or {}
    classified = int(agg.get("wrong_answer_classified_total") or 0)
    lines += [
        f"- classified wrong_answer = {classified}; unclassified/metrics-only = "
        f"{agg.get('wrong_answer_unclassified_total', 0)}; format family (whitespace+format) = "
        f"{agg.get('wrong_answer_format_family_total', 0)} ({float(agg.get('wrong_answer_format_family_share') or 0)*100:.1f}% of classified)",
        "",
        "| subtype | count | share(classified) |",
        "|---|---:|---:|",
    ]
    for k in WRONG_SUBTYPE_ORDER:
        share = float(wshares.get(k, 0.0)) * 100
        lines.append(f"| {k} | {int(ws.get(k, 0))} | {share:.1f}% |")
    lines.append(
        f"| {UNCLASSIFIED_SUBTYPE} | {int(ws.get(UNCLASSIFIED_SUBTYPE, 0))} | - |"
    )
    lines.append(
        f"| {METRICS_ONLY_SUBTYPE} | {int(ws.get(METRICS_ONLY_SUBTYPE, 0))} | - |"
    )
    lines += ["", "## Aggregate top features", ""]
    if agg.get("top_features"):
        lines += ["| feature | count |", "|---|---:|"]
        for feat, cnt in agg["top_features"]:
            lines.append(f"| {feat} | {cnt} |")
    else:
        lines.append("(no failed tasks in selected runs)")
    lines += ["", "## Per-run summary", ""]
    lines += [
        "| run | n | passed | failed | success_rate | non-zero failure classes | top features |",
        "|---|---:|---:|---:|---:|---|---|",
    ]
    for r in report["runs"]:
        nz = ", ".join(f"{k}={v}" for k, v in r["failure_counts"].items() if v) or "-"
        tf = ", ".join(f"{k}:{v}" for k, v in r["top_features"][:5]) or "-"
        lines.append(
            f"| {r['label']} | {r['n']} | {r['passed']} | {r['failed']} | {r['success_rate']*100:.2f}% | {nz} | {tf} |"
        )
    notes = [f"- {r['label']}: {r['note']}" for r in report["runs"] if r.get("note")]
    if notes:
        lines += ["", "## Notes", ""] + notes
    lines += ["", "## Anonymized failure samples (max 3 per class per run)", ""]
    any_samples = False
    for r in report["runs"]:
        for k in FAILURE_ORDER:
            samps = (r.get("samples") or {}).get(k) or []
            if not samps:
                continue
            any_samples = True
            lines.append(f"### {r['label']} / {k} ({FAILURE_LABELS[k]}) — {len(samps)} sample(s)")
            for s in samps:
                feats = ", ".join(s.get("features") or []) or "-"
                prompt = str(s.get("prompt_snippet") or "").replace("|", "\\|")
                lines.append(f"- category={s.get('category')}; features={feats}; prompt_snippet=\"{prompt}\"")
            lines.append("")
    if not any_samples:
        lines.append("(no failed tasks; nothing to sample)")
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Mine failed tasks from evaluation run directories.")
    ap.add_argument("run_dirs", nargs="+", help="One or more run directories")
    ap.add_argument("--labels", nargs="*", default=None, help="Optional labels matching run_dirs")
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    ap.add_argument("--timestamp", default="")
    args = ap.parse_args(argv)
    md, js, rep = mine(
        [Path(x) for x in args.run_dirs],
        Path(args.out_dir),
        args.timestamp or None,
        args.labels,
    )
    print(f"wrote {md}")
    print(f"wrote {js}")
    print(json.dumps(rep["aggregate"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())