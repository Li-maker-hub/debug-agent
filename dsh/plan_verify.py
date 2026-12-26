"""Helpers for Phase 1 planning, verification, sampling and model routing.

The research loop remains in ``dsh.loop``; this module only holds pure
parsing/selection helpers plus env-flag resolution so each capability can be
toggled independently.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .memory import estimate_tokens


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def plan_enabled(label: str) -> bool:
    """HB_PLAN: explicit 1/0 always wins; unset enables medium/hard only."""
    raw = os.environ.get("HB_PLAN")
    if raw is None:
        return label in ("medium", "hard")
    return _env_bool("HB_PLAN", False)


def verify_enabled() -> bool:
    """HB_VERIFY defaults on; HB_VERIFY=0 disables globally."""
    return _env_bool("HB_VERIFY", True)


def verify_trigger_reason(
    label: str,
    warnings: Sequence[str],
    had_gate_retry: bool,
) -> Optional[str]:
    if not verify_enabled():
        return None
    if label in ("hard", "medium"):
        return f"label={label}"
    if warnings:
        return "candidate_warnings"
    if had_gate_retry:
        return "previous_gate_retry"
    return None


def resolve_sample_count(label: str) -> int:
    """HB_SAMPLES overrides; otherwise hard tasks default to 3, others to 1."""
    raw = os.environ.get("HB_SAMPLES")
    if raw is not None and raw.strip():
        try:
            n = int(raw.strip())
        except ValueError:
            n = 1
        return max(1, min(5, n))
    return 3 if label == "hard" else 1


def reflection_enabled() -> bool:
    return _env_bool("HB_REFLECTION", True)


def max_reflection_attempts() -> int:
    raw = os.environ.get("HB_REFLECTION_MAX_ATTEMPTS")
    if raw is not None and raw.strip():
        try:
            return max(1, min(2, int(raw.strip())))
        except ValueError:
            pass
    return 2


def model_route(base_model: str, label: str) -> Dict[str, Any]:
    """Resolve per-difficulty model/budget profile. Routing is off by default."""
    enabled = _env_bool("HB_MODEL_ROUTING", False)
    small = (os.environ.get("HB_MODEL_SMALL") or "").strip() or base_model
    large = (os.environ.get("HB_MODEL_LARGE") or "").strip() or base_model
    if not enabled:
        active = base_model
    elif label == "simple":
        active = small
    elif label == "hard":
        active = large
    else:
        active = base_model
    hard_bonus = 0.0
    round_bonus = 0
    if enabled and label == "hard":
        raw_time = (os.environ.get("HB_ROUTED_HARD_TIME_BONUS") or "20").strip()
        try:
            hard_bonus = max(0.0, min(60.0, float(raw_time)))
        except ValueError:
            hard_bonus = 20.0
        raw_rounds = (os.environ.get("HB_ROUTED_HARD_ROUND_BONUS") or "2").strip()
        try:
            round_bonus = max(0, min(4, int(raw_rounds)))
        except ValueError:
            round_bonus = 2
    return {
        "enabled": enabled,
        "tier": label,
        "base_model": base_model,
        "active_model": active,
        "small_model": small,
        "large_model": large,
        "round_bonus": round_bonus,
        "time_bonus_s": hard_bonus,
    }


def _extract_json_object(raw: str) -> Optional[Dict[str, Any]]:
    text = str(raw or "").strip()
    if not text:
        return None
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(text[start:end + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def parse_plan_response(raw: str) -> Optional[Dict[str, Any]]:
    """Parse strict planner JSON; return normalized plan or None if invalid."""
    obj = _extract_json_object(raw)
    if obj is None:
        return None
    fields_raw = obj.get("fields")
    if not isinstance(fields_raw, list):
        return None
    fields = [str(x).strip() for x in fields_raw if isinstance(x, (str, int, float)) and str(x).strip()]
    if not fields:
        return None
    risks_raw = obj.get("risks")
    if risks_raw is None:
        risks_raw = []
    if not isinstance(risks_raw, list):
        return None
    risks = [str(x).strip() for x in risks_raw if str(x).strip()][:3]
    verification = obj.get("verification")
    if not isinstance(verification, dict):
        return None
    must_raw = verification.get("must_check")
    if must_raw is None:
        must_raw = []
    if not isinstance(must_raw, list):
        return None
    must_check = [str(x).strip() for x in must_raw if str(x).strip()]
    how = verification.get("how")
    if how is None:
        how = ""
    if not isinstance(how, str):
        return None
    return {
        "fields": fields[:12],
        "risks": risks,
        "verification": {"how": how.strip(), "must_check": must_check[:12]},
    }


_PLAN_NUMERIC_CLAIM_RE = re.compile(
    r"(?:"
    r"\d[\d,.]*\s*[+\-*/×÷^]\s*\d[\d,.]*[^;\n]{0,40}?(?:=|≈|等于|结果|result|equals?)"
    r"|(?:=|≈)\s*[-+]?\d"
    r"|(?:结果|result|equals?|等于|合计|总计|total|sum)\s*(?:是|为|is|=|:)?\s*[-+]?\d"
    r")",
    re.I,
)


def plan_item_has_numeric_claim(text: Any) -> bool:
    """True when a planner item asserts an unverified calculated numeric result."""
    return bool(_PLAN_NUMERIC_CLAIM_RE.search(str(text or "")))


def apply_plan_numeric_guardrail(
    plan: Dict[str, Any],
) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """Drop planner items that state arithmetic/computed numeric results.

    The planner runs before any tools or source reading; a pre-computed value
    in the injected plan can anchor the research phase to a hallucinated
    number.  Safe items are kept; if no field survives, the plan is rejected
    and the loop falls back to no plan.
    """
    if not isinstance(plan, dict):
        return None, []
    verification = plan.get("verification") if isinstance(plan.get("verification"), dict) else {}
    dropped: List[str] = []

    def _clean_list(items: Any, label: str, limit: int) -> List[str]:
        kept: List[str] = []
        for item in items or []:
            text = str(item).strip()
            if not text:
                continue
            if plan_item_has_numeric_claim(text):
                dropped.append(f"{label}: {text}")
                continue
            kept.append(text)
        return kept[:limit]

    fields = _clean_list(plan.get("fields"), "fields", 12)
    risks = _clean_list(plan.get("risks"), "risks", 3)
    how = str(verification.get("how") or "").strip()
    if how and plan_item_has_numeric_claim(how):
        dropped.append(f"verification.how: {how}")
        how = ""
    must_check = _clean_list(verification.get("must_check"), "verification.must_check", 12)
    if not fields:
        return None, dropped
    cleaned = {
        "fields": fields,
        "risks": risks,
        "verification": {"how": how, "must_check": must_check},
    }
    return cleaned, dropped


def format_plan_block(plan: Optional[Dict[str, Any]], max_tokens: int = 300) -> str:
    if not plan:
        return ""
    fields = "; ".join(str(x) for x in plan.get("fields") or [])
    risks = "; ".join(str(x) for x in plan.get("risks") or [])
    ver = plan.get("verification") or {}
    how = str(ver.get("how") or "")
    checks = "; ".join(str(x) for x in ver.get("must_check") or [])
    lines = [
        "[TASK PLAN]",
        f"Fields: {fields}",
    ]
    if risks:
        lines.append(f"Risks: {risks}")
    if how or checks:
        lines.append(f"Verify: {how}" + (f" | Must check: {checks}" if checks else ""))
    block = "\n".join(lines).strip()
    if estimate_tokens(block) <= max_tokens:
        return block
    # Trim conservatively from the tail while keeping the [TASK PLAN] header.
    text = block
    while len(text) > 80 and estimate_tokens(text) > max_tokens:
        text = text[: max(80, int(len(text) * 0.88))].rstrip()
    return text


def parse_verify_response(raw: str) -> Optional[Dict[str, Any]]:
    obj = _extract_json_object(raw)
    if obj is None:
        return None
    verdict = obj.get("verdict")
    if verdict not in ("pass", "revise"):
        return None
    issues_raw = obj.get("issues")
    if issues_raw is None:
        issues_raw = []
    if not isinstance(issues_raw, list):
        return None
    issues = [str(x).strip() for x in issues_raw if str(x).strip()]
    corrected = obj.get("corrected")
    if corrected is not None and not isinstance(corrected, str):
        return None
    corrected_text = corrected.strip() if isinstance(corrected, str) else None
    if corrected_text == "":
        corrected_text = None
    return {"verdict": verdict, "issues": issues[:12], "corrected": corrected_text}


def parse_judge_choice(raw: str, count: int) -> Optional[int]:
    obj = _extract_json_object(raw)
    raw_choice: Any = None
    if obj is not None:
        for key in ("choice", "index", "selected", "candidate", "answer"):
            if obj.get(key) is not None:
                raw_choice = obj.get(key)
                break
    if raw_choice is None:
        match = re.fullmatch(r"\s*(\d+)\s*", str(raw or ""))
        if not match:
            return None
        raw_choice = match.group(1)
    try:
        choice = int(str(raw_choice).strip())
    except Exception:
        return None
    if 1 <= choice <= count:
        return choice - 1
    return None


def normalize_vote(answer: str) -> str:
    text = re.sub(r"\s+", " ", str(answer or "")).strip()
    return text.casefold()


def majority_choice(samples: Sequence[Dict[str, Any]]) -> Optional[Tuple[int, int, int]]:
    """Return (first_index, votes, total_nonempty) when a strict majority exists."""
    keys: List[str] = []
    for sample in samples:
        key = normalize_vote(str(sample.get("answer") or ""))
        keys.append(key)
    nonempty = [(i, k) for i, k in enumerate(keys) if k]
    pool = nonempty or list(enumerate(keys))
    if not pool:
        return None
    counts = Counter(k for _, k in pool)
    key, votes = counts.most_common(1)[0]
    if votes * 2 <= len(pool):
        return None
    first_idx = next(i for i, k in pool if k == key)
    return first_idx, votes, len(pool)


def build_revision_plan(
    stage: str,
    reasons: Sequence[str],
    issues: Optional[Sequence[str]] = None,
    attempt: int = 1,
) -> List[str]:
    """Concrete revision checklist derived from gate/verifier feedback."""
    steps: List[str] = []
    reason_text = ", ".join(str(r) for r in reasons if str(r).strip()) or "unspecified"
    steps.append(f"Re-read the task and fix the {stage} failure reasons: {reason_text}.")
    for issue in list(issues or [])[:4]:
        steps.append(f"Address verifier issue: {issue}.")
    if "strict_output_format_violated" in reasons or "numeric_only_violated" in reasons:
        steps.append("Output only the bare requested value(s); no label, prefix, unit, percent sign unless required, or explanation.")
    if "truncated_long_answer" in reasons:
        steps.append("Print/read the complete result from the latest tool output or workspace file; do not truncate it.")
    if "finalizer_unknown_evidence_id" in reasons:
        steps.append("Use only evidence IDs present in the working memory evidence list.")
    steps.append("Keep the concrete evidence-backed value; never replace it with an abstention.")
    steps.append(f"Return a fresh answer for reflection attempt {attempt}.")
    return steps


def aggregate_model_usage(llm_calls: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, int]]:
    usage: Dict[str, Dict[str, int]] = {}
    for call in llm_calls or []:
        model = str(call.get("model") or "unknown")
        entry = usage.setdefault(
            model,
            {
                "calls": 0,
                "elapsed_ms": 0,
                "prompt_tokens_est": 0,
                "provider_prompt_tokens": 0,
                "provider_completion_tokens": 0,
            },
        )
        entry["calls"] += 1
        entry["elapsed_ms"] += int(call.get("elapsed_ms") or 0)
        entry["prompt_tokens_est"] += int(call.get("prompt_tokens_est") or 0)
        entry["provider_prompt_tokens"] += int(call.get("prompt_tokens") or 0)
        entry["provider_completion_tokens"] += int(call.get("completion_tokens") or 0)
    return usage