"""Contract submodule tool_result (split from dsh.agent_contract, pure refactor)."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .output_contract import OutputContract, derive_output_contract

_SOURCE_FAILURE_TYPES = {
    "blocked", "rate_limited_or_captcha", "timeout", "network",
    "no_results", "not_found", "cooldown_skip",
}

def failure_statuses_are_source_only(failure_statuses: Optional[Sequence[str]]) -> bool:
    """True when failures are explained by unreachable sources; sandbox refusals
    from a local tool attempt do not poison this state once a real source
    failure exists."""
    statuses = [str(s) for s in (failure_statuses or []) if s]
    has_source_failure = any(s in _SOURCE_FAILURE_TYPES for s in statuses)
    other_blocking = [
        s for s in statuses
        if s not in _SOURCE_FAILURE_TYPES and s != "sandbox_blocked"
    ]
    return has_source_failure and not other_blocking

FINALIZER_REQUIRED_KEYS = ("answer", "evidence_ids", "unsupported_fields")

MODEL_CONTRACT_KEYS = ("mode", "numeric_only", "multi_field", "target_unit")

MODEL_CONTRACT_MODES = ("concise", "structured", "code", "json")

def validate_model_contract_payload(payload: Any) -> List[str]:
    """Validate the model's four-field output-contract JSON object."""
    if not isinstance(payload, dict):
        return ["contract_not_object"]
    errors: List[str] = []
    missing = [k for k in MODEL_CONTRACT_KEYS if k not in payload]
    if missing:
        errors.append("contract_missing_keys")
    extra = [k for k in payload if k not in MODEL_CONTRACT_KEYS]
    if extra:
        errors.append("contract_unknown_keys")
    if payload.get("mode") not in MODEL_CONTRACT_MODES:
        errors.append("contract_invalid_mode")
    if not isinstance(payload.get("numeric_only"), bool):
        errors.append("contract_invalid_numeric_only")
    if not isinstance(payload.get("multi_field"), bool):
        errors.append("contract_invalid_multi_field")
    target_unit = payload.get("target_unit")
    if target_unit is not None and not isinstance(target_unit, str):
        errors.append("contract_invalid_target_unit")
    return errors

def contract_from_model_payload(payload: Dict[str, Any], prompt: str) -> OutputContract:
    """Build an OutputContract from a validated model payload."""
    base = derive_output_contract(prompt)
    mode = str(payload["mode"])
    target_unit = payload.get("target_unit")
    return OutputContract(
        language=base.language,
        mode=mode,
        allow_explanation=(True if mode == "structured" else base.allow_explanation if mode == "code" else False),
        numeric_only=bool(payload["numeric_only"]),
        json_only=(mode == "json"),
        bare_field=base.bare_field,
        wants_source=base.wants_source,
        target_unit="" if target_unit is None else str(target_unit),
        multi_field=bool(payload["multi_field"]),
        explicit_concise=base.explicit_concise if mode == "concise" else False,
        format_shape=base.format_shape,
    )

def parse_model_contract_response(raw: str, prompt: str) -> Tuple[Optional[OutputContract], List[str]]:
    """Parse/validate the contract-turn response; None means fallback is needed."""
    text = str(raw or "").strip()
    if not text:
        return None, ["contract_empty_response"]
    candidate = _strip_json_fence(text)
    try:
        payload = json.loads(candidate)
    except Exception:
        return None, ["contract_invalid_json"]
    errors = validate_model_contract_payload(payload)
    if errors:
        return None, errors
    return contract_from_model_payload(payload, prompt), []

def _strip_json_fence(text: str) -> str:
    t = str(text or "").strip()
    match = re.fullmatch(r"```(?:json)?\s*\n?(.*?)\n?```", t, re.S | re.I)
    return match.group(1).strip() if match else t

def parse_finalizer_output(raw: str) -> Dict[str, Any]:
    """Parse the structured finalizer envelope.

    Recognized envelope: a JSON object containing all/any of
    ``answer``/``evidence_ids``/``unsupported_fields`` (the latter two, or the
    exact key set, mark it as an envelope).  A plain JSON object with only an
    ``answer`` key is treated as a legacy answer (for JSON-only tasks), and
    plain non-JSON text remains a legacy answer for backward compatibility.
    """
    text = str(raw or "").strip()
    if not text:
        return {
            "structured": False, "answer": "", "evidence_ids": [],
            "unsupported_fields": [], "schema_errors": [],
        }
    candidate = _strip_json_fence(text)
    parsed: Any = None
    try:
        parsed = json.loads(candidate)
    except Exception:
        parsed = None
    looks_like_envelope = (
        (isinstance(parsed, dict) and (
            "evidence_ids" in parsed
            or "unsupported_fields" in parsed
            or set(parsed.keys()) == set(FINALIZER_REQUIRED_KEYS)
        ))
        or (
            parsed is None
            and candidate.lstrip().startswith("{")
            and (
                '"evidence_ids"' in candidate
                or '"unsupported_fields"' in candidate
            )
        )
    )
    if not looks_like_envelope:
        return {
            "structured": False, "answer": text, "evidence_ids": [],
            "unsupported_fields": [], "schema_errors": [],
        }
    errors: List[str] = []
    if not isinstance(parsed, dict):
        errors.append("finalizer_invalid_json")
        return {
            "structured": True, "answer": "", "evidence_ids": [],
            "unsupported_fields": [], "schema_errors": errors,
        }
    for key in FINALIZER_REQUIRED_KEYS:
        if key not in parsed:
            errors.append("finalizer_schema_missing_keys")
            break
    answer_val = parsed.get("answer")
    if not isinstance(answer_val, str):
        errors.append("finalizer_answer_not_string")
    evidence_ids = parsed.get("evidence_ids")
    if "evidence_ids" in parsed and (
        not isinstance(evidence_ids, list)
        or any(not isinstance(item, str) for item in evidence_ids)
    ):
        errors.append("finalizer_evidence_ids_type")
    unsupported = parsed.get("unsupported_fields")
    if "unsupported_fields" in parsed and (
        not isinstance(unsupported, list)
        or any(not isinstance(item, str) for item in unsupported)
    ):
        errors.append("finalizer_unsupported_fields_type")
    return {
        "structured": True,
        "answer": answer_val if isinstance(answer_val, str) else "",
        "evidence_ids": evidence_ids if isinstance(evidence_ids, list) else [],
        "unsupported_fields": unsupported if isinstance(unsupported, list) else [],
        "schema_errors": list(dict.fromkeys(errors)),
    }

def validate_finalizer_payload(
    payload: Optional[Dict[str, Any]],
    valid_evidence_ids: Sequence[str],
) -> List[str]:
    """Deterministic checks for a structured finalizer payload.

    Only checkable facts are validated: JSON schema/types, non-empty answer,
    and evidence IDs must exist in the current working-memory evidence report.
    Legacy plain-text answers are not envelopes and return no schema errors.
    """
    if not payload or not payload.get("structured"):
        return []
    errors = list(payload.get("schema_errors") or [])
    answer_val = payload.get("answer")
    if not isinstance(answer_val, str):
        errors.append("finalizer_answer_not_string")
    elif not answer_val.strip():
        errors.append("finalizer_empty_answer")
    known = {str(item) for item in valid_evidence_ids}
    evidence_ids = payload.get("evidence_ids")
    if not isinstance(evidence_ids, list):
        errors.append("finalizer_evidence_ids_type")
    else:
        unknown = [str(item) for item in evidence_ids if str(item) not in known]
        if unknown:
            errors.append("finalizer_unknown_evidence_id")
    unsupported = payload.get("unsupported_fields")
    if not isinstance(unsupported, list) or any(not isinstance(item, str) for item in unsupported):
        errors.append("finalizer_unsupported_fields_type")
    return list(dict.fromkeys(errors))

def classify_tool_result(text: str) -> Dict[str, Any]:
    """Map a tool result to a structured status for decision/health handling."""
    t = str(text or "").strip()
    low = t.lower()
    if not t:
        return {"ok": False, "status": "empty"}
    head = low[:420]
    if "captcha" in head or "验证码" in t or "http 429" in head or "http 451" in head:
        return {"ok": False, "status": "rate_limited_or_captcha"}
    if re.search(r"\bhttp\s+40[13]\b", head) or "fetch blocked" in head or "blocked/not found" in head:
        return {"ok": False, "status": "blocked"}
    if "strict sandbox" in head or "path escapes task workspace" in head or "private/local url blocked" in head:
        return {"ok": False, "status": "sandbox_blocked"}
    if "timed out" in head or "timeout" in head[:200]:
        return {"ok": False, "status": "timeout"}
    if re.search(r"\bhttp\s+(?:404|410)\b", head):
        return {"ok": False, "status": "not_found"}
    if re.match(r"^http\s+5\d\d\b", head):
        return {"ok": False, "status": "server_error"}
    if re.match(r"^http\s+4\d\d\b", head):
        return {"ok": False, "status": "http_error"}
    if head.startswith("fetch failed") or "connectionerror" in head or "network is unreachable" in head:
        return {"ok": False, "status": "network"}
    if head.startswith("fetch skipped"):
        return {"ok": False, "status": "cooldown_skip"}
    if "invalid tool" in head[:300]:
        return {"ok": False, "status": "parse_or_execution_error"}
    if t.startswith("TOOL ERROR") or "traceback (most recent call last)" in t or re.search(r"\[exit_code=(?!0\])", low):
        return {"ok": False, "status": "parse_or_execution_error"}
    if "no results from available search providers" in low or head.startswith("no results") or head.startswith("no search results") or head.startswith("no links found"):
        return {"ok": False, "status": "no_results"}
    if t.startswith("ERROR:"):
        return {"ok": False, "status": "tool_error"}
    return {"ok": True, "status": "ok"}

def task_requires_tool(prompt: str, playbook_names: Optional[list] = None) -> bool:
    """Capability-level trigger for tool verification.

    Distinguish real capability needs (local files/computation/code/crypto,
    explicit search/latest/official references) from ordinary conceptual
    questions. Explicit user instructions (e.g. "不要联网") win.
    """
    p = str(prompt or "")
    if re.search(
        r"不要(?:联网|搜索|查网页|使用工具)|无需(?:联网|搜索|工具)|不联网"
        r"|do not (?:search|browse|use tools)|no (?:web )?search",
        p, re.I,
    ):
        return False
    # Local computation / code / file / crypto capabilities.
    if re.search(
        r"读取|工作区|文件|表格|统计|计算|编写|程序|代码|运行|调试|密文|解密|加密"
        r"|file|workspace|table|calculate|code|program|debug|cipher|decrypt|encrypt",
        p, re.I,
    ):
        return True
    # Explicit external lookup / freshness / official-source cues.
    if re.search(
        r"查询|搜索|查找|检索|最新|当前|目前|现任|今年|去年|官网|官方|根据.{0,12}(?:公布|显示|报告)"
        r"|数据|统计公报|来源|出处|search|lookup|latest|current|official",
        p, re.I,
    ):
        return True
    if re.search(r"[?？]|什么|谁|哪|多少|何时|吗|which|who|what|when|where|how\s+many", p, re.I):
        # Pure definition/conceptual/explanation questions do not need a tool.
        if re.search(
            r"什么是|为什么|为何|如何理解|怎么理解|解释|含义|概念|定义|区别|原理"
            r"|explain|why|meaning|definition|difference",
            p, re.I,
        ):
            return False
        return True
    return False
