"""Contract submodule answer_gate (split from dsh.agent_contract, pure refactor)."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Sequence

from .config import settings
from .contract_text import (
    is_arrow_numeric_like,
    is_numeric_like as is_numeric_like,
    prompt_requires_arrow_output,
)
from .output_contract import OutputContract, normalize_cjk_variants
from .tool_result import failure_statuses_are_source_only
from .uncertainty import (
    _PLACEHOLDER_RE,
    _cjk_ratio,
    _is_short_categorical_answer,
    _is_unknown_segment,
    _split_multi_field_parts,
    answer_looks_like_process,
    classify_uncertainty_state,
)

def extract_task_constraints(prompt: str) -> List[str]:
    """Extract compact, generic constraints to persist in working memory."""
    p = str(prompt or "")
    out: List[str] = []
    quoted = re.findall(r"[“\"《]([^”\"》]{2,60})[”\"》]", p)
    for q in quoted[:3]:
        out.append(f"quoted/name: {q}")
    dates = re.findall(r"(?:19|20)\d{2}(?:年|\b)|\d{1,2}月\d{1,2}日", p)
    for d in dict.fromkeys(dates):
        out.append(f"date/number: {d}")
        if len(out) >= 5:
            break
    units = re.findall(r"万美元|亿美元|千美元|美元|万元|亿元|万人|公里|kg|km|%", p, re.I)
    for u in dict.fromkeys(units):
        out.append(f"unit: {u}")
        if len(out) >= 7:
            break
    if re.search(r"只(?:输出|返回|给)|不要解释|仅输出", p):
        out.append("output must be minimal; no explanation")
    return out[:8]

def contract_instruction(contract: OutputContract) -> str:
    """Render the contract as concise instructions for prompts."""
    lang = {"zh": "Chinese", "en": "English"}.get(contract.language, "the question's language")
    mode_desc = {
        "concise": "concise final answer only (no explanation or process narration)",
        "structured": "structured response with the requested sections/steps; explanation allowed",
        "code": "complete runnable code/answer for the coding task; explanations only if requested",
        "json": "valid JSON only, no prose or markdown fences",
    }.get(contract.mode, contract.mode)
    lines = [
        "[OUTPUT CONTRACT - derived from the question]",
        f"- Language: {lang}.",
        f"- Mode: {mode_desc}.",
        f"- Explanation: {'allowed' if contract.allow_explanation else 'forbidden'}.",
    ]
    if contract.numeric_only:
        lines.append(
            "- Output must be only a numeric-like value (number/percent/fraction/time/date or "
            "value with unit; no words or explanation)."
        )
    if contract.format_shape:
        lines.append(f"- Output format shape: {contract.format_shape} (preserve its separators/slots exactly).")
    if contract.json_only:
        lines.append("- Output must parse as valid JSON.")
    if contract.bare_field:
        lines.append("- When a field/domain name is requested, return the bare field name without adding 领域/学科.")
    if contract.target_unit:
        lines.append(
            f"- Target unit: {contract.target_unit}. If a source table uses a scaled unit "
            "(e.g. 千美元/USD'000 or 百万元), convert to a natural unit of the requested currency "
            "(e.g. 万美元) before answering; do not output the raw scaled table figure."
        )
    if contract.multi_field:
        lines.append("- The question asks for multiple fields/clauses: answer EVERY one in the asked order with clear separators.")
    if contract.explicit_concise and contract.mode == "concise":
        lines.append(
            "- The question asks for a minimal output (只输出/仅输出/只返回): return ONLY the bare value, "
            "with no label, document number, citation or prefix (e.g. no '名称：' or 'RFC 9111:')."
        )
    if contract.explicit_concise:
        lines.append(
            "- If the question provides an example or template output format, reproduce its exact shape and separators."
        )
    lines.append(
        "- Preserve exact entity names, values, units and code from the evidence; never invent aliases, "
        "conversions, or extra fields. Do not output process/planning sentences such as 'let me search'."
    )
    return "\n".join(lines)

def _expected_json_keys(prompt: str) -> List[str]:
    """Extract explicitly named JSON keys from backticked/quoted examples."""
    p = str(prompt or "")
    keys: List[str] = []
    for pattern in (
        r"`([A-Za-z_][A-Za-z0-9_\-]{0,31})`\s*[:：]",
        r"[\"“]([A-Za-z_][A-Za-z0-9_\-]{0,31})[\"”]\s*[:：]",
    ):
        for match in re.finditer(pattern, p):
            key = match.group(1)
            if key not in keys:
                keys.append(key)
    return keys[:12]

def validate_json_schema(text: str, prompt: str = "") -> List[str]:
    """Validate JSON syntax plus type/required-key hints explicitly stated in prompt."""
    try:
        parsed = json.loads(text)
    except Exception:
        return ["invalid_json"]
    p = str(prompt or "")
    reasons: List[str] = []
    if re.search(r"JSON\s*(?:数组|列表|array)", p, re.I) and not isinstance(parsed, list):
        reasons.append("json_schema_type_mismatch")
    if re.search(r"JSON\s*(?:对象|字典|object)", p, re.I) and not isinstance(parsed, dict):
        reasons.append("json_schema_type_mismatch")
    expected = _expected_json_keys(p)
    if expected:
        if not isinstance(parsed, dict):
            reasons.append("json_schema_type_mismatch")
        else:
            missing = [k for k in expected if k not in parsed]
            if missing:
                reasons.append("json_schema_missing_keys")
    return list(dict.fromkeys(reasons))

def validate_answer(
    answer: str,
    contract: Optional[OutputContract] = None,
    *,
    evidence_count: int = 0,
    tool_round_done: bool = False,
    needs_tool: bool = False,
    allow_uncertain: bool = False,
    answer_overlap: Optional[float] = None,
    evidence_text_for_check: str = "",
    evidence_supports_abstain: bool = False,
    fallback_abstain: bool = False,
    failure_statuses: Optional[Sequence[str]] = None,
    prompt_for_contract: str = "",
) -> Dict[str, Any]:
    """Validate a candidate answer before it may be submitted.

    Returns a dict with ok/reasons/warnings plus a deterministic derived
    ``probability`` diagnostic (never used to accept, reject or retry an
    answer).  Hard ``reasons`` are limited to non-answers
    (empty/placeholder/process/tool errors), unverified tool rounds and
    explicit output-format failures (JSON, tightened numeric-only, duplicate
    multi-field values, length).  Missing separators in a multi-field answer
    are a soft warning instead of a hard rejection.  Soft wording/overlap
    checks are reported in ``warnings`` and never rewrite or block an
    otherwise valid answer.  ``fallback_abstain`` is only for the
    deterministic post-retry fallback, never for model-generated text.
    """
    text = str(answer or "").strip()
    contract = contract or OutputContract()
    reasons = []
    warnings: List[str] = []
    if not text:
        reasons.append("empty")
    if not text or "DSML" in text or "TOOL ERROR" in text[:200] or text.startswith("ERROR:"):
        reasons.append("malformed_or_tool_error")
    # A mixed answer such as "年龄：无法确定；所在地：湖南长沙" is partially
    # supported, not a refusal.  Only treat the answer as refusal/placeholder
    # when no substantive known field remains.
    field_parts = _split_multi_field_parts(text) if text else []
    unknown_parts = [p for p in field_parts if _is_unknown_segment(p)]
    known_parts = [p for p in field_parts if p and not _is_unknown_segment(p)]
    partial_uncertain = bool(contract.multi_field and unknown_parts and known_parts)
    placeholder_only = bool(text and _PLACEHOLDER_RE.match(text.strip()))
    pure_refusal = bool(
        text
        and len(text) <= 300
        and _REFUSAL_RE.search(text)
        and not partial_uncertain
    )
    uncertain = bool(text and (placeholder_only or pure_refusal))
    failures = list(failure_statuses or [])
    only_source_failures = failure_statuses_are_source_only(failures)
    honest_uncertain = bool(
        uncertain
        and allow_uncertain
        and not contract.numeric_only
        and not contract.json_only
        and (
            evidence_count == 0
            or evidence_supports_abstain
            or fallback_abstain
            or only_source_failures
        )
    )
    if placeholder_only and not honest_uncertain:
        reasons.append("placeholder_not_answer")
    if pure_refusal and not honest_uncertain:
        reasons.append("refusal_or_no_answer")
    if text and answer_looks_like_process(text) and not honest_uncertain:
        reasons.append("process_text_not_final")
    max_len = 6000 if contract.mode in ("structured", "code") else 1500
    if len(text) > max_len:
        reasons.append("too_long_for_contract")
    if contract.mode == "concise" and text and not honest_uncertain:
        if contract.explicit_concise:
            if len(text) > 260 or ("\n" in text and len(text) > 90):
                warnings.append("concise_mode_violation")
        else:
            limit = 700 if contract.multi_field else 450
            max_newlines = 5 if contract.multi_field else 2
            if len(text) > limit or text.count("\n") > max_newlines:
                warnings.append("concise_mode_violation")
            if re.search(r"(?m)^\s*[-*]\s+", text) and len(text) > 45 and not contract.multi_field:
                warnings.append("concise_mode_violation")
            if re.match(r"^\s*\d+[.)]\s+", text) and not contract.multi_field:
                lines = [ln for ln in text.splitlines() if ln.strip()]
                compact_items = 2 <= len(lines) <= 4 and all(len(ln) <= 260 for ln in lines) and len(text) <= 650
                if not compact_items:
                    warnings.append("concise_mode_violation")
        if (
            contract.explicit_concise
            and "\n" not in text
            and _LABEL_PREFIX_RE.match(text)
        ):
            # Soft warning only: whitelist labels such as "答案：42" are
            # stripped by clean_final_answer; answer text with its own colon
            # (book titles, key:value payloads) is never flagged.
            warnings.append("label_prefix_violation")
    if needs_tool and not tool_round_done and not fallback_abstain:
        # Soft warning only: failing to run a tool must never override or discard
        # a concrete candidate answer the model already produced.
        warnings.append("unverified_tool_round")
    if needs_tool and tool_round_done and evidence_count == 0 and not honest_uncertain:
        reasons.append("no_evidence_support")
    # Evidence relevance (only when the caller supplies evidence text and an
    # overlap value). Skip strict lexical matching for unit conversions, pure
    # numeric answers and JSON because legitimate answers may be transformed.
    # Overlap is lexical, so only apply it when answer and evidence use the
    # same script; translated answers (e.g. Chinese city names from English
    # sources) legitimately have zero token overlap.
    script_comparable = True
    if evidence_text_for_check:
        ans_cjk_ratio = _cjk_ratio(text)
        ev_cjk_ratio = _cjk_ratio(evidence_text_for_check)
        script_comparable = (ans_cjk_ratio > 0.2) == (ev_cjk_ratio > 0.2)
    if (
        text
        and not honest_uncertain
        and not partial_uncertain
        and evidence_count > 0
        and answer_overlap is not None
        and not _is_short_categorical_answer(text)
        and not contract.numeric_only
        and not contract.json_only
        and not contract.target_unit
        and script_comparable
        and answer_overlap < settings.answer_overlap_min
    ):
        # Soft lexical-support warning: evidence can be phrased very
        # differently or translated; do not block or trigger a rewrite loop.
        warnings.append("answer_not_supported_by_evidence")
    if contract.multi_field and text and not honest_uncertain:
        parts = _split_multi_field_parts(text)
        if len(parts) < 2:
            # Lack of a visible separator is a formatting/confidence signal,
            # not proof that a computed value is wrong.  Keep the answer and
            # lower its probability instead of forcing a retry that may
            # replace a concrete value with an abstention.
            warnings.append("multi_field_incomplete")
        else:
            if len(parts) != len(set(parts)):
                reasons.append("multi_field_duplicate")
            checked_parts = [p for p in parts if not _is_unknown_segment(p)]
            compact_parts = [p for p in checked_parts if len(p) <= 140]
            # A long explanatory answer (headings, evidence lines) is not a
            # list of field values; only enforce per-part lexical support when
            # the split parts are compact value-like answers.
            if (
                evidence_text_for_check
                and script_comparable
                and not contract.target_unit
                and checked_parts
                and len(checked_parts) <= 8
                and len(compact_parts) == len(checked_parts)
                and any(answer_evidence_overlap(part, evidence_text_for_check) <= 0.0 for part in checked_parts)
            ):
                warnings.append("multi_field_unverified")
    if contract.numeric_only and text:
        arrow_format_ok = bool(
            prompt_requires_arrow_output(prompt_for_contract)
            and is_arrow_numeric_like(text)
        )
        if not is_numeric_like(text) and not arrow_format_ok:
            reasons.append("numeric_only_violated")
    if contract.json_only and text:
        reasons.extend(validate_json_schema(text, prompt_for_contract))

    # A deterministic fallback answer for a strict format contract (numeric /
    # JSON) can only ever be an abstention; keep one fallback marker instead of
    # stacking placeholder/refusal/format reasons on the same text.
    strict_fallback_block = bool(
        fallback_abstain and (contract.numeric_only or contract.json_only) and text
    )
    if strict_fallback_block:
        reasons = ["fallback_abstain"]
        warnings = []

    ok = not reasons
    unique_warnings = list(dict.fromkeys(warnings))
    # Derived diagnostic only (not a model probability, never decides flow):
    # a deterministic decreasing function of failed checks/soft warnings.
    prob = 0.0 if reasons else round(1.0 / (1.0 + 0.5 * len(unique_warnings)), 3)
    uncertainty_state = classify_uncertainty_state(
        text=text, contract=contract, evidence_count=evidence_count,
        tool_round_done=tool_round_done, needs_tool=needs_tool,
        evidence_text=evidence_text_for_check, answer_overlap=answer_overlap,
        script_comparable=script_comparable, failure_statuses=failure_statuses,
        honest_uncertain=honest_uncertain, prompt=prompt_for_contract,
    )
    return {
        "ok": ok, "probability": prob,
        "reasons": list(dict.fromkeys(reasons)),
        "warnings": unique_warnings,
        "honest_uncertain": honest_uncertain, "uncertainty_state": uncertainty_state,
    }

_LABEL_PREFIX_RE = re.compile(
    r"^\s*(?:final\s+)?(?:答案|最终答案|结果|回答|output|answer|result|response)\s*[:：]\s*\S",
    re.I,
)

_REFUSAL_RE = re.compile(
    r"没有(?:单独)?披露|未披露|未找到|没有找到|没有相关(?:数据|信息|记录)"
    r"|没有提供|未提供|无法确定|无法回答|not disclosed|no (?:data|information|record)"
    r"|unable to determine|cannot determine",
    re.I,
)

def answer_evidence_overlap(answer: str, evidence_text: str) -> float:
    """Cheap diagnostic: fraction of answer content tokens found in evidence.

    Traditional/Simplified variants are normalized first so evidence written in
    one script still supports an answer written in the other.
    """
    a = normalize_cjk_variants(answer).lower()
    e = normalize_cjk_variants(evidence_text).lower()
    if not a or not e:
        return 0.0
    tokens = re.findall(r"[a-z]{2,}|[\u4e00-\u9fff]{2,}|\d+(?:\.\d+)?", a)
    if not tokens:
        return 1.0
    hits = 0
    for tok in tokens:
        if tok in e:
            hits += 1
        elif len(tok) > 2 and any(tok[i:i + 2] in e for i in range(len(tok) - 1)):
            hits += 0.5
    return round(min(1.0, hits / len(tokens)), 3)
