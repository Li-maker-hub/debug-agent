"""Report primary quality metrics and secondary health metrics for eval runs.

Primary metrics (task success, field accuracy, refusal/false-refusal rates,
average rounds, token usage) are separated from health counters
(timeouts/format errors) and every failed task is classified into one of the
eight failure categories:

  检索未召回 / 证据矛盾 / 格式错 / 门禁误杀 / 超时 / 算错 / 契约误判 / 模型拒答

Supported inputs:
  * a replay report JSON (``evals/report.json`` with a ``cases`` list)
  * a ``result.json`` file or a directory tree containing ``result.json``
  * a JSONL file of task records

Usage:
  python scripts/report_metrics.py --input evals/report.json
  python scripts/report_metrics.py --input research/heldout_runs/... --answers evals/heldout/answers.jsonl
  python scripts/report_metrics.py --input ... --out /tmp/metrics.json
  python scripts/report_metrics.py --verify-manifests
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

FAILURE_ORDER = [
    "retrieval_miss",
    "evidence_conflict",
    "format_error",
    "gate_false_reject",
    "timeout",
    "wrong_answer",
    "contract_misjudge",
    "model_refusal",
]
FAILURE_LABELS = {
    "retrieval_miss": "检索未召回",
    "evidence_conflict": "证据矛盾",
    "format_error": "格式错",
    "gate_false_reject": "门禁误杀",
    "timeout": "超时",
    "wrong_answer": "算错",
    "contract_misjudge": "契约误判",
    "model_refusal": "模型拒答",
}
_ALIASES = {label: key for key, label in FAILURE_LABELS.items()}
_ALIASES.update({
    "retrieval": "retrieval_miss",
    "wrong": "wrong_answer",
    "arithmetic": "wrong_answer",
    "gate_false_rejection": "gate_false_reject",
    "false_reject": "gate_false_reject",
    "false_refusal": "gate_false_reject",
    "contract": "contract_misjudge",
    "refusal": "model_refusal",
    "model_refused": "model_refusal",
    "parse_error": "format_error",
})

_REFUSAL_RE = re.compile(
    r"^(?:无法确定|无法回答|不能确定|不确定|不知道|暂无法确定|缺乏证据|证据不足|"
    r"unable\s+to\s+determine|cannot\s+determine|can't\s+determine|"
    r"not\s+enough\s+information|insufficient\s+evidence|unknown|i\s+don't\s+know)"
    r"(?:\s|[。.!！:：;；,，(（].*)?$",
    re.I,
)
_NUMBER_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")


def is_refusal(answer: str) -> bool:
    return bool(_REFUSAL_RE.match(str(answer or "").strip()))


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip()).strip("\"'`")


_EXACT_STRIP = "\"'`“”‘’()（）[]【】{}<>《》.,，。!！?？:：;；、"


def _norm_exact(text: str) -> str:
    """General exact/accept normalization.

    - NFKC folds full-width ASCII forms into half-width.
    - Whitespace around CJK characters is removed ("8 月 18 日" == "8月18日");
      other whitespace runs collapse to one space (English word boundaries stay).
    - Leading/trailing punctuation and quotes are stripped.
    - Case is preserved.
    """
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s*([\u4e00-\u9fff])\s*", r"\1", s)
    s = s.strip(_EXACT_STRIP).strip()
    return s


def _as_number(text: str) -> Optional[float]:
    text = str(text or "").replace(",", "").replace("，", "").strip()
    if text.endswith("%"):
        text = text[:-1].strip()
    m = _NUMBER_RE.search(text)
    if not m:
        return None
    try:
        return float(m.group(0))
    except Exception:
        return None


def grade_field(answer: str, spec: Dict[str, Any]) -> bool:
    """Grade one answer/field against a flexible answer specification."""
    ans = _norm(answer)
    if "regex" in spec:
        try:
            return bool(re.search(str(spec["regex"]), str(answer or ""), re.S))
        except re.error:
            return False
    expected = spec.get("answer")
    if expected is None and "accept" in spec and spec["accept"]:
        expected = spec["accept"][0]
    if expected is None:
        return False
    grader = str(spec.get("grader") or ("numeric" if isinstance(expected, (int, float)) else "exact"))
    if grader == "numeric":
        actual_num = _as_number(str(answer or ""))
        expected_num = _as_number(str(expected))
        if actual_num is None or expected_num is None:
            return False
        tol = spec.get("tolerance")
        if tol is None:
            tol = 1e-9
        return abs(actual_num - expected_num) <= float(tol) + 1e-12
    if grader == "regex":
        try:
            return bool(re.search(str(expected), str(answer or "")))
        except re.error:
            return False
    if grader == "contains":
        return _norm(expected).lower() in ans.lower()
    if grader == "set":
        raw = re.split(r"[,，;；|\n]+", ans)
        actual_set = {_norm_exact(x).lower() for x in raw if _norm_exact(x)}
        exp_set = {_norm_exact(str(x)).lower() for x in (spec.get("accept") or [expected])}
        return actual_set == exp_set
    # exact / default: general unicode/whitespace/punctuation normalization
    accept = spec.get("accept")
    candidates = [str(expected)] + [str(x) for x in accept] if isinstance(accept, list) else [str(expected)]
    norm_actual = _norm_exact(answer)
    if norm_actual in [_norm_exact(c) for c in candidates]:
        return True
    return False


def grade_record(answer: str, spec: Optional[Dict[str, Any]]) -> Tuple[Optional[bool], int, int]:
    """Return (success, fields_correct, fields_total)."""
    if not spec:
        return None, 0, 1
    fields = spec.get("fields")
    if isinstance(fields, list) and fields:
        sep = str(spec.get("separator") or r"[;；\n|]+")
        parts = [_norm(p) for p in re.split(sep, str(answer or "")) if _norm(p)]
        correct = 0
        for idx, field_spec in enumerate(fields):
            fspec = field_spec if isinstance(field_spec, dict) else {"answer": field_spec}
            part = parts[idx] if idx < len(parts) else ""
            if grade_field(part, fspec):
                correct += 1
        return correct == len(fields), correct, len(fields)
    ok = grade_field(answer, spec)
    return ok, (1 if ok else 0), 1


def _load_answers(path: Optional[Path]) -> Dict[str, Dict[str, Any]]:
    mapping: Dict[str, Dict[str, Any]] = {}
    if path is None or not path.is_file():
        return mapping
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except Exception:
            continue
        if isinstance(item, dict) and item.get("id") is not None:
            mapping[str(item["id"])] = item
    return mapping


def _maybe_summary_for(run_dir: Path) -> Dict[str, Any]:
    debug = run_dir / "debug"
    if not debug.is_dir():
        return {}
    summaries = sorted(debug.glob("summary_*.json"), key=lambda p: p.stat().st_mtime)
    if not summaries:
        return {}
    try:
        data = json.loads(summaries[-1].read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _load_json_file(path: Path) -> List[Dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for key in ("cases", "results", "records", "tasks"):
            if isinstance(data.get(key), list):
                return [x for x in data[key] if isinstance(x, dict)]
        return [data]
    return []


def load_records(inputs: Iterable[Path]) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    for path in inputs:
        if path.is_dir():
            result_files = sorted(path.rglob("result.json"))
            if result_files:
                for rf in result_files:
                    try:
                        items = _load_json_file(rf)
                    except Exception:
                        continue
                    summary = _maybe_summary_for(rf.parent)
                    for item in items:
                        if summary:
                            item.setdefault("gate", summary.get("gate"))
                            summary_gate = summary.get("gate") if isinstance(summary.get("gate"), dict) else {}
                            if "refusal_rescue" not in item and isinstance(summary_gate.get("refusal_rescue"), dict):
                                item["refusal_rescue"] = summary_gate.get("refusal_rescue")
                            item.setdefault("task_score", summary.get("task_score"))
                            item.setdefault("llm_summary", summary.get("llm_summary"))
                            item.setdefault("llm_calls", summary.get("llm_calls"))
                            item.setdefault("rounds", summary.get("research_rounds") or summary.get("rounds"))
                            for key in (
                                "plan", "plan_source", "model_routing", "model_usage",
                                "verify", "verify_report", "samples", "reflection_attempts",
                                "answer_evidence_ids", "evidence_coverage",
                                "evidence_total", "evidence_shown",
                            ):
                                if key in summary:
                                    item.setdefault(key, summary.get(key))
                        records.append(item)
                continue
            for f in sorted(path.glob("*.jsonl")):
                records.extend(load_records([f]))
            continue
        if path.suffix.lower() == ".jsonl":
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except Exception:
                    continue
                if isinstance(item, dict):
                    records.append(item)
            continue
        records.extend(_load_json_file(path))
    return records


def _canonical_failure(value: Any) -> Optional[str]:
    if not value:
        return None
    key = str(value).strip()
    if key in FAILURE_LABELS:
        return key
    if key in _ALIASES:
        return _ALIASES[key]
    low = key.lower()
    if low in FAILURE_LABELS:
        return low
    return _ALIASES.get(low)


def _reasons_text(rec: Dict[str, Any]) -> str:
    parts: List[str] = []
    for key in ("reason", "reasons", "warnings", "detail", "error", "failure_reason", "remarks"):
        v = rec.get(key)
        if isinstance(v, list):
            parts.extend(str(x) for x in v)
        elif v:
            parts.append(str(v))
    gate = rec.get("gate")
    if isinstance(gate, dict):
        for key in ("reasons", "warnings", "uncertainty_state", "rejection_reason"):
            v = gate.get(key)
            if isinstance(v, list):
                parts.extend(str(x) for x in v)
            elif v:
                parts.append(str(v))
    return " ".join(parts).lower()


def _record_health(rec: Dict[str, Any]) -> Tuple[bool, bool]:
    detail = " ".join(
        str(rec.get(k) or "") for k in ("detail", "error", "failure_reason")
    ).lower()
    timeout = bool(rec.get("timed_out") or rec.get("timeout") or rec.get("is_timeout"))
    if rec.get("model_unavailable") is True:
        timeout = True
    if not timeout and any(x in detail for x in ("timed out", "timeout", "超时")):
        timeout = True
    format_error = bool(
        rec.get("format_error") or rec.get("parse_error") or rec.get("invalid_json")
    )
    if rec.get("hb_result_valid") is False:
        format_error = True
    checks = rec.get("checks")
    if isinstance(checks, dict):
        if checks.get("hb_result_valid") is False:
            format_error = True
        if checks.get("trace_jsonl_valid") is False:
            format_error = True
    if not format_error and any(
        x in detail
        for x in (
            "invalid json",
            "malformed <hb_result>",
            "expected exactly one <hb_result>",
            "expected exactly 3 stdout lines",
            "hb_result missing keys",
            "hb_result trace is not",
            "trace file is empty",
            "failed to prepare workspace",
        )
    ):
        format_error = True
    return timeout, format_error


def _classify_failure(
    rec: Dict[str, Any],
    answer: str,
    refused: bool,
    success: bool,
    format_error: bool,
    health_timeout: bool,
    category: str,
) -> str:
    explicit = _canonical_failure(rec.get("failure_category"))
    if explicit:
        return explicit
    if health_timeout:
        return "timeout"
    reasons = _reasons_text(rec)
    gate = rec.get("gate") if isinstance(rec.get("gate"), dict) else {}
    if refused:
        gate_not_ok = (
            bool(rec.get("submission_blocked"))
            or (bool(gate) and (
                gate.get("ok") is False
                or gate.get("used_fallback")
                or gate.get("submission_blocked")
                or "fallback" in reasons
                or "unable to determine" in reasons
            ))
        )
        if gate_not_ok or _canonical_failure(rec.get("failure_kind")) == "gate_false_reject":
            return "gate_false_reject"
        if "gate_false" in reasons or "门禁" in reasons or "误拒" in reasons:
            return "gate_false_reject"
        return "model_refusal"
    if any(
        k in reasons
        for k in (
            "numeric_only_violated",
            "json_schema",
            "multi_field_incomplete",
            "multi_field_duplicate",
            "strict_output_format",
            "too_long_for_contract",
            "contract_misjudge",
            "contract_",
        )
    ) or (record_source_is_fallback(rec) and "contract" in reasons):
        return "contract_misjudge"
    if format_error or any(
        k in reasons
        for k in (
            "invalid_json",
            "finalizer_invalid_json",
            "finalizer_schema",
            "finalizer_answer_not_string",
            "format_error",
            "format_error_or_malformed",
            "malformed",
            "empty answer",
            "空正文",
        )
    ):
        return "format_error"
    if any(k in reasons for k in ("evidence_conflict", "contradict", "conflict", "证据矛盾", "矛盾")):
        return "evidence_conflict"
    if category == "web" or any(
        k in reasons
        for k in (
            "retrieval",
            "no_results",
            "not_found",
            "coverage",
            "web_fetch",
            "web_search",
            "search",
            "fetch",
            "network",
            "blocked",
            "missing_evidence",
            "no_evidence",
            "not enough evidence",
        )
    ):
        return "retrieval_miss"
    return "wrong_answer"


def record_source_is_fallback(rec: Dict[str, Any]) -> bool:
    return str(rec.get("contract_source") or "").lower() in {"fallback", "heuristic", "default"}


def normalize_records(
    raw_records: List[Dict[str, Any]],
    answers: Dict[str, Dict[str, Any]],
    task_meta: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    normalized: List[Dict[str, Any]] = []
    task_meta = task_meta or {}
    inferred_contract_tasks = 0
    estimated_model_calls_tasks = 0
    for idx, rec in enumerate(raw_records):
        rid = str(rec.get("id") or rec.get("task_id") or rec.get("case_id") or f"rec_{idx+1}")
        category = str(rec.get("category") or rec.get("type") or rec.get("task_type") or rec.get("family") or "unknown").lower()
        answer = rec.get("answer")
        if answer is None:
            answer = rec.get("agent_answer", rec.get("output", rec.get("model_answer", "")))
        answer = str(answer or "").strip()

        spec: Optional[Dict[str, Any]] = None
        ans_map_entry = answers.get(rid) or answers.get(rid.split("_")[0] if "_" in rid else rid)
        if ans_map_entry:
            spec = dict(ans_map_entry)
        else:
            exp = rec.get("expected")
            if isinstance(exp, dict) and exp:
                spec = dict(exp)
                if "answer" in spec and "grader" not in spec:
                    spec["grader"] = str(rec.get("grader") or "exact")
            elif rec.get("truth") is not None or rec.get("expected_answer") is not None:
                spec = {
                    "answer": rec.get("truth", rec.get("expected_answer")),
                    "grader": str(rec.get("match_type") or rec.get("grader") or "exact"),
                    "accept": rec.get("accept") or rec.get("accept_answers"),
                    "tolerance": rec.get("tolerance"),
                }
                spec = {k: v for k, v in spec.items() if v is not None}

        graded_ok, fields_correct, fields_total = grade_record(answer, spec)
        success_flag = rec.get("ok")
        if isinstance(success_flag, str):
            success_flag = success_flag.lower() in ("true", "pass", "passed", "ok", "1")
        if success_flag is None:
            for key in ("correct", "passed", "success"):
                if isinstance(rec.get(key), bool):
                    success_flag = rec[key]
                    break
        success = bool(success_flag) if isinstance(success_flag, bool) else bool(graded_ok)
        if spec is None:
            fields_total = 1
            fields_correct = 1 if success else 0

        refused = is_refusal(answer)
        timeout, format_error = _record_health(rec)
        failure = None if success else _classify_failure(
            rec, answer, refused, success, format_error, timeout, category
        )
        # A refusal is a false refusal only when the expected spec exists and
        # does not allow a refusal answer.
        allow_refusal = bool(spec and spec.get("allow_refusal"))
        false_refusal = bool(refused and spec is not None and not allow_refusal)
        if spec is None:
            # In replay reports, a refusal that failed an expectation is a
            # false refusal unless the expectation explicitly allowed it.
            false_refusal = bool(refused and not success and not allow_refusal)

        rounds: Optional[float] = None
        for key in ("rounds", "research_rounds", "steps"):
            v = rec.get(key)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                rounds = float(v)
                break
        model_calls: Optional[float] = None
        for key in ("model_calls", "llm_calls_count"):
            v = rec.get(key)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                model_calls = float(v)
                break
        if rounds is None and model_calls is not None:
            rounds = float(max(0, int(model_calls) - 1))

        contract_calls: Optional[float] = None
        for key in ("contract_calls", "contract_model_calls"):
            v = rec.get(key)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                contract_calls = float(v)
                break
        if contract_calls is None and isinstance(rec.get("llm_calls"), list):
            contract_calls = float(sum(
                1 for call in rec["llm_calls"]
                if isinstance(call, dict) and str(call.get("phase") or "") == "contract"
            ))
        if contract_calls is None and str(rec.get("contract_source") or "").lower() == "model":
            contract_calls = 1.0
            inferred_contract_tasks += 1
        # Older prediction files only carried rounds/contract_source.  Estimate
        # the model-call denominator for the contract share as
        # rounds + contract_calls, and say so in the log instead of hiding it.
        if model_calls is None and isinstance(rounds, (int, float)):
            est_contract = float(contract_calls) if isinstance(contract_calls, (int, float)) else 0.0
            model_calls = float(max(0, int(round(rounds))) + int(est_contract))
            estimated_model_calls_tasks += 1

        tokens: Optional[float] = None
        for key in ("tokens", "total_tokens", "tokens_used"):
            v = rec.get(key)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                tokens = float(v)
                break
        if tokens is None:
            usage = rec.get("usage")
            if isinstance(usage, dict):
                total = usage.get("total_tokens")
                if total is None and (usage.get("prompt_tokens") or usage.get("completion_tokens")):
                    total = (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0)
                if isinstance(total, (int, float)):
                    tokens = float(total)
        if tokens is None and isinstance(rec.get("llm_summary"), dict):
            ls = rec["llm_summary"]
            total = ls.get("total_tokens")
            if total is None and (ls.get("provider_prompt_tokens") or ls.get("provider_completion_tokens")):
                total = (ls.get("provider_prompt_tokens") or 0) + (ls.get("provider_completion_tokens") or 0)
            if isinstance(total, (int, float)):
                tokens = float(total)

        elapsed: Optional[float] = None
        v = rec.get("elapsed_s")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            elapsed = float(v)
        exit_code = rec.get("exit_code")
        crash = bool(rec.get("crash")) or (
            isinstance(exit_code, int) and not isinstance(exit_code, bool) and exit_code != 0
        )

        gate_obj = rec.get("gate") if isinstance(rec.get("gate"), dict) else {}
        verify = rec.get("verify") if isinstance(rec.get("verify"), dict) else (
            gate_obj.get("verify") if isinstance(gate_obj.get("verify"), dict) else (
                rec.get("verify_report") if isinstance(rec.get("verify_report"), dict) else {}
            )
        )
        samples = rec.get("samples") if isinstance(rec.get("samples"), dict) else (
            gate_obj.get("samples") if isinstance(gate_obj.get("samples"), dict) else {}
        )
        rescue = rec.get("refusal_rescue") if isinstance(rec.get("refusal_rescue"), dict) else (
            gate_obj.get("refusal_rescue") if isinstance(gate_obj.get("refusal_rescue"), dict) else {}
        )
        rescue_triggered = bool(rescue.get("triggered"))
        rescue_accepted = bool(rescue.get("accepted"))
        rescue_rescued = rescue_accepted and bool(str(rescue.get("rescued_answer") or "").strip())
        rescue_reason = str(rescue.get("reason") or "")
        routing = rec.get("model_routing") if isinstance(rec.get("model_routing"), dict) else {}
        model_usage = rec.get("model_usage") if isinstance(rec.get("model_usage"), dict) else {}
        plan = rec.get("plan") if isinstance(rec.get("plan"), dict) else {}
        plan_source = str(rec.get("plan_source") or ("model" if plan else ""))
        verify_triggered = bool(verify.get("triggered"))
        verify_verdict = str(verify.get("verdict") or ("skipped" if verify.get("triggered") is False else "none"))
        verify_corrected = bool(verify.get("corrected_used"))
        try:
            samples_count = int(samples.get("count") or samples.get("requested") or 1)
        except Exception:
            samples_count = 1
        samples_enabled = bool(samples.get("enabled")) and samples_count > 1
        routing_enabled = bool(routing.get("enabled"))
        meta = task_meta.get(rid) or {}
        difficulty = str(rec.get("difficulty") or meta.get("difficulty") or "unknown").lower()
        raw_answer_ids = rec.get("answer_evidence_ids")
        if raw_answer_ids is None:
            raw_answer_ids = gate_obj.get("answer_evidence_ids")
        if not isinstance(raw_answer_ids, list):
            raw_answer_ids = []
        answer_evidence_ids = [str(x) for x in raw_answer_ids if str(x or "").strip()]
        coverage_val = rec.get("evidence_coverage")
        if coverage_val is None:
            coverage_val = gate_obj.get("evidence_coverage")
        try:
            evidence_coverage = float(coverage_val) if coverage_val is not None else 0.0
        except (TypeError, ValueError):
            evidence_coverage = 0.0
        try:
            evidence_total = int(rec.get("evidence_total") or 0)
        except (TypeError, ValueError):
            evidence_total = 0
        try:
            evidence_shown = int(rec.get("evidence_shown") or 0)
        except (TypeError, ValueError):
            evidence_shown = 0

        normalized.append({
            "id": rid,
            "category": category,
            "difficulty": difficulty,
            "success": success,
            "fields_correct": fields_correct,
            "fields_total": fields_total,
            "refused": refused,
            "false_refusal": false_refusal,
            "failure": failure,
            "timeout": timeout,
            "format_error": format_error,
            "crash": crash,
            "rounds": rounds,
            "model_calls": model_calls,
            "contract_calls": contract_calls,
            "tokens": tokens,
            "elapsed_s": elapsed,
            "has_spec": spec is not None,
            "allow_refusal": allow_refusal,
            "plan_source": plan_source,
            "verify_triggered": verify_triggered,
            "verify_verdict": verify_verdict,
            "verify_corrected_used": verify_corrected,
            "refusal_rescue_triggered": rescue_triggered,
            "refusal_rescue_accepted": rescue_accepted,
            "refusal_rescue_rescued": rescue_rescued,
            "refusal_rescue_reason": rescue_reason,
            "samples_enabled": samples_enabled,
            "samples_count": samples_count if samples_enabled else 1,
            "routing_enabled": routing_enabled,
            "routing_tier": str(routing.get("tier") or "") if routing_enabled else "",
            "routed_model": str(routing.get("active_model") or "") if routing_enabled else "",
            "model_usage": model_usage,
            "answer_evidence_ids": answer_evidence_ids,
            "evidence_coverage": evidence_coverage,
            "evidence_total": evidence_total,
            "evidence_shown": evidence_shown,
        })
    if inferred_contract_tasks:
        print(
            f"[report_metrics] contract_calls missing for {inferred_contract_tasks} task(s); "
            "inferred 1 per task from contract_source=model",
            file=sys.stderr,
        )
    if estimated_model_calls_tasks:
        print(
            f"[report_metrics] model_calls missing for {estimated_model_calls_tasks} task(s); "
            "estimated model_calls = rounds + contract_calls for contract_call_model_share",
            file=sys.stderr,
        )
    return normalized


def compute_metrics(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(records)
    if n == 0:
        return {
            "n": 0, "primary": {}, "health": {},
            "failure_categories": {k: 0 for k in FAILURE_ORDER},
            "by_category": {}, "by_difficulty": {}, "by_category_difficulty": {},
            "phase1": {"plan_sources": {}, "verify_verdicts": {}},
        }
    successes = sum(1 for r in records if r["success"])
    fields_total = sum(r["fields_total"] for r in records)
    fields_correct = sum(r["fields_correct"] for r in records)
    refusals = sum(1 for r in records if r["refused"])
    false_refusals = sum(1 for r in records if r["false_refusal"])
    # denominator for false-refusal rate: all tasks that expected a real answer
    expected_answer_tasks = sum(
        1 for r in records if not r.get("allow_refusal")
    )
    if expected_answer_tasks == 0:
        expected_answer_tasks = n
    rounds_vals = [r["rounds"] for r in records if isinstance(r["rounds"], (int, float))]
    tokens_vals = [r["tokens"] for r in records if isinstance(r["tokens"], (int, float))]
    elapsed_vals = [r["elapsed_s"] for r in records if isinstance(r.get("elapsed_s"), (int, float))]
    contract_vals = [r["contract_calls"] for r in records if isinstance(r["contract_calls"], (int, float))]
    model_call_vals = [r["model_calls"] for r in records if isinstance(r["model_calls"], (int, float))]
    contract_total = int(sum(contract_vals)) if contract_vals else 0
    contract_tasks = sum(1 for v in contract_vals if v > 0)
    model_calls_total = int(sum(model_call_vals)) if model_call_vals else 0
    failure_counts = {k: 0 for k in FAILURE_ORDER}
    for r in records:
        if not r["success"] and r["failure"] in failure_counts:
            failure_counts[r["failure"]] += 1
        elif not r["success"]:
            failure_counts["wrong_answer"] += 1
    timeout_count = sum(1 for r in records if r["timeout"])
    format_error_count = sum(1 for r in records if r["format_error"])
    crash_count = sum(1 for r in records if r.get("crash"))
    by_category: Dict[str, Dict[str, Any]] = {}
    for cat in sorted({str(r.get("category") or "unknown") for r in records}):
        sub = [r for r in records if str(r.get("category") or "unknown") == cat]
        sn = len(sub)
        s_successes = sum(1 for r in sub if r["success"])
        s_fields_total = sum(r["fields_total"] for r in sub)
        s_fields_correct = sum(r["fields_correct"] for r in sub)
        s_expected = sum(1 for r in sub if not r.get("allow_refusal")) or sn
        s_refusals = sum(1 for r in sub if r["refused"])
        s_false_refusals = sum(1 for r in sub if r["false_refusal"])
        s_rounds = [r["rounds"] for r in sub if isinstance(r["rounds"], (int, float))]
        s_tokens = [r["tokens"] for r in sub if isinstance(r["tokens"], (int, float))]
        s_elapsed = [r["elapsed_s"] for r in sub if isinstance(r.get("elapsed_s"), (int, float))]
        s_failures = {k: 0 for k in FAILURE_ORDER}
        for r in sub:
            if not r["success"]:
                key = r["failure"] if r.get("failure") in s_failures else "wrong_answer"
                s_failures[key] += 1
        by_category[cat] = {
            "n": sn,
            "task_successes": s_successes,
            "task_success_rate": round(s_successes / sn, 4) if sn else 0.0,
            "field_accuracy": round(s_fields_correct / s_fields_total, 4) if s_fields_total else 0.0,
            "fields_correct": s_fields_correct,
            "fields_total": s_fields_total,
            "refusal_rate": round(s_refusals / sn, 4) if sn else 0.0,
            "false_refusal_rate": round(s_false_refusals / s_expected, 4) if s_expected else 0.0,
            "avg_rounds": round(sum(s_rounds) / len(s_rounds), 3) if s_rounds else None,
            "avg_tokens": round(sum(s_tokens) / len(s_tokens), 1) if s_tokens else None,
            "avg_elapsed_s": round(sum(s_elapsed) / len(s_elapsed), 3) if s_elapsed else None,
            "failure_categories": s_failures,
        }

    def _subset_stats(sub: List[Dict[str, Any]]) -> Dict[str, Any]:
        sn = len(sub)
        s_ok = sum(1 for r in sub if r["success"])
        s_fields_total = sum(r["fields_total"] for r in sub)
        s_fields_correct = sum(r["fields_correct"] for r in sub)
        s_rounds = [r["rounds"] for r in sub if isinstance(r["rounds"], (int, float))]
        s_tokens = [r["tokens"] for r in sub if isinstance(r["tokens"], (int, float))]
        s_elapsed = [r["elapsed_s"] for r in sub if isinstance(r.get("elapsed_s"), (int, float))]
        return {
            "n": sn,
            "task_successes": s_ok,
            "task_success_rate": round(s_ok / sn, 4) if sn else 0.0,
            "field_accuracy": round(s_fields_correct / s_fields_total, 4) if s_fields_total else 0.0,
            "avg_rounds": round(sum(s_rounds) / len(s_rounds), 3) if s_rounds else None,
            "avg_tokens": round(sum(s_tokens) / len(s_tokens), 1) if s_tokens else None,
            "avg_elapsed_s": round(sum(s_elapsed) / len(s_elapsed), 3) if s_elapsed else None,
        }

    by_difficulty: Dict[str, Dict[str, Any]] = {}
    for diff in sorted({str(r.get("difficulty") or "unknown") for r in records}):
        sub = [r for r in records if str(r.get("difficulty") or "unknown") == diff]
        by_difficulty[diff] = _subset_stats(sub)
    by_category_difficulty: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for cat in sorted({str(r.get("category") or "unknown") for r in records}):
        for diff in sorted({str(r.get("difficulty") or "unknown") for r in records}):
            sub = [
                r for r in records
                if str(r.get("category") or "unknown") == cat
                and str(r.get("difficulty") or "unknown") == diff
            ]
            if sub:
                by_category_difficulty.setdefault(cat, {})[diff] = _subset_stats(sub)

    plan_sources: Dict[str, int] = {}
    verify_verdicts: Dict[str, int] = {}
    routing_tiers: Dict[str, int] = {}
    routed_models: Dict[str, int] = {}
    model_usage_agg: Dict[str, Dict[str, float]] = {}
    verify_triggered = verify_corrected = samples_enabled = routing_enabled = 0
    rescue_triggered = rescue_accepted = rescue_rescued = 0
    rescue_reasons: Dict[str, int] = {}
    samples_total = 0
    for r in records:
        src = str(r.get("plan_source") or "none")
        plan_sources[src] = plan_sources.get(src, 0) + 1
        if r.get("verify_triggered"):
            verify_triggered += 1
            verdict = str(r.get("verify_verdict") or "unknown")
            verify_verdicts[verdict] = verify_verdicts.get(verdict, 0) + 1
        if r.get("verify_corrected_used"):
            verify_corrected += 1
        if r.get("refusal_rescue_triggered"):
            rescue_triggered += 1
        if r.get("refusal_rescue_accepted"):
            rescue_accepted += 1
        if r.get("refusal_rescue_rescued"):
            rescue_rescued += 1
        reason = str(r.get("refusal_rescue_reason") or "")
        if reason:
            rescue_reasons[reason] = rescue_reasons.get(reason, 0) + 1
        if r.get("samples_enabled"):
            samples_enabled += 1
            samples_total += int(r.get("samples_count") or 1)
        if r.get("routing_enabled"):
            routing_enabled += 1
            tier = str(r.get("routing_tier") or "unknown")
            routing_tiers[tier] = routing_tiers.get(tier, 0) + 1
            model = str(r.get("routed_model") or "unknown")
            routed_models[model] = routed_models.get(model, 0) + 1
        usage = r.get("model_usage")
        if isinstance(usage, dict):
            for model, item in usage.items():
                if not isinstance(item, dict):
                    continue
                target = model_usage_agg.setdefault(str(model), {})
                for k in (
                    "calls", "elapsed_ms", "prompt_tokens_est",
                    "provider_prompt_tokens", "provider_completion_tokens",
                ):
                    v = item.get(k)
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        target[k] = target.get(k, 0.0) + float(v)
    plan_model = plan_sources.get("model", 0)
    plan_fallback = plan_sources.get("fallback", 0)
    cited_answers = sum(1 for r in records if r.get("answer_evidence_ids"))
    uncited_answers = n - cited_answers
    coverage_vals = [
        float(r.get("evidence_coverage") or 0.0) for r in records
        if isinstance(r.get("evidence_coverage"), (int, float))
    ]
    evidence_total_sum = int(sum(int(r.get("evidence_total") or 0) for r in records))
    evidence_shown_sum = int(sum(int(r.get("evidence_shown") or 0) for r in records))
    cited_evidence_rate = round(cited_answers / n, 4) if n else 0.0
    citations = {
        "cited_answers": cited_answers,
        "uncited_answers": uncited_answers,
        "cited_evidence_rate": cited_evidence_rate,
        "avg_evidence_coverage": round(sum(coverage_vals) / len(coverage_vals), 4) if coverage_vals else 0.0,
        "evidence_total": evidence_total_sum,
        "evidence_shown": evidence_shown_sum,
    }
    phase1 = {
        "plan_sources": plan_sources,
        "plan_model_tasks": plan_model,
        "plan_fallback_tasks": plan_fallback,
        "plan_triggered_tasks": plan_model + plan_fallback,
        "plan_triggered_ratio": round((plan_model + plan_fallback) / n, 4) if n else 0.0,
        "verify_triggered_tasks": verify_triggered,
        "verify_triggered_ratio": round(verify_triggered / n, 4) if n else 0.0,
        "verify_verdicts": verify_verdicts,
        "verify_corrected_used_tasks": verify_corrected,
        "refusal_rescue_triggered_tasks": rescue_triggered,
        "refusal_rescue_triggered_ratio": round(rescue_triggered / n, 4) if n else 0.0,
        "refusal_rescue_accepted_tasks": rescue_accepted,
        "refusal_rescue_rescued_tasks": rescue_rescued,
        "refusal_rescue_reasons": rescue_reasons,
        "samples_enabled_tasks": samples_enabled,
        "samples_enabled_ratio": round(samples_enabled / n, 4) if n else 0.0,
        "samples_total": samples_total if samples_enabled else n,
        "samples_avg_per_task": round(samples_total / samples_enabled, 3) if samples_enabled else 1.0,
        "routing_enabled_tasks": routing_enabled,
        "routing_enabled_ratio": round(routing_enabled / n, 4) if n else 0.0,
        "routing_tiers": routing_tiers,
        "routed_models": routed_models,
        "model_usage_by_model": model_usage_agg,
    }
    return {
        "n": n,
        "primary": {
            "task_success_rate": round(successes / n, 4),
            "task_successes": successes,
            "field_accuracy": round(fields_correct / fields_total, 4) if fields_total else 0.0,
            "fields_correct": fields_correct,
            "fields_total": fields_total,
            "refusal_rate": round(refusals / n, 4),
            "refusals": refusals,
            "false_refusal_rate": round(false_refusals / expected_answer_tasks, 4),
            "false_refusals": false_refusals,
            "expected_answer_tasks": expected_answer_tasks,
            "avg_rounds": round(sum(rounds_vals) / len(rounds_vals), 3) if rounds_vals else None,
            "contract_model_calls": contract_total,
            "tasks_with_contract_model_call": contract_tasks,
            "contract_call_task_ratio": round(contract_tasks / n, 4),
            "contract_call_model_share": round(contract_total / model_calls_total, 4) if model_calls_total else None,
            "total_tokens": int(sum(tokens_vals)) if tokens_vals else None,
            "avg_tokens": round(sum(tokens_vals) / len(tokens_vals), 1) if tokens_vals else None,
            "avg_elapsed_s": round(sum(elapsed_vals) / len(elapsed_vals), 3) if elapsed_vals else None,
            "cited_evidence_rate": cited_evidence_rate,
            "cited_answers": cited_answers,
            "uncited_answers": uncited_answers,
            "avg_evidence_coverage": citations["avg_evidence_coverage"],
        },
        "citations": citations,
        "health": {
            "timeouts": timeout_count,
            "format_errors": format_error_count,
            "crashes": crash_count,
            "ok": timeout_count == 0 and format_error_count == 0 and crash_count == 0,
        },
        "failure_categories": failure_counts,
        "failure_labels_zh": {k: FAILURE_LABELS[k] for k in FAILURE_ORDER},
        "by_category": by_category,
        "by_difficulty": by_difficulty,
        "by_category_difficulty": by_category_difficulty,
        "phase1": phase1,
    }


def format_markdown(metrics: Dict[str, Any]) -> str:
    p = metrics.get("primary") or {}
    h = metrics.get("health") or {}
    f = metrics.get("failure_categories") or {}
    lines = [
        f"## Metrics (n={metrics.get('n', 0)})",
        "",
        "### Primary metrics",
        "| 指标 | 值 |",
        "|---|---|",
        f"| 任务成功率 | {p.get('task_success_rate', 0) * 100:.1f}% ({p.get('task_successes', 0)}/{metrics.get('n', 0)}) |",
        f"| 字段级准确率 | {p.get('field_accuracy', 0) * 100:.1f}% ({p.get('fields_correct', 0)}/{p.get('fields_total', 0)}) |",
        f"| 拒答率 | {p.get('refusal_rate', 0) * 100:.1f}% ({p.get('refusals', 0)}) |",
        f"| 误拒率 | {p.get('false_refusal_rate', 0) * 100:.1f}% ({p.get('false_refusals', 0)}/{p.get('expected_answer_tasks', 0)}) |",
        f"| 平均轮次 | {p.get('avg_rounds') if p.get('avg_rounds') is not None else 'n/a'} |",
        f"| 平均耗时（秒） | {p.get('avg_elapsed_s') if p.get('avg_elapsed_s') is not None else 'n/a'} |",
        f"| Contract 模型调用次数 | {p.get('contract_model_calls', 0)} |",
        f"| Contract 调用任务占比 | {p.get('contract_call_task_ratio', 0) * 100:.1f}% ({p.get('tasks_with_contract_model_call', 0)}/{metrics.get('n', 0)}) |",
        f"| Contract 调用占模型调用比 | {(p.get('contract_call_model_share') * 100):.1f}% |" if p.get("contract_call_model_share") is not None else "| Contract 调用占模型调用比 | n/a |",
        f"| Token（总计 / 平均） | {p.get('total_tokens') if p.get('total_tokens') is not None else 'n/a'} / {p.get('avg_tokens') if p.get('avg_tokens') is not None else 'n/a'} |",
        f"| cited_evidence_rate | {p.get('cited_evidence_rate', 0) * 100:.1f}% ({p.get('cited_answers', 0)}/{metrics.get('n', 0)}) |",
        f"| uncited_answers | {p.get('uncited_answers', 0)} |",
        "",
        "### Health (secondary, not a quality score)",
        "| 指标 | 值 |",
        "|---|---|",
        f"| 超时 | {h.get('timeouts', 0)} |",
        f"| 格式错误 | {h.get('format_errors', 0)} |",
        f"| 进程异常 | {h.get('crashes', 0)} |",
        f"| Health 状态 | {'OK' if h.get('ok') else 'ATTENTION'} |",
        "",
        "### Failure taxonomy (8 classes)",
        "| 类别 | 数量 |",
        "|---|---:|",
    ]
    for key in FAILURE_ORDER:
        lines.append(f"| {FAILURE_LABELS[key]} ({key}) | {f.get(key, 0)} |")
    by_cat = metrics.get("by_category") or {}
    if by_cat:
        lines.extend([
            "",
            "### By category",
            "| 类别 | 题数 | 任务成功率 | 字段级准确率 | 拒答率 | 误拒率 | 平均轮次 | 平均 Token | 平均耗时(s) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ])
        for cat in sorted(by_cat):
            c = by_cat[cat]
            lines.append(
                f"| {cat} | {c.get('n', 0)} | "
                f"{c.get('task_success_rate', 0) * 100:.1f}% ({c.get('task_successes', 0)}/{c.get('n', 0)}) | "
                f"{c.get('field_accuracy', 0) * 100:.1f}% | "
                f"{c.get('refusal_rate', 0) * 100:.1f}% | "
                f"{c.get('false_refusal_rate', 0) * 100:.1f}% | "
                f"{c.get('avg_rounds') if c.get('avg_rounds') is not None else 'n/a'} | "
                f"{c.get('avg_tokens') if c.get('avg_tokens') is not None else 'n/a'} | "
                f"{c.get('avg_elapsed_s') if c.get('avg_elapsed_s') is not None else 'n/a'} |"
            )

    by_cat_diff = metrics.get("by_category_difficulty") or {}
    if by_cat_diff:
        lines.extend([
            "",
            "### By category × difficulty",
            "| 类别 | 难度 | 题数 | 任务成功率 | 平均轮次 | 平均 Token | 平均耗时(s) |",
            "|---|---|---:|---:|---:|---:|---:|",
        ])
        for cat in sorted(by_cat_diff):
            for diff in sorted(by_cat_diff[cat]):
                d = by_cat_diff[cat][diff]
                lines.append(
                    f"| {cat} | {diff} | {d.get('n', 0)} | "
                    f"{d.get('task_success_rate', 0) * 100:.1f}% ({d.get('task_successes', 0)}/{d.get('n', 0)}) | "
                    f"{d.get('avg_rounds') if d.get('avg_rounds') is not None else 'n/a'} | "
                    f"{d.get('avg_tokens') if d.get('avg_tokens') is not None else 'n/a'} | "
                    f"{d.get('avg_elapsed_s') if d.get('avg_elapsed_s') is not None else 'n/a'} |"
                )

    p1 = metrics.get("phase1") or {}
    if p1:
        sources = p1.get("plan_sources") or {}
        source_text = ", ".join(f"{k}={v}" for k, v in sorted(sources.items())) or "none"
        verdicts = p1.get("verify_verdicts") or {}
        verdict_text = ", ".join(f"{k}={v}" for k, v in sorted(verdicts.items())) or "none"
        tiers = p1.get("routing_tiers") or {}
        tier_text = ", ".join(f"{k}={v}" for k, v in sorted(tiers.items())) or "none"
        models = p1.get("routed_models") or {}
        model_text = ", ".join(f"{k}={v}" for k, v in sorted(models.items())) or "none"
        lines.extend([
            "",
            "### Phase 1 signals",
            "| 信号 | 值 |",
            "|---|---|",
            f"| Plan 触发 | {p1.get('plan_triggered_tasks', 0)}/{metrics.get('n', 0)} "
            f"({p1.get('plan_triggered_ratio', 0) * 100:.1f}%) [{source_text}] |",
            f"| Verify 触发 | {p1.get('verify_triggered_tasks', 0)}/{metrics.get('n', 0)} "
            f"({p1.get('verify_triggered_ratio', 0) * 100:.1f}%) [{verdict_text}] |",
            f"| Verify corrected_used | {p1.get('verify_corrected_used_tasks', 0)} |",
            f"| Refusal rescue 触发/接受/救回 | {p1.get('refusal_rescue_triggered_tasks', 0)}"
            f" / {p1.get('refusal_rescue_accepted_tasks', 0)}"
            f" / {p1.get('refusal_rescue_rescued_tasks', 0)} |",
            f"| Best-of-N 启用 | {p1.get('samples_enabled_tasks', 0)}/{metrics.get('n', 0)} "
            f"({p1.get('samples_enabled_ratio', 0) * 100:.1f}%), avg samples={p1.get('samples_avg_per_task', 1.0)} |",
            f"| 模型路由启用 | {p1.get('routing_enabled_tasks', 0)}/{metrics.get('n', 0)} "
            f"({p1.get('routing_enabled_ratio', 0) * 100:.1f}%), tiers=[{tier_text}], models=[{model_text}] |",
        ])
    cit = metrics.get("citations") or {}
    if cit:
        lines.extend([
            "",
            "### Evidence citations",
            "| 指标 | 值 |",
            "|---|---|",
            f"| cited_evidence_rate | {cit.get('cited_evidence_rate', 0) * 100:.1f}% ({cit.get('cited_answers', 0)}/{metrics.get('n', 0)}) |",
            f"| uncited_answers | {cit.get('uncited_answers', 0)} |",
            f"| avg_evidence_coverage | {cit.get('avg_evidence_coverage', 0) * 100:.1f}% |",
            f"| evidence_total / shown | {cit.get('evidence_total', 0)} / {cit.get('evidence_shown', 0)} |",
        ])
    return "\n".join(lines)


def verify_manifest_dir(directory: Path) -> Dict[str, Any]:
    """Verify a frozen eval directory's sha256 hashes and counts against its manifest."""
    directory = Path(directory)
    manifest_path = directory / "manifest.json"
    result: Dict[str, Any] = {
        "directory": str(directory),
        "ok": False,
        "name": None,
        "version": None,
        "total": None,
        "counts": None,
        "files": {},
        "errors": [],
    }
    if not manifest_path.exists():
        result["errors"].append(f"missing manifest: {manifest_path}")
        return result
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        result["errors"].append(f"invalid manifest JSON: {exc}")
        return result
    result["name"] = manifest.get("name")
    result["version"] = manifest.get("version")
    expected_hashes = manifest.get("sha256") or {}
    for rel in (manifest.get("tasks_file") or "tasks.jsonl", manifest.get("answers_file") or "answers.jsonl"):
        path = directory / str(rel)
        if not path.exists():
            result["files"][rel] = {"ok": False, "reason": "missing"}
            result["errors"].append(f"{rel}: missing")
            continue
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        expected = str(expected_hashes.get(rel) or "")
        match = bool(expected) and actual == expected
        result["files"][rel] = {"ok": match, "expected": expected, "actual": actual}
        if not match:
            result["errors"].append(f"{rel}: sha256 mismatch")
    counts = manifest.get("counts") or {}
    total = manifest.get("total")
    result["total"] = total
    result["counts"] = counts
    counts_ok = bool(counts) and (total is None or sum(int(v) for v in counts.values()) == int(total))
    result["counts_ok"] = counts_ok
    if not counts_ok:
        result["errors"].append("counts/total mismatch")
    # If tasks exist and category counts are declared, check actual category counts too.
    tasks_path = directory / str(manifest.get("tasks_file") or "tasks.jsonl")
    if counts and tasks_path.exists():
        try:
            actual_counts: Dict[str, int] = {}
            for line in tasks_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                cat = str(json.loads(line).get("category") or "")
                actual_counts[cat] = actual_counts.get(cat, 0) + 1
            if {k: int(v) for k, v in counts.items()} != actual_counts:
                counts_ok = False
                result["counts_ok"] = False
                result["actual_counts"] = actual_counts
                result["errors"].append("category counts do not match tasks.jsonl")
        except Exception as exc:
            result["errors"].append(f"failed to count tasks: {exc}")
    result["ok"] = bool(not result["errors"]) and counts_ok
    return result


def _load_task_meta(path: Optional[Path]) -> Dict[str, Dict[str, Any]]:
    mapping: Dict[str, Dict[str, Any]] = {}
    if path is None or not Path(path).is_file():
        return mapping
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except Exception:
            continue
        if isinstance(item, dict) and item.get("id") is not None:
            mapping[str(item["id"])] = {
                "category": item.get("category"),
                "difficulty": item.get("difficulty"),
            }
    return mapping


def verify_manifests(evals_root: Path) -> Dict[str, Any]:
    evals_root = Path(evals_root)
    dirs = [evals_root / "heldout", evals_root / "ood"]
    hard_dir = evals_root / "hard"
    if (hard_dir / "manifest.json").is_file():
        dirs.append(hard_dir)
    reports = [verify_manifest_dir(d) for d in dirs]
    return {"ok": all(r.get("ok") for r in reports), "manifests": reports}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Report primary metrics + health + 8-class failure taxonomy.")
    parser.add_argument("--input", "-i", nargs="+", default=None, help="Report JSON, result.json, run dir, or JSONL.")
    parser.add_argument("--answers", "-a", default="", help="Optional answers.jsonl keyed by task id.")
    parser.add_argument("--answers-path", default="", help="Alias for --answers.")
    parser.add_argument("--tasks", default="", help="Optional tasks.jsonl for difficulty metadata (default: sibling of answers).")
    parser.add_argument("--out", "-o", default="", help="Write metrics JSON to this path.")
    parser.add_argument("--json", action="store_true", help="Print JSON instead of markdown.")
    parser.add_argument("--verify-manifests", action="store_true", help="Verify evals/heldout, evals/ood and evals/hard manifests and exit.")
    parser.add_argument("--verify-manifest", default="", help="Verify one eval directory's manifest (e.g. evals/hard) and exit.")
    parser.add_argument("--evals-root", default="evals", help="Root containing heldout/ and ood/ manifests (default: evals).")
    args = parser.parse_args(argv)

    if args.verify_manifest:
        report = verify_manifest_dir(Path(args.verify_manifest).expanduser())
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if not args.input:
            return 0 if report.get("ok") else 1

    if args.verify_manifests:
        report = verify_manifests(Path(args.evals_root).expanduser())
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if not args.input:
            return 0 if report.get("ok") else 1

    if not args.input:
        parser.error("the following arguments are required: --input (unless --verify-manifests is used)")

    inputs = [Path(p).expanduser() for p in args.input]
    missing = [str(p) for p in inputs if not p.exists()]
    if missing:
        print(f"input not found: {missing}", file=sys.stderr)
        return 2
    ans_path = args.answers or args.answers_path
    answers = _load_answers(Path(ans_path) if ans_path else None)
    task_meta_path: Optional[Path] = Path(args.tasks).expanduser() if args.tasks else None
    if task_meta_path is None and ans_path:
        sibling = Path(ans_path).expanduser().parent / "tasks.jsonl"
        if sibling.is_file():
            task_meta_path = sibling
    task_meta = _load_task_meta(task_meta_path)
    raw = load_records(inputs)
    if not raw:
        print("no records found in inputs", file=sys.stderr)
        return 2
    normalized = normalize_records(raw, answers, task_meta)
    metrics = compute_metrics(normalized)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(metrics, ensure_ascii=False, indent=2))
    else:
        print(format_markdown(metrics))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())