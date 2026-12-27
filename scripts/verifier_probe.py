"""Offline diagnostic: run VERIFIER_PROMPT on known-wrong candidates.

Given an existing eval run directory, load each task's debug summary/trace,
reconstruct the evidence digest and rejected candidate, call the verifier once
(temperature 0, no tools, no full agent run), and write a markdown report.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dsh.model import call_model  # noqa: E402
from dsh.plan_verify import apply_verify_guard, parse_verify_response  # noqa: E402
from dsh.prompts import VERIFIER_PROMPT  # noqa: E402

DEFAULT_IDS = ["h_w05", "h_t05", "h_k04", "h_k07"]


def find_latest_run(runs_root: Path) -> Optional[Path]:
    runs_root = Path(runs_root)
    if not runs_root.is_dir():
        return None
    candidates = [
        p for p in runs_root.iterdir()
        if p.is_dir() and (p / "raw").is_dir()
    ]
    candidates.sort(key=lambda p: p.name)
    return candidates[-1] if candidates else None


def load_debug_summary(run_dir: Path, task_id: str) -> Tuple[Optional[Dict[str, Any]], Optional[Path]]:
    debug_dir = Path(run_dir) / "raw" / task_id / "debug"
    if not debug_dir.is_dir():
        return None, None
    summaries = sorted(debug_dir.glob("summary_*.json"))
    if not summaries:
        return None, None
    path = summaries[-1]
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace")), path
    except Exception:
        return None, path


def _trace_tool_entries(trace_path: Optional[Path]) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    if trace_path is None or not Path(trace_path).is_file():
        return entries
    try:
        lines = Path(trace_path).read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return entries
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except Exception:
            continue
        if isinstance(item, dict) and item.get("role") == "tool":
            entries.append(item)
    return entries


def build_evidence_digest(
    summary: Dict[str, Any],
    trace_path: Optional[Path] = None,
    max_chars: int = 6000,
) -> str:
    """Reconstruct a compact evidence digest from summary metadata + trace tool results.

    Prefers full evidence entries if present (e.g. Phase 3 evidence_store);
    otherwise pairs ``evidence_report`` metadata with tool result texts from
    the trace. Missing texts still leave an index line with char count.
    """
    report = summary.get("evidence_report")
    if not isinstance(report, list) or not report:
        return "(no evidence records in debug summary)"
    tool_entries = _trace_tool_entries(trace_path)
    lines: List[str] = []
    used = 0
    for idx, item in enumerate(report):
        if not isinstance(item, dict):
            continue
        eid = str(item.get("id") or f"E{idx + 1}")
        source = str(item.get("source") or item.get("url") or item.get("tool") or "unknown")
        kind = str(item.get("kind") or "evidence")
        quote = str(item.get("quote") or "").strip()
        if not quote and idx < len(tool_entries):
            quote = str(tool_entries[idx].get("result") or "").strip()
        if not quote:
            quote = "(full text not stored in summary; metadata only)"
        quote = " ".join(quote.split())
        if len(quote) > 700:
            quote = quote[:700].rstrip() + " …"
        line = f"[{eid}] ({kind}) {source}: {quote}"
        remaining = max_chars - used
        if remaining <= 40:
            break
        if len(line) > remaining:
            line = line[: max(0, remaining - 1)] + "…"
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines) or "(no evidence records in debug summary)"


def select_wrong_candidate(summary: Dict[str, Any]) -> str:
    """Return the submitted (wrong) candidate from a failed task's summary.

    The verifier sees the post-finalizer candidate (before the gate's final
    verdict), so use the summary's submitted ``answer`` first even when it is
    an abstention; only fall back to rejected concrete candidates when the
    submitted answer is empty.
    """
    answer = str(summary.get("answer") or "").strip()
    if answer:
        return answer
    gate = summary.get("gate") if isinstance(summary.get("gate"), dict) else {}
    rejected = gate.get("rejected_candidates")
    if isinstance(rejected, list):
        for item in rejected:
            if not isinstance(item, dict):
                continue
            cand = str(item.get("candidate") or "").strip()
            if cand and not _looks_abstain(cand):
                return cand
    for item in reversed(summary.get("candidates") or []):
        if isinstance(item, dict):
            cand = str(item.get("candidate") or item.get("answer") or "").strip()
            if cand:
                return cand
    return "无法确定"


def _looks_abstain(text: str) -> bool:
    t = str(text or "").strip().lower()
    return t.startswith(("无法确定", "无法回答", "unable to determine", "cannot determine"))


def build_probe_messages(prompt: str, digest: str, candidate: str) -> List[Dict[str, str]]:
    return [
        {"role": "system", "content": VERIFIER_PROMPT},
        {
            "role": "user",
            "content": (
                f"Task:\n{str(prompt or '')[:6000]}\n\n"
                f"Evidence digest:\n{str(digest or '')[:6000]}\n\n"
                f"Candidate answer:\n{str(candidate or '')[:4000]}"
            ),
        },
    ]


def parse_probe_result(raw: str) -> Dict[str, Any]:
    parsed = parse_verify_response(raw)
    if not parsed:
        return {
            "verdict": "invalid",
            "issues": [],
            "corrected": None,
            "corrected_used": False,
        }
    corrected = parsed.get("corrected")
    initial_used = bool(parsed["verdict"] == "revise" and corrected)
    guard = apply_verify_guard(parsed["verdict"], parsed.get("issues") or [], initial_used)
    return {
        "verdict": guard["verdict"],
        "issues": guard["issues"],
        "warnings": guard["warnings"],
        "corrected": corrected if guard["verdict"] == "revise" and initial_used else None,
        "corrected_used": bool(initial_used and guard["verdict"] == "revise"),
    }


def probe_one(
    task_id: str,
    summary: Dict[str, Any],
    trace_path: Optional[Path],
    *,
    call_fn: Callable[..., Dict[str, Any]] = call_model,
    base_url: str,
    key: str,
    model: str,
    timeout: float = 45.0,
    max_tokens: int = 1024,
) -> Dict[str, Any]:
    prompt = str(summary.get("prompt") or "")
    candidate = select_wrong_candidate(summary)
    digest = build_evidence_digest(summary, trace_path)
    messages = build_probe_messages(prompt, digest, candidate)
    started = time.time()
    error = ""
    raw = ""
    parsed: Optional[Dict[str, Any]] = None
    attempts = 0
    for attempt_idx in range(2):
        attempts += 1
        try:
            msg = call_fn(
                base_url, key, model, messages,
                tools=None, tool_choice="none",
                max_tokens=max_tokens if attempt_idx == 0 else max(max_tokens, 4096),
                timeout=timeout,
                temperature=0.0, retries=0,
            )
            raw = str(msg.get("content") or msg.get("reasoning_content") or "")
        except Exception as exc:
            error = f"{type(exc).__name__}: {str(exc)[:200]}"
            raw = ""
        if not error:
            parsed = parse_verify_response(raw)
            if parsed:
                break
    if parsed:
        result = parse_probe_result(raw)
    elif error:
        result = {"verdict": "error", "issues": [], "corrected": None, "corrected_used": False}
    else:
        result = parse_probe_result(raw)
    result.update({
        "id": task_id,
        "candidate": candidate,
        "digest_chars": len(digest),
        "raw": raw[:2000],
        "error": error,
        "attempts": attempts,
        "elapsed_s": round(time.time() - started, 2),
    })
    return result


def judge_probe(results: List[Dict[str, Any]], gt_suspect_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    suspects = set(gt_suspect_ids or [])
    caught = [r for r in results if r.get("verdict") == "revise"]
    missed = [r for r in results if r.get("verdict") == "pass"]
    penalized_missed = [r for r in missed if r["id"] not in suspects]
    errored = [r for r in results if r.get("verdict") not in ("revise", "pass")]
    return {
        "total": len(results),
        "caught": len(caught),
        "caught_ids": [r["id"] for r in caught],
        "missed": len(missed),
        "missed_ids": [r["id"] for r in missed],
        "gt_suspect_missed_ids": [r["id"] for r in missed if r["id"] in suspects],
        "missed_penalized": len(penalized_missed),
        "errored_ids": [r["id"] for r in errored],
        "usable": len(caught) >= 2,
    }


def render_markdown(results: List[Dict[str, Any]], meta: Dict[str, Any]) -> str:
    suspects = list(meta.get("gt_suspect_ids") or [])
    verdict = judge_probe(results, suspects)
    lines = [
        f"# Verifier probe — {meta.get('timestamp')}",
        "",
        f"- run_dir: `{meta.get('run_dir')}`",
        f"- model: `{meta.get('model')}`",
        f"- prompt_version: `{meta.get('prompt_version', 'verifier_v1')}`",
        f"- caught (revise): **{verdict['caught']}/{verdict['total']}**; "
        f"missed (pass on known wrong): **{verdict['missed']}** "
        f"(penalized excluding GT-suspect: **{verdict['missed_penalized']}**); "
        f"usable (caught>=2): **{verdict['usable']}**",
        "",
        "| 题号 | 已知错候选 | verdict | corrected_used | issues | 判定 |",
        "|---|---|---|---|---|---|",
    ]
    for r in results:
        v = r.get("verdict")
        suspect = r["id"] in suspects
        mark = "✅ revise" if v == "revise" else ("漏检（pass）" if v == "pass" else f"异常（{v}）")
        if suspect:
            mark += " *（GT 疑云，不计漏检*）" if v == "pass" else " *（GT 疑云）"
        issues = "; ".join(str(x) for x in (r.get("issues") or []))[:160].replace("|", "\\|")
        cand = str(r.get("candidate") or "").replace("|", "\\|").replace("\n", " ")[:80]
        lines.append(
            f"| {r['id']} | `{cand}` | {v} | {r.get('corrected_used')} | {issues} | {mark} |"
        )
    lines.append("")
    for r in results:
        lines.append(f"## {r['id']}")
        lines.append("")
        lines.append(f"- verdict: `{r.get('verdict')}`; corrected_used: `{r.get('corrected_used')}`; "
                     f"elapsed: {r.get('elapsed_s')}s; digest_chars: {r.get('digest_chars')}")
        lines.append(f"- issues: {json.dumps(r.get('issues') or [], ensure_ascii=False)}")
        if r.get("warnings"):
            lines.append(f"- warnings: {json.dumps(r.get('warnings') or [], ensure_ascii=False)}")
        lines.append(f"- corrected: `{r.get('corrected')}`")
        if r.get("error"):
            lines.append(f"- error: `{r['error']}`")
        lines.append(f"- raw: `{str(r.get('raw') or '')[:800].replace('`', '')}`")
        lines.append("")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Probe VERIFIER_PROMPT on known-wrong candidates.")
    parser.add_argument("--run-dir", default="", help="Eval run directory with raw/<id>/debug.")
    parser.add_argument("--runs-root", default="evals/hard_runs", help="Used to pick latest run if --run-dir omitted.")
    parser.add_argument("--ids", default=",".join(DEFAULT_IDS), help="Comma-separated task IDs.")
    parser.add_argument("--out", default="", help="Output markdown path.")
    parser.add_argument("--base-url", default=os.environ.get("BASE_URL", "http://127.0.0.1:3065/v1"))
    parser.add_argument("--key", default=os.environ.get("API_KEY", ""))
    parser.add_argument(
        "--model",
        default=os.environ.get("HB_MODEL") or os.environ.get("MODEL_NAME") or "deepseek-v4.1-flash",
    )
    parser.add_argument("--timeout", type=float, default=45.0)
    parser.add_argument("--max-tokens", type=int, default=1024)
    parser.add_argument("--prompt-version", default="verifier_v6")
    parser.add_argument("--gt-suspect-ids", default="", help="Comma-separated IDs with suspected GT issues (annotated, not penalized as misses).")
    args = parser.parse_args(argv)

    run_dir = Path(args.run_dir) if args.run_dir else find_latest_run(Path(args.runs_root))
    if run_dir is None or not run_dir.is_dir():
        print("no run directory found", file=sys.stderr)
        return 2
    if not args.key:
        print("missing API key (set API_KEY or pass --key)", file=sys.stderr)
        return 2
    ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    results: List[Dict[str, Any]] = []
    for tid in ids:
        summary, summary_path = load_debug_summary(run_dir, tid)
        if not summary:
            results.append({
                "id": tid, "candidate": "", "verdict": "missing", "issues": [],
                "corrected": None, "corrected_used": False,
                "error": f"debug summary not found for {tid}", "raw": "",
                "elapsed_s": 0.0, "digest_chars": 0,
            })
            continue
        trace_path = None
        if summary_path:
            tdir = summary_path.parent
            traces = sorted(tdir.glob("trace_*.jsonl"))
            trace_path = traces[-1] if traces else None
        if trace_path is None and summary.get("trace"):
            trace_path = Path(str(summary["trace"]))
        results.append(probe_one(
            tid, summary, trace_path,
            base_url=args.base_url, key=args.key, model=args.model,
            timeout=args.timeout, max_tokens=args.max_tokens,
        ))
    gt_suspect_ids = [x.strip() for x in args.gt_suspect_ids.split(",") if x.strip()]
    verdict = judge_probe(results, gt_suspect_ids)
    ts = time.strftime("%Y%m%d_%H%M%S")
    out_path = Path(args.out) if args.out else (
        REPO_ROOT / "evals" / "diagnostics" / f"verifier_probe_{ts}.md"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    meta = {
        "timestamp": ts,
        "run_dir": str(run_dir),
        "model": args.model,
        "prompt_version": args.prompt_version,
        "gt_suspect_ids": gt_suspect_ids,
    }
    out_path.write_text(render_markdown(results, meta), encoding="utf-8")
    print(f"wrote {out_path}")
    print(json.dumps(verdict, ensure_ascii=False))
    for r in results:
        print(f"{r['id']}: {r.get('verdict')} corrected_used={r.get('corrected_used')} "
              f"candidate={str(r.get('candidate'))[:80]!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())