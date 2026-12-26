"""Answer cleaning, candidate extraction and output-gate checks."""

from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .agent_contract import OutputContract, derive_output_contract, is_numeric_like

from .config import log
from .textutil import _extract_urls_from_text, _url_seen_key

def _finalizer_empty_note(msg: Dict[str, Any]) -> str:
    """Log-friendly description of a finalizer response that returned no text."""
    reasoning = str(msg.get("reasoning_content") or "")
    return (
        f"content_chars=0 reasoning_chars={len(reasoning)} "
        f"finish_reason={msg.get('finish_reason') or ''!r}"
    )


def strict_only_output_prompt(question: str) -> bool:
    """True for prompts that explicitly demand only the bare value."""
    p = str(question or "")
    return bool(re.search(
        r"只(?:要|需|请)?(?:输出|给(?:出)?)|仅(?:输出|给出|返回)|请直接输出|"
        r"直接输出(?:答案|结果|数字|值)|答案只要|"
        r"(?:提取|解码|解密|解出|恢复)(?:出)?并(?:输出|给出|返回|告诉)|"
        r"提取后(?:输出|给出|返回)|"
        r"answer\s+only|only\s+(?:output|return|give|respond\s+with)",
        p, re.I,
    ))


_EVIDENCE_MARKER_RE = re.compile(
    r"\s*\[\s*(?:EVIDENCE|CITE|EVID)\s*[:：]\s*([^\]]*)\]\s*$", re.I
)


def extract_evidence_marker(text: str) -> List[str]:
    """Extract canonical evidence IDs from a trailing ``[EVIDENCE: 1,3]`` marker."""
    raw = str(text or "").strip()
    m = _EVIDENCE_MARKER_RE.search(raw)
    if not m:
        return []
    ids: List[str] = []
    for token in re.split(r"[,，;；\s]+", m.group(1).strip()):
        token = token.strip()
        if not token:
            continue
        if token.isdigit():
            token = f"E{token}"
        elif token.upper().startswith("E") and token[1:].isdigit():
            token = token.upper()
        else:
            continue
        if token not in ids:
            ids.append(token)
    return ids


def clean_final_answer(text: str, question: str = "", contract: Optional[OutputContract] = None) -> str:
    """Deterministic structural cleanup only.

    Removes accidental tool-call markup, Markdown wrappers, a leading
    ``Answer:`` prefix, wrapping quotes and an explicitly-labelled trailing
    source URL.  It never rewrites entities, numbers, units, aliases,
    parentheses, code, JSON or field counts; prompt-specific formatting is
    handled by the output contract and finalizer instruction instead.
    """
    t = str(text or "").strip()
    original = t
    contract = contract or derive_output_contract(question)
    preserve_layout = contract.mode in ("code", "json")
    had_tool_markup = bool(re.search(r"DSML|tool_call\s*>|<\/?tool_call|<\|", t, re.I))
    if had_tool_markup:
        marker = re.search(r"<\s*[|｜]?\s*DSML|<tool_call|<\s*\|", t, re.I)
        if marker:
            t = t[: marker.start()].strip()
        t = re.sub(r"<[^>]{0,80}(?:DSML|tool_call)[^>]*>.*", "", t, flags=re.S | re.I).strip()
        t = re.sub(r"<\s*[|｜].*", "", t, flags=re.S).strip()
    t = re.sub(r"^(?:Answer|Final Answer|答案|最终答案)\s*[:：]\s*", "", t, flags=re.I).strip()
    # T10: strip a trailing citation marker so the answer body stays clean for
    # exact graders; the gate reads the IDs separately before cleaning.
    t = _EVIDENCE_MARKER_RE.sub("", t).strip()
    if not preserve_layout:
        fence = re.fullmatch(r"```[A-Za-z0-9_+-]*\s*\n?(.*?)\n?```", t, flags=re.S)
        if fence:
            t = fence.group(1).strip()
        t = t.replace("**", "").replace("__", "").strip()
        if t.startswith("`") and t.endswith("`") and len(t) > 2 and "\n" not in t:
            t = t.strip("`").strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in ('"', "“", "”", "'"):
        t = t[1:-1].strip()
    if not contract.wants_source and not preserve_layout and "\n" not in t:
        t = re.sub(
            r"\s*[。.!！;；]?\s*(?:来源|参考(?:来源|链接)?|来源链接|source(?:s)?|reference(?:s)?)\s*[:：]?\s*https?://\S+.*$",
            "", t, flags=re.I | re.S,
        ).strip()
        t = re.sub(
            r"\s*[（(]\s*(?:来源|参考(?:来源|链接)?|source(?:s)?)\s*[:：]?\s*https?://[^）)]*[）)]",
            "", t, flags=re.I,
        ).strip()
        t = re.sub(r"\s*[。.!！;；]?\s*https?://\S+\s*$", "", t).strip()
    if contract.bare_field and not preserve_layout:
        t = re.sub(r"^(.{1,60}?)(?:领域|学科)$", r"\1", t).strip()
    if not preserve_layout:
        t = re.sub(r"[。；;]\s*$", "", t).strip()
    t = t.strip()
    if not t and had_tool_markup:
        return ""
    return t or original.strip()


def is_abstain_answer(text: str) -> bool:
    """Return True only when the whole candidate is a pure abstention.

    Mixed answers such as ``年龄：无法确定；所在地：湖南长沙`` contain concrete
    values and are not treated as abstentions.
    """
    t = str(text or "").strip()
    if not t or len(t) > 200:
        return False
    parts = [p.strip() for p in re.split(r"[；;\n]", t) if p.strip()]
    if len(parts) > 1:
        return all(is_abstain_answer(p) for p in parts)
    return bool(re.match(
        r"^(?:无法确定|无法回答|不知道|不确定|暂无法确定|无法查证|暂无数据|未披露|未公布|未提供|未找到|没有找到|"
        r"unable to determine|cannot determine|can't determine|not disclosed|no data|not available|not found)"
        r"(?:[。.!！\s:：(（]|$)",
        t, re.I,
    ))


def _answers_conflict(a: str, b: str) -> bool:
    """True when two compact final answers disagree on their concrete value."""
    def norm(s: str) -> str:
        x = re.sub(r"\s+", "", str(s or "").strip().strip("。.!！;；\"'“”"))
        return x.lower()
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    if na == nb or na in nb or nb in na:
        return False
    return True


def extract_direct_chain_path_candidate(
    tool_outputs: Sequence[Dict[str, Any]],
    prompt: str,
) -> str:
    """Recover an explicit direct S->T chain sum when the prompt promises no negative cycle.

    Some graph fixtures still contain back edges that look like negative cycles;
    once the direct v->v+1 chain from S to T has been verified and summed by a
    local tool, that S->T chain sum is the intended path answer.
    """
    p = str(prompt or "")
    if not re.search(r"不存在负权环|没有负权环|无负权环|no\s+negative\s+cycle", p, re.I):
        return ""
    patterns = (
        r"\bchain(?:\s+S\s*->\s*T)?\s+sum\s*[:=：]?\s*([+-]?\d+)",
        r"链(?:路径)?(?:总和|权重和|和)\s*[:=：]?\s*([+-]?\d+)",
    )
    for entry in reversed(list(tool_outputs or [])):
        if not isinstance(entry, dict) or not entry.get("ok", True):
            continue
        if str(entry.get("name") or "") not in ("run_python", "run_command"):
            continue
        text = str(entry.get("content") or "").replace("\r\n", "\n").replace("\r", "\n")
        if text.lstrip().startswith(("ERROR:", "TOOL ERROR", "Traceback")):
            continue
        text = re.sub(r"^\[Time note:[^\n]*\]\s*", "", text)
        for pat in patterns:
            ms = list(re.finditer(pat, text, re.I))
            if ms:
                try:
                    return str(int(ms[-1].group(1)))
                except Exception:
                    continue
    return ""


def extract_research_computed_candidate(
    tool_outputs: Sequence[Dict[str, Any]],
    prompt: str,
    contract: OutputContract,
) -> str:
    """Recover a concrete computed value from research-phase local tool output.

    Used only when the finalizer and compact finalizer fail to produce usable
    answer text.  Local calculation/command outputs are scanned newest-first;
    log/error/header lines and template placeholders are ignored.
    """
    ignored = (
        "Traceback", "ERROR:", "TOOL ERROR", 'File "', "Cell In", "[exit_code",
        "Saved:", "HTTP ", "URL: ", "Query:", "(no output)", "None", "null",
    )
    for entry in reversed(list(tool_outputs or [])):
        if not entry.get("ok", True):
            continue
        name = str(entry.get("name") or "")
        if name not in ("run_python", "run_command"):
            continue
        text = str(entry.get("content") or "").replace("\r\n", "\n").replace("\r", "\n")
        text = re.sub(r"^\[Time note:[^\n]*\]\s*", "", text)
        if name == "run_command":
            text = re.split(r"\n\[stderr\]\n", text, maxsplit=1)[0]
            text = re.sub(r"\n\[exit_code=-?\d+\]\s*$", "", text)
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if not lines:
            continue
        raw_candidates: List[str] = []
        for line in reversed(lines[-8:]):
            raw_candidates.append(line)
        if len(text.strip()) <= 300:
            raw_candidates.append(text.strip())
        for raw in raw_candidates:
            if not raw or raw.startswith(ignored):
                continue
            if contract.numeric_only:
                if is_numeric_like(raw):
                    pass
                else:
                    tail_match = re.search(r"(?:^|=|:|：|\s)(\S+)\s*$", raw)
                    if not tail_match or not is_numeric_like(tail_match.group(1)):
                        continue
                    raw = tail_match.group(1)
            cand = clean_final_answer(raw, prompt, contract)
            if not cand or is_abstain_answer(cand):
                continue
            if len(cand) > (600 if contract.mode in ("structured", "code") else 240):
                continue
            return cand
    return ""


def extract_prompt_total_count(prompt: str) -> Optional[int]:
    """Extract an explicitly stated dataset total (e.g. '共 600 本') from the prompt."""
    p = str(prompt or "")
    candidates: List[int] = []
    unit = r"(?:条|本|个|项|页|篇|行|张|份|件|家|款|台|次|名|组|只|所|位|人|套|封|道|题|笔)"
    patterns = [
        rf"(?:共(?:有|计|包含|计有)?|总共|一共|共计|合计|总计|总数为?|共有)\s*(?:有)?\s*([\d,]+)\s*{unit}",
        r"(?:共(?:有|计|包含)?|总共|一共|共计|合计|总计|总数为?)\s*(?:有)?\s*([\d,]+)(?![\d.])",
        r"(?:total\s+(?:of\s+)?|in\s+total[:\s]*)\s*([\d,]+)\s*(?:items?|records?|rows?|pages?|books?|entries?|products?|lines?|words?|files?|points?)?",
        r"([\d,]+)\s*(?:items?|records?|rows?|books?|entries?|products?|lines?)\s+(?:in\s+)?total\b",
    ]
    # Bare counts such as "这 21 个学院官网...逐个打开" carry the total only when
    # the prompt also asks to open/fetch each object one by one.
    if re.search(r"(?:逐个|逐一)\s*(?:打开|访问|抓取|获取|读取|下载)", p):
        for m in re.finditer(rf"(?<![\d.,])([\d,]{{1,6}})\s*{unit}", p):
            try:
                n = int(m.group(1).replace(",", ""))
            except Exception:
                continue
            if 2 <= n <= 5000:
                candidates.append(n)
    for pat in patterns:
        for m in re.finditer(pat, p, re.I):
            try:
                n = int(m.group(1).replace(",", ""))
            except Exception:
                continue
            if n > 0:
                candidates.append(n)
    if not candidates:
        return None
    # When a prompt states nested counts (e.g. 30 pages, 20 per page, 600 total),
    # the largest explicitly stated total is the dataset size.
    return max(candidates)


def extract_parsed_counts(tool_outputs: Sequence[Dict[str, Any]]) -> List[int]:
    """Collect explicit parsed/processed item counts printed by local tools."""
    counts: List[int] = []
    patterns = [
        r"parsed_count\s*[:=：]\s*(\d+)",
        r"(?:parsed_total|total_parsed|parsed_items?|total_items?|item_count|row_count|records_total|total_records|total_count)\s*[:=：]\s*(\d+)",
        r"(?:books?|items?|records?|rows?|entries?|products?|pages?)\s+parsed\s*[:=：]\s*(\d+)",
        r"parsed\s+[:=：]?\s*(\d+)\s*(?:books?|items?|records?|rows?|entries?|products?)",
        r"(?:解析条数|解析数量|总条数|记录总数|数据总数|共解析|已解析|抓取条数|处理条数)\s*[:=：]?\s*(\d+)",
        r"共\s*(\d+)\s*(?:条|本|项|行)\s*(?:记录|数据|商品|书籍|结果)?",
        # "total 600 hits 49" is a processed-count line, while "TOTAL 20 21"
# is answer-of-total (two bare numbers): do not read the latter as parsed.
        r"(?m)^\s*total(?:\s+(?:items?|books?|records?|rows?|entries?|pages?))?\s*[:=：]?\s*(\d+)(?![\d.])(?!\s+\d)",
        r"\btotal\s+(?:items?|books?|records?|rows?|entries?|pages?)\s*[:=：]?\s*(\d+)(?![\d.])",
    ]
    for entry in reversed(list(tool_outputs or [])):
        if not isinstance(entry, dict) or not entry.get("ok", True):
            continue
        if str(entry.get("name") or "") not in ("run_python", "run_command"):
            continue
        text = str(entry.get("content") or "").replace("\r\n", "\n").replace("\r", "\n")
        if text.lstrip().startswith(("ERROR:", "TOOL ERROR", "Traceback")):
            continue
        text = re.sub(r"^\[Time note:[^\n]*\]\s*", "", text)
        for pat in patterns:
            for m in re.finditer(pat, text, re.I):
                try:
                    counts.append(int(m.group(1)))
                except Exception as exc:
                    log(f"extract_parsed_counts: 忽略 {type(exc).__name__}: {exc}")
    return counts


def parse_last_crawl_status(tool_outputs: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Return the last crawl result's coverage fields."""
    last: Optional[Dict[str, Any]] = None
    for entry in list(tool_outputs or []):
        if not isinstance(entry, dict) or str(entry.get("name") or "") != "crawl":
            continue
        text = str(entry.get("content") or "")
        m = re.search(r"limit_reached\s*=\s*(true|false)", text, re.I)
        if not m:
            continue
        pending_m = re.search(r"\bpending\s*=\s*(\d+)", text, re.I)
        failed_m = re.search(r"\bfailed\s*=\s*(\d+)", text, re.I)
        matched_m = re.search(r"\bmatched\s*=\s*(\d+)", text, re.I)
        saved_m = re.search(r"\bsaved\s*=\s*(\S+)", text, re.I)
        last = {
            "limit_reached": m.group(1).lower() == "true",
            "pending": int(pending_m.group(1)) if pending_m else 0,
            "failed": int(failed_m.group(1)) if failed_m else 0,
            "matched": int(matched_m.group(1)) if matched_m else None,
            "saved": saved_m.group(1) if saved_m else "",
        }
    return last


def parse_web_fetch_coverage(
    tool_outputs: Sequence[Dict[str, Any]], prompt: str = ""
) -> Dict[str, Any]:
    """Summarize distinct URLs fetched successfully/failed from web_fetch outputs.

    URLs already printed in the prompt itself (usually the starting index page)
    are excluded from the object-page coverage count.
    """
    statuses: Dict[str, Dict[str, Any]] = {}
    prompt_keys = {_url_seen_key(u) for u in _extract_urls_from_text(prompt)} if prompt else set()

    def note(url: str, status: Any, ok: bool) -> None:
        if not re.match(r"^https?://", url or ""):
            return
        key = _url_seen_key(url)
        statuses[key] = {"url": url, "status": status, "ok": bool(ok)}

    for entry in list(tool_outputs or []):
        if not isinstance(entry, dict) or str(entry.get("name") or "") != "web_fetch":
            continue
        text = str(entry.get("content") or "").replace("\r\n", "\n").replace("\r", "\n")
        for m in re.finditer(
            r"(?m)^\[(ERR|BLOCKED|SKIPPED|\d{3})\]\s+(?:NEW_URL_NOT_IN_TRANSCRIPT\s+)?(https?://\S+)",
            text,
        ):
            raw_status = m.group(1)
            if raw_status.isdigit():
                code = int(raw_status)
                note(m.group(2), code, 200 <= code < 400)
            else:
                note(m.group(2), raw_status, False)
        for m in re.finditer(r"(?m)^URL:\s*(\S+)\s*\nHTTP:\s*(\d{3})\b", text):
            code = int(m.group(2))
            note(m.group(1), code, 200 <= code < 400)
        for m in re.finditer(r"(?m)^HTTP\s+(\d{3})\s+for\s+(\S+)", text):
            code = int(m.group(1))
            note(m.group(2), code, 200 <= code < 400)
        for m in re.finditer(r"(?m)^FETCH\s+(?:FAILED|BLOCKED|SKIPPED)\s+for\s+(\S+)", text):
            note(m.group(1), "ERR", False)
    object_statuses = {k: v for k, v in statuses.items() if k not in prompt_keys}
    ok_count = sum(1 for v in object_statuses.values() if v["ok"])
    failed_urls = [v["url"] for v in object_statuses.values() if not v["ok"]]
    return {
        "available": bool(statuses),
        "attempted": len(statuses),
        "ok": ok_count,
        "failed": len(failed_urls),
        "failed_urls": failed_urls,
        "counted_statuses": len(object_statuses),
    }


def _latest_missing_clue(tool_outputs: Sequence[Dict[str, Any]]) -> str:
    """Detect an explicit non-empty 'missing [...]' report from local tools."""
    for entry in reversed(list(tool_outputs or [])):
        if not isinstance(entry, dict) or not entry.get("ok", True):
            continue
        if str(entry.get("name") or "") not in ("run_python", "run_command"):
            continue
        text = str(entry.get("content") or "").replace("\r\n", "\n").replace("\r", "\n")
        m = re.search(
            r"(?:\bmissing(?:_pages|_items|_ids)?\b|缺失(?:页|项|条|记录|元素)?)\s*[:=：]?\s*\[([^\]]*\d[^\]]*)\]",
            text, re.I,
        )
        if m:
            return f"tool output reports missing pages/items [{m.group(1).strip()[:100]}]"
    return ""


def coverage_gate_issue(prompt: str, tool_outputs: Sequence[Dict[str, Any]]) -> str:
    """Detect an incomplete exhaustive count against prompt-stated totals / crawl fields.

    Uses only prompt numbers and tool-returned crawl/run_python fields, never
    question IDs, domains or per-task thresholds.
    """
    prompt_total = extract_prompt_total_count(prompt)
    if prompt_total is None:
        return ""
    p = str(prompt or "")
    # Only exhaustive/count-style requests are gated; a stated total in a
    # prompt asking for one key/record is not an enumeration requirement.
    if not re.search(
        r"共有多少|总共有多少|总共多少|一共多少|有多少|多少(?:本|条|个|项|件|名|人|台|款|页)?|"
        r"统计.{0,24}(?:多少|数量|总数|合计|总计|总数)|统计一下|"
        r"how\s+many|count\b|number\s+of\b|total\s+number|sum\s+of\b",
        p, re.I,
    ):
        return ""
    counts = extract_parsed_counts(tool_outputs)
    parsed_max = max(counts) if counts else None
    crawl = parse_last_crawl_status(tool_outputs)
    crawl_incomplete = bool(crawl and (
        crawl.get("limit_reached") or int(crawl.get("pending") or 0) > 0 or int(crawl.get("failed") or 0) > 0
    ))
    fetch_cov = parse_web_fetch_coverage(tool_outputs, prompt=p)
    per_object = bool(re.search(r"(?:逐个|逐一)\s*(?:打开|访问|抓取|获取|读取|下载)", p))
    if (
        per_object
        and fetch_cov.get("available")
        and int(fetch_cov.get("ok") or 0) < prompt_total
    ):
        missing = max(0, prompt_total - int(fetch_cov.get("ok") or 0))
        failed_urls = list(fetch_cov.get("failed_urls") or [])[:5]
        fail_note = ("; failed URLs: " + ", ".join(failed_urls)) if failed_urls else ""
        return (
            f"prompt asks to open {prompt_total} items one by one but only "
            f"{int(fetch_cov.get('ok') or 0)}/{prompt_total} distinct URLs were fetched successfully "
            f"(need {missing} more{fail_note})"
        )
    if parsed_max is not None and parsed_max < prompt_total:
        return (
            f"prompt states {prompt_total} items but parsed_count={parsed_max} "
            f"({parsed_max}/{prompt_total} parsed)"
        )
    missing_clue = _latest_missing_clue(tool_outputs)
    if (parsed_max is None or parsed_max < prompt_total) and missing_clue:
        return f"prompt states {prompt_total} items and {missing_clue}"
    if parsed_max is None and crawl_incomplete:
        return (
            f"prompt states {prompt_total} items and latest crawl has "
            f"limit_reached={str(bool(crawl.get('limit_reached'))).lower()} "
            f"pending={int(crawl.get('pending') or 0)} failed={int(crawl.get('failed') or 0)} "
            "while parsed_count is missing"
        )
    return ""


def strict_output_format_issue(answer: str, prompt: str) -> str:
    """Return a violation description for strict 'only output X' prompts."""
    if not strict_only_output_prompt(prompt):
        return ""
    t = str(answer or "").strip()
    if not t or is_abstain_answer(t):
        return ""
    if "\n" in t or "\r" in t:
        return "answer contains newline(s)"
    if "```" in t:
        return "answer contains code fence"
    if re.match(r"^\s*(?:[-*•]|\d+[.、)]|[（(]\d+[)）])\s+", t):
        return "answer contains list markup"
    if t.startswith("**") or t.endswith("**"):
        return "answer contains markdown bold markup"
    if re.search(
        r"(?:^|[。；;！!])\s*(?:提取(?:结果|到)?|结果如下?|过程如下?|步骤|说明|解释|分析|答案|最终答案|输出|"
        r"隐藏文字|隐藏消息|明文|步骤如下|首先|其次|最后|因此)\s*(?:[:：]|如下)",
        t,
    ):
        return "answer contains process label/explanation"
    if re.match(
        r"^(?:提取|提取结果|提取到|结果如下|过程|步骤|说明|解释|分析|答案|最终答案|输出|"
        r"answer|result|explanation|process|extracted)\b\s*[:：]?",
        t, re.I,
    ):
        return "answer starts with a process label"
    return ""


def _ends_with_unfinished_truncation(
    raw_candidate: str,
    normalized_candidate: str,
    normalized_full: str,
) -> bool:
    """True only when a prefix stops at an ellipsis or in the middle of a word."""
    raw = str(raw_candidate or "").strip()
    if re.search(r"(?:\.{3,}|…)\s*[\"'”’)\]]*\s*$", raw):
        return True
    if not normalized_candidate or not normalized_full.startswith(normalized_candidate):
        return False
    # A complete word is followed by whitespace/punctuation (or ends the text);
    # a mid-word cut is followed immediately by another ASCII word character.
    if not re.search(r"[A-Za-z0-9]$", normalized_candidate):
        return False
    rest = normalized_full[len(normalized_candidate):]
    return bool(rest and re.match(r"[A-Za-z0-9]", rest[0]))


def detect_truncated_long_answer(
    answer: str,
    prompt: str,
    contract: OutputContract,
    tool_outputs: Sequence[Dict[str, Any]],
    gate_warnings: Sequence[str] = (),
    root: Optional[Path] = None,
) -> str:
    """Detect an answer that is a visibly cut-off prefix of a long tool result."""
    ans = str(answer or "").strip()
    if not ans or is_abstain_answer(ans):
        return ""
    if getattr(contract, "numeric_only", False) or contract.mode in ("json", "code"):
        return ""
    p = str(prompt or "")
    # Do not flag prompts that legitimately request a short key/number/word.
    if re.search(
        r"只(?:要|需|请)?(?:输出|给|返回).{0,20}(?:密钥|密码|单词|数字|整数|编号|名称|名字|key|word|number|integer|digits?)",
        p, re.I,
    ):
        return ""
    def norm(s: str) -> str:
        x = re.sub(r"\s+", " ", str(s or "")).strip().strip("。.!！;；\"'“”")
        x = re.sub(r"(?:\.{3}|…)+$", "", x).strip()
        return x.lower()
    na = norm(ans)
    if len(na) < 20:
        return ""

    def candidate_issue(candidate: str, source: str) -> str:
        c = str(candidate or "").strip()
        if len(c) < 1000 or len(ans) >= 0.10 * len(c):
            return ""
        letters = len(re.findall(r"[A-Za-z\u4e00-\u9fff]", c))
        if letters / max(1, len(c)) < 0.25:
            return ""
        if re.match(r"^(?:<!DOCTYPE|<html|\{|\[)", c, re.I):
            return ""
        markup = len(re.findall(r"<(?:div|article|span|script|a)\b|href=|class=", c, re.I))
        if markup > 3:
            return ""
        nc = norm(c)
        # Reject only a true truncated prefix.  A short complete phrase that
        # merely appears somewhere inside a long dump must not be flagged.
        if not nc.startswith(na):
            return ""
        if not _ends_with_unfinished_truncation(ans, na, nc):
            return ""
        return (
            f"{source} result is {len(c)} chars while answer is {len(ans)} chars (<10%); "
            "truncated prefix ends mid-word/ellipsis"
        )

    for entry in reversed(list(tool_outputs or [])[-12:]):
        if not isinstance(entry, dict) or not entry.get("ok", True):
            continue
        name = str(entry.get("name") or "")
        if name not in ("run_python", "run_command", "read_file", "write_file"):
            continue
        text = str(entry.get("content") or "").replace("\r\n", "\n").replace("\r", "\n")
        if name == "run_command":
            text = re.split(r"\n\[stderr\]\n", text, maxsplit=1)[0]
            text = re.sub(r"\n\[exit_code=-?\d+\]\s*$", "", text)
        text = re.sub(r"^\[Time note:[^\n]*\]\s*", "", text)
        issue = candidate_issue(text, name)
        if issue:
            return issue
    if root is not None:
        try:
            root_p = Path(root)
            checked = 0
            for pth in root_p.rglob("*"):
                if checked >= 40:
                    break
                try:
                    if not pth.is_file() or pth.suffix.lower() not in (".txt", ".md", ".out", ".answer", ".result"):
                        continue
                    rel_parts = set(pth.relative_to(root_p).parts)
                    if rel_parts & {"downloads", "__pycache__", ".git", "test50_fixtures"}:
                        continue
                    size = pth.stat().st_size
                    if not (1000 <= size <= 200000):
                        continue
                    checked += 1
                    text = pth.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    continue
                issue = candidate_issue(text, f"workspace file {pth.name}")
                if issue:
                    return issue
        except Exception as exc:
            log(f"detect_truncated_long_answer: 忽略 {type(exc).__name__}: {exc}")
    return ""

_ERROR_MARK_RE = re.compile(
    r"(?:permissionerror|tool error|traceback|stderr|blocked path|sandbox blocked|"
    r"strict sandbox|error:|exception|timed out|timeout|refused|denied|failed|"
    r"not found|enoent|access is denied)",
    re.I,
)


def answer_is_tool_error(candidate: str, failed_outputs: Sequence[str]) -> bool:
    """P0-B: detect when a candidate is copied from a failed tool output.

    Matches either the normalized first 60 chars of the most recent ok=false
    output inside the candidate, or the whole candidate (>= 12 chars, with an
    error marker) inside a recent failed output.  Conservative: short numeric
    or ordinary text answers never match.
    """
    raw = str(candidate or "").strip()
    if not raw or len(raw) < 8:
        return False
    cand = re.sub(r"\s+", "", raw)
    if len(cand) < 8:
        return False
    for output in reversed(list(failed_outputs or [])[-6:]):
        out = re.sub(r"\s+", "", str(output or ""))
        if not out:
            continue
        prefix = out[:60]
        if len(prefix) >= 8 and prefix and prefix in cand:
            return True
        if len(cand) >= 12 and _ERROR_MARK_RE.search(raw) and cand in out:
            return True
    return False


def citations_enabled() -> bool:
    """P0-A: HB_CITATIONS=0 disables automatic/direct-path citations."""
    raw = os.environ.get("HB_CITATIONS", "1")
    return str(raw).strip().lower() not in ("0", "false", "off", "no")


def _cite_norm(text: str) -> str:
    s = unicodedata.normalize("NFKC", str(text or "")).lower()
    s = re.sub(r"\s+", " ", s).strip()
    return s.strip("。.!！;；\"'“”")


def _cite_boundary_match(needle: str, haystack: str) -> bool:
    if not needle or not haystack:
        return False
    pat = r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])"
    return re.search(pat, haystack) is not None


def _cite_compact(text: str) -> str:
    return re.sub(r"\s*([,;:/|\-])\s*", r"\1", _cite_norm(text))


def _cite_number_equiv(needle: str, haystack: str) -> bool:
    """Conservative float equality for formatting-only differences (33.2 vs 33.20)."""
    n = _cite_norm(needle).replace(",", "")
    if not re.fullmatch(r"-?\d+(?:\.\d+)?%?", n):
        return False
    pct = n.endswith("%")
    num_s = n.rstrip("%")
    try:
        val = float(num_s)
    except ValueError:
        return False
    for tok in re.findall(r"-?\d+(?:\.\d+)?%?", _cite_norm(haystack).replace(",", "")):
        if tok.endswith("%") != pct:
            continue
        try:
            if abs(float(tok.rstrip("%")) - val) <= max(1e-9, abs(val) * 1e-9):
                return True
        except ValueError:
            continue
    return False


def evidence_matches_answer(answer: str, entry: Dict[str, Any]) -> bool:
    """Return True only when an evidence entry conservatively supports the answer.

    Matching is intentionally literal: normalized answer text must appear as a
    boundary-respecting substring of the quote or source/url, or be numerically
    equal after formatting normalization.  No fuzzy keyword guessing.
    """
    ans = _cite_norm(answer)
    if not ans or len(ans) > 500:
        return False
    if re.fullmatch(r"(?:无法确定|不确定|未知|unable to determine|unknown)", ans):
        return False
    quote = _cite_norm(entry.get("quote") or "")
    source = _cite_norm(entry.get("source") or "")
    url = _cite_norm(entry.get("url") or "")
    targets = [t for t in (quote, source, url) if t]
    if not targets:
        return False
    variants = {ans, _cite_compact(ans)}
    for target in targets:
        t_variants = {target, _cite_compact(target)}
        for needle in variants:
            if len(needle) < 2:
                # Single-character answers only match a standalone token.
                if _cite_boundary_match(needle, target):
                    return True
                continue
            for hay in t_variants:
                if needle in hay and _cite_boundary_match(needle, hay):
                    return True
    if _cite_number_equiv(ans, quote):
        return True
    # Multi-token textual answers: require every significant token to appear
    # as a standalone token in the quote (still conservative, no partial credit).
    tokens = [t for t in re.findall(r"[a-z0-9\u4e00-\u9fff]+", ans) if len(t) >= 2]
    if len(tokens) >= 2 and quote and len(ans) >= 5:
        if all(_cite_boundary_match(tok, quote) for tok in tokens):
            return True
    return False


def auto_cite_evidence(answer: str, entries: Sequence[Dict[str, Any]]) -> List[str]:
    """Map a direct-path answer to supporting evidence IDs (conservative)."""
    matched: List[str] = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        eid = str(entry.get("id") or "").strip()
        if not eid or eid in matched:
            continue
        if evidence_matches_answer(answer, entry):
            matched.append(eid)
    return matched


def submission_fallback_answer(prompt: str, contract: OutputContract, reasons: Sequence[str]) -> str:
    """Deterministic post-retry fallback. Never used for model-generated text;
    it is an explicit abstention/error state after every candidate fails gate."""
    if contract.json_only:
        return json.dumps({"error": "unable_to_determine"}, ensure_ascii=False)
    if contract.language == "en":
        return "Unable to determine."
    return "无法确定"
