"""Contract submodule uncertainty (split from dsh.agent_contract, pure refactor)."""
from __future__ import annotations

import re
from typing import List, Optional, Sequence

from .config import settings
from .contract_text import split_requested_fields
from .output_contract import OutputContract
from .tool_result import failure_statuses_are_source_only

_PROCESS_RE = re.compile(
    r"^(?:\s*)(?:让我|我来|我先|我先来|接下来|下面我|现在让我|我需要|需要先|好的[，,]?\s*我|"
    r"I(?:'ll| will| need to| should| must| am going to)|Let me|Next,?\s*I|Now I)",
    re.I,
)

_PROCESS_HINT_RE = re.compile(
    r"(?:查一下|查一查|搜索一下|搜索相关|核实一下|确认一下|需要核实|待验证|接下来需要|"
    r"search(?:ing)? for|need to (?:search|check|verify|look)|let me (?:search|check|look)|"
    r"I will (?:search|check|find|verify))",
    re.I,
)

_PLACEHOLDER_RE = re.compile(
    r"^(?:unable to determine|无法确定|无法回答|不知道|不确定|cannot determine|can't determine)\.?$",
    re.I,
)

_UNSUPPORTED_ABSTAIN_RE = re.compile(
    r"未披露|未公布|没有披露|未提供|未找到|没有找到|无数据|暂无数据|not disclosed|not available|no data|no information",
    re.I,
)

def _strip_list_prefix(part: str) -> str:
    return re.sub(r"^\s*(?:\d+[.)、]|[-*•]|#{1,6})\s+", "", str(part or "").strip()).strip()

def _split_multi_field_parts(text: str) -> List[str]:
    """Split a multi-field answer into its requested values.

    Accepts semicolons, newline/numbered lists, colon-labelled single-line
    fields, and plain comma-separated short values.  This avoids rejecting a
    correct answer merely because the model chose lines instead of semicolons.
    """
    t = str(text or "").strip().replace("**", "").replace("__", "")
    if not t:
        return []
    parts = [p.strip() for p in re.split(r"[；;]", t) if p.strip()]
    if len(parts) >= 2:
        return parts
    lines = [_strip_list_prefix(ln) for ln in t.splitlines() if ln.strip()]
    lines = [ln for ln in lines if ln]
    if len(lines) >= 2:
        return lines
    labelled = re.findall(r"[^，,；;\s:：]{1,12}[:：]\s*[^，,；;]+", t)
    if len(labelled) >= 2:
        return [x.strip() for x in labelled]
    comma_parts = [p.strip() for p in re.split(r"[,，、]", t) if p.strip()]
    if len(comma_parts) >= 2 and all(len(p) <= 120 for p in comma_parts):
        return comma_parts
    return parts

def _is_unknown_segment(part: str) -> bool:
    p = _strip_list_prefix(part)
    if not p:
        return False
    value = re.split(r"[:：]", p)[-1].strip() if re.search(r"[:：]", p) else p
    if _PLACEHOLDER_RE.match(value):
        return True
    return bool(re.fullmatch(
        r"(?:无|暂无|未知|不详|没有|未找到|未披露|未公布|无法确定|无法查证|unknown|n/?a)[。.]?",
        value, re.I,
    ))

def _cjk_ratio(text: str) -> float:
    chars = [c for c in str(text or "") if not c.isspace()]
    if not chars:
        return 0.0
    return sum(1 for c in chars if "\u4e00" <= c <= "\u9fff") / len(chars)

def _is_short_answer(text: str) -> bool:
    """True for 1-2 token categorical answers (e.g. 汽车, 四川成都).

    Lexical overlap between a bare category and a long evidence digest is
    unreliable (the evidence may say 电车/油车 instead of 汽车), so the gate
    should not reject short non-placeholder answers solely on string overlap.
    """
    t = str(text or "").strip()
    if not t:
        return False
    tokens = re.findall(r"[A-Za-z]{2,}|[\u4e00-\u9fff]{2,}|\d+(?:\.\d+)?", t)
    compact = re.sub(r"\s+", "", t)
    return len(tokens) == 1 and len(compact) <= 12

def _is_short_categorical_answer(text: str) -> bool:
    """Short category plus optional parenthetical scope/qualifier.

    Example: 环境保护（生态环境议题，如生态保育、污染…） is a bare field
    answer with a qualifier, not an essay; it should not fail lexical overlap
    only because the qualifier uses synonyms or Traditional Chinese.
    """
    t = str(text or "").strip()
    if _is_short_answer(t):
        return True
    core = re.sub(r"[（(][^）)]*[）)]", "", t).strip()
    if core != t and core:
        return _is_short_answer(core)
    return False

def evidence_supports_uncertainty(evidence_text: str) -> bool:
    """Diagnostic only: True when evidence itself mentions undisclosed/unavailable.

    Kept as a telemetry/diagnostic signal; callers must not use this lexical
    check to reject or accept an answer.
    """
    return bool(_UNSUPPORTED_ABSTAIN_RE.search(str(evidence_text or "")))

_CONFLICT_RE = re.compile(
    r"说法不一|存在争议|互相矛盾|相互矛盾|数据不一致|conflicting (?:sources|reports|data)"
    r"|sources? disagree|contradict(?:s|ory|ed)?\b",
    re.I,
)

def classify_uncertainty_state(
    *,
    text: str,
    contract: Optional[OutputContract],
    evidence_count: int = 0,
    tool_round_done: bool = False,
    needs_tool: bool = False,
    evidence_text: str = "",
    answer_overlap: Optional[float] = None,
    script_comparable: bool = True,
    failure_statuses: Optional[Sequence[str]] = None,
    honest_uncertain: bool = False,
    prompt: str = "",
) -> str:
    """Classify the evidence/uncertainty state with an explicit finite state set.

    States: not_required, tool_pending, insufficient, source_unavailable,
    evidence_supported_undisclosed, conflict, partial, unverified_answer, verified.
    """
    contract = contract or OutputContract()
    failures = list(failure_statuses or [])
    only_source_failures = failure_statuses_are_source_only(failures)
    if honest_uncertain:
        if evidence_text and evidence_supports_uncertainty(evidence_text):
            return "evidence_supported_undisclosed"
        if only_source_failures:
            return "source_unavailable"
        return "insufficient"
    if needs_tool and not tool_round_done:
        return "tool_pending"
    if evidence_count == 0:
        if not needs_tool:
            return "not_required"
        return "source_unavailable" if only_source_failures else "insufficient"
    if evidence_text and _CONFLICT_RE.search(evidence_text):
        return "conflict"
    if contract.multi_field:
        parts = _split_multi_field_parts(str(text or ""))
        fields = split_requested_fields(prompt) if prompt else []
        expected_parts = max(2, len(fields))
        if len(parts) < expected_parts:
            return "partial"
    if (
        text
        and evidence_count > 0
        and answer_overlap is not None
        and script_comparable
        and not _is_short_categorical_answer(text)
        and not contract.numeric_only
        and not contract.json_only
        and not contract.target_unit
        and answer_overlap < settings.answer_overlap_min
    ):
        return "unverified_answer"
    return "verified"

def answer_looks_like_process(text: str) -> bool:
    t = str(text or "").strip()
    if not t:
        return False
    if len(t) <= 160 and _PROCESS_RE.search(t):
        return True
    if len(t) <= 120 and _PROCESS_HINT_RE.search(t) and not re.search(r"[=：:]\s*\S+", t):
        return True
    return False
