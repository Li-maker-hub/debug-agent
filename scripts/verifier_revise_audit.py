"""Audit verifier revise decisions against gold answers in an eval run.

Reads ``raw/<id>/debug/summary_*.json`` for every task in an answers JSONL and
produces JSON + Markdown diagnostics: candidate answer, true grading result,
verifier verdict/issues, whether a revise hit a correct candidate (false harm),
and whether a corrected answer was used.
"""

from __future__ import annotations

import argparse
import glob
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.report_metrics import grade_record  # noqa: E402


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def _summary_for(run_dir: Path, task_id: str) -> Dict[str, Any]:
    pattern = str(Path(run_dir) / "raw" / task_id / "debug" / "summary_*.json")
    files = sorted(glob.glob(pattern))
    if not files:
        return {}
    return json.loads(Path(files[-1]).read_text(encoding="utf-8", errors="replace"))


def _candidate_at_verify(summary: Dict[str, Any], verify: Dict[str, Any]) -> tuple[str, str]:
    final_answer = str(summary.get("answer") or "").strip()
    reflections = summary.get("reflection_attempts") or []
    if not reflections:
        return final_answer, "summary.answer"
    issues = " ".join(str(x) for x in (verify.get("issues") or []))
    lowered = issues.lower()
    if ("无法确定" in issues or "refusal" in lowered or "abstain" in lowered) and final_answer != "无法确定":
        return "无法确定", "inferred_from_verify_issue_refusal"
    previews = [
        str(a.get("candidate_preview") or "").strip()
        for a in reflections
        if isinstance(a, dict) and a.get("candidate_preview")
    ]
    if previews:
        return previews[0], "reflection_candidate_preview"
    return final_answer, "summary.answer_after_reflection"


def _is_correct(answer: str, spec: Dict[str, Any]) -> bool:
    ok, _, _ = grade_record(answer, spec)
    return bool(ok)


def audit_run(run_dir: Path, answers_path: Path) -> Dict[str, Any]:
    answers = _load_jsonl(answers_path)
    rows: List[Dict[str, Any]] = []
    for spec in answers:
        task_id = str(spec.get("id") or "")
        summary = _summary_for(run_dir, task_id)
        verify = summary.get("verify") if isinstance(summary.get("verify"), dict) else {}
        candidate, candidate_source = _candidate_at_verify(summary, verify)
        final_answer = str(summary.get("answer") or "").strip()
        candidate_correct = _is_correct(candidate, spec)
        final_correct = _is_correct(final_answer, spec)
        verdict = str(verify.get("verdict") or "missing")
        corrected_used = bool(verify.get("corrected_used"))
        issues = [str(x) for x in (verify.get("issues") or [])]
        row = {
            "id": task_id,
            "category": spec.get("category"),
            "label": (summary.get("task_score") or {}).get("label"),
            "candidate": candidate,
            "candidate_source": candidate_source,
            "final_answer": final_answer,
            "gold_answer": spec.get("answer"),
            "candidate_correct": candidate_correct,
            "final_correct": final_correct,
            "verdict": verdict,
            "raw_verdict": verify.get("raw_verdict") or verdict,
            "issues": issues,
            "false_harm": bool(verdict == "revise" and candidate_correct),
            "has_corrected": corrected_used,
            "corrected_used": corrected_used,
            "warnings": list(verify.get("warnings") or []),
        }
        rows.append(row)
    revise = [r for r in rows if r["verdict"] == "revise"]
    return {
        "run_dir": str(run_dir),
        "answers": str(answers_path),
        "total": len(rows),
        "correct": sum(1 for r in rows if r["final_correct"]),
        "revise": len(revise),
        "pass": sum(1 for r in rows if r["verdict"] == "pass"),
        "revise_false_harm": sum(1 for r in revise if r["false_harm"]),
        "revise_corrected_used": sum(1 for r in revise if r["has_corrected"]),
        "rows": rows,
    }


def render_markdown(report: Dict[str, Any], timestamp: str) -> str:
    lines = [
        f"# Verifier revise audit — {timestamp}",
        "",
        f"- run_dir: `{report['run_dir']}`",
        f"- answers: `{report['answers']}`",
        f"- tasks: {report['total']}; final correct: {report['correct']}/{report['total']}",
        f"- verify revise: {report['revise']}; false-harm (revise but candidate correct): "
        f"**{report['revise_false_harm']}**; corrected_used: {report['revise_corrected_used']}",
        "",
        "| id | 类别/难度 | verify 时候选 | 候选真判分 | 最终答案 | verdict | 是否误伤 | corrected | issues |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in report["rows"]:
        cand = str(r["candidate"]).replace("|", "\\|").replace("\n", " ")[:60]
        issues = "; ".join(r["issues"]).replace("|", "\\|")[:130]
        lines.append(
            f"| {r['id']} | {r['category']}/{r['label']} | `{cand}` | "
            f"{'对' if r['candidate_correct'] else '错'} | `{str(r['final_answer'])}` | "
            f"{r['verdict']} | {'是' if r['false_harm'] else '否'} | "
            f"{'是' if r['has_corrected'] else '否'} | {issues} |"
        )
    lines.extend([
        "",
        "## 说明",
        "",
        "- `false_harm` = verifier 判 revise 且 verify 时候选答案按冻结 gold 判分正确；"
        "这是本审计要消除的误伤。",
        "- `candidate` 默认取 summary.answer；若发生过 reflection 且 verify issues 指向拒答，"
        "则依据 issue 还原 verify 前的拒答候选，并在 JSON 的 `candidate_source` 标明来源。",
        "- 本报告只读冻结答案，不修改任何评测集。",
        "",
    ])
    return "\n".join(lines)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit verifier revise decisions against gold answers.")
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--answers", required=True)
    parser.add_argument("--out-dir", default="evals/diagnostics")
    parser.add_argument("--timestamp", default="")
    args = parser.parse_args(argv)
    ts = args.timestamp or time.strftime("%Y%m%d_%H%M%S")
    report = audit_run(Path(args.run_dir), Path(args.answers))
    report["timestamp"] = ts
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"verifier_revise_audit_{ts}.json"
    md_path = out_dir / f"verifier_revise_audit_{ts}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report, ts), encoding="utf-8")
    print(f"wrote {json_path}")
    print(f"wrote {md_path}")
    print(json.dumps({
        "total": report["total"], "correct": report["correct"],
        "revise": report["revise"], "false_harm": report["revise_false_harm"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())