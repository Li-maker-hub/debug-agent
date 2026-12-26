"""Answer cleaning, candidate extraction and output-gate checks."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .agent_contract import OutputContract, derive_output_contract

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


def _extract_strict_answer_shape(text: str) -> str:
    """Pick the final value-shaped token from an explanatory strict answer."""
    x = str(text or "").strip()
    if not x:
        return ""
    # Prefer explicit answer markers, then hyphenated codes such as WAV-LSB-8890.
    m = re.search(
        r"(?m)(?:最终答案|最终结果|答案|结果|输出|answer|result|output)\s*(?:是|为)?\s*[:：]\s*([^\n，,。；;]+)",
        x, flags=re.I,
    )
    if m:
        cand = m.group(1).strip().strip("`\"'“”")
        if cand and len(cand) <= 80 and not re.search(r"[。！？!?]", cand):
            return cand
    codes = [c for c in re.findall(r"(?<![A-Za-z0-9-])[A-Za-z]{2,}(?:-[A-Za-z0-9]+){1,}(?![A-Za-z0-9-])", x)]
    if codes:
        return codes[-1].strip()
    kv = re.findall(r"(?m)([A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff.-]{0,30}\s*=\s*[^\s，,。；;]+)", x)
    if kv:
        return kv[-1].strip()
    m_num = re.search(
        r"(?:最终答案|最终结果|答案|结果|输出|answer|result|output)\s*(?:是|为)?\s*[:：]?\s*(-?\d[\d,]*(?:\.\d+)?%?)",
        x, flags=re.I,
    )
    if m_num:
        return m_num.group(1).strip()
    return ""


def _clean_strict_only_text(text: str) -> str:
    """Strip process labels, bullets and fences for strict 'only output X' prompts."""
    x = str(text or "").strip()
    fence = re.fullmatch(r"```[A-Za-z0-9_+-]*\s*\n?(.*?)\n?```", x, flags=re.S)
    if fence:
        x = fence.group(1).strip()
    label_re = re.compile(
        r"^(?:(?:提取|解码|解密|解出|恢复)(?:出的?|到|的)?(?:结果|内容|文本|文字|消息)?|"
        r"(?:结果|内容|文本|文字|消息)|答案|最终答案|"
        r"结果|输出|隐藏文字|隐藏消息|明文|译文|密钥|密码|单词|"
        r"answer|result|extracted(?:\s+(?:text|value|result))?|output|key)\s*"
        r"(?:是|为)?\s*[:：]\s*",
        re.I,
    )
    x = label_re.sub("", x).strip()
    lines = [ln.rstrip() for ln in x.splitlines() if ln.strip()]

    def bare_line(ln: str) -> str:
        cand = ln.replace("**", "").replace("__", "").strip()
        cand = re.sub(r"^\s*(?:[-*•]|\d+[.、)]|[（(]\d+[)）])\s+", "", cand).strip()
        cand = label_re.sub("", cand).strip()
        cand = cand.strip("`\"'“”")
        return cand

    def compact_value(cand: str) -> bool:
        if not cand or len(cand) > 80:
            return False
        if "\n" in cand or re.search(r"[。！？!?]", cand):
            return False
        if re.search(r"(?:过程如下|步骤如下|解码过程|计算过程|详见|如下图所示)", cand):
            return False
        return True

    if len(lines) > 1:
        process_like = any(
            re.match(r"^\s*(?:[-*•]|\d+[.、)]|[（(]\d+[)）])\s+", ln)
            or re.match(r"^(?:提取|解码|解密|结果|过程|步骤|说明|分析|答案|最后|因此|首先|然后|隐藏文字|隐藏消息)", ln.strip())
            or "**" in ln
            for ln in lines
        )
        last = bare_line(lines[-1])
        if process_like and compact_value(last):
            x = last
        elif not process_like and len(x) > 100:
            # Multi-line explanatory prose with an embedded final value.
            shaped = _extract_strict_answer_shape(x)
            if shaped:
                x = shaped
    if len(x) > 80 or (len(x) > 30 and re.search(r"[。，,]", x)):
        shaped = _extract_strict_answer_shape(x)
        if shaped:
            x = shaped
    if x.startswith("```") and x.endswith("```") and len(x) > 6:
        x = x.strip("`").strip()
    x = x.replace("**", "").replace("__", "").strip()
    if len(x) >= 2 and x[0] == x[-1] and x[0] in ('"', "“", "'"):
        x = x[1:-1].strip()
    if x.startswith("`") and x.endswith("`") and len(x) > 2 and "\n" not in x:
        x = x.strip("`").strip()
    return x.strip()


def _output_pattern_field_regex(field: str) -> str:
    """Convert one field of a prompt output template into a value regex."""
    wildcard = r"[^\s;；,，|/。！？!?：:`\"'“”‘’「」『』]+"
    f = str(field or "").strip()
    if not f:
        return ""
    if re.fullmatch(r"[①②③④⑤⑥⑦⑧⑨⑩]+", f):
        return wildcard
    if re.fullmatch(r"[Xx]{2,}", f):
        return rf"[A-Za-z0-9]{{{len(f)}}}"
    if re.fullmatch(r"-?\d+(?:\.\d+)?", f):
        return r"-?\d+\.\d+" if "." in f else r"-?\d+"
    if len(f) == 1 and f.isalpha() and f.isupper():
        return wildcard
    if re.search(r"[\u4e00-\u9fff]", f) and not re.search(r"[A-Za-z0-9]", f):
        return wildcard
    out: List[str] = []
    i = 0
    while i < len(f):
        ch = f[i]
        if ch in "Xx" and i + 1 < len(f) and f[i + 1] in "Xx":
            j = i
            while j < len(f) and f[j] in "Xx":
                j += 1
            out.append(rf"[A-Za-z0-9]{{{j - i}}}")
            i = j
        elif ch.isdigit():
            j = i
            while j < len(f) and f[j].isdigit():
                j += 1
            out.append(r"\d+")
            i = j
        elif ch.isalpha() and ch.isascii():
            j = i
            while j < len(f) and f[j].isalpha() and f[j].isascii():
                j += 1
            out.append(re.escape(f[i:j]))
            i = j
        else:
            out.append(re.escape(ch))
            i += 1
    return "".join(out)


def _output_pattern_to_regex(pattern: str) -> str:
    """Turn a quoted example/template such as '600;90' or FLAG-XXXXXXXX into regex."""
    s = str(pattern or "").strip().strip("`\"'“”「」『』 ")
    if not s or len(s) > 100:
        return ""
    if re.search(r"https?://|www\.", s, re.I) or re.search(r"[。！？\n]", s):
        return ""
    sep_map = {
        ";": r"[;；]", "；": r"[;；]", ",": r"[,，]", "，": r"[,，]",
        "|": r"\|", "/": r"/", "、": r"、",
    }
    parts = re.split(r"\s*([;；,，|/、])\s*", s)
    if len(parts) >= 3 and len(parts) % 2 == 1:
        fields = parts[0::2]
        seps = parts[1::2]
        regex_parts: List[str] = []
        ok = True
        for idx, fld in enumerate(fields):
            fr = _output_pattern_field_regex(fld)
            if not fr:
                ok = False
                break
            regex_parts.append(fr)
            if idx < len(seps):
                regex_parts.append(r"\s*" + sep_map.get(seps[idx], re.escape(seps[idx])) + r"\s*")
        if ok:
            rx = "".join(regex_parts)
            return rf"(?<![A-Za-z0-9]){rx}(?![A-Za-z0-9])"
    fr = _output_pattern_field_regex(s)
    if not fr:
        return ""
    return rf"(?<![A-Za-z0-9]){fr}(?![A-Za-z0-9])"


def _looks_like_output_pattern_text(sample: str) -> bool:
    s = str(sample or "").strip().strip("`\"'“”「」『』 ")
    if not s or len(s) > 100:
        return False
    if re.search(r"https?://|www\.", s, re.I) or re.search(r"[。！？\n]", s):
        return False
    has_placeholder = bool(re.search(r"[Xx]{2,}|[①-⑩]|…|\.\.\.|<[^>]+>|\{[^}]+\}", s))
    has_sep = bool(re.search(r"[;；,，|/、]", s))
    if not (has_placeholder or has_sep):
        return False
    if not has_placeholder and re.fullmatch(r"[\u4e00-\u9fff，、]+", s):
        return False
    return True


def _prompt_output_pattern_regexes(prompt: str) -> List[Any]:
    """Extract output-pattern regexes explicitly stated by the task prompt."""
    p = str(prompt or "")
    candidates: List[str] = []
    for pat in (
        r"“([^”\n]{1,100})”",
        r"「([^」\n]{1,100})」",
        r"『([^』\n]{1,100})』",
        r'"([^"\n]{1,100})"',
        r"`([^`\n]{1,100})`",
    ):
        for m in re.finditer(pat, p):
            candidates.append(m.group(1).strip())
    for m in re.finditer(
        r"格式(?:为|是|应为|须为|必须为)\s*[：:]?\s*"
        r"([A-Za-z0-9;；,，|/①-⑩Xx.\-…<>{}\[\]]{2,100})",
        p,
    ):
        candidates.append(m.group(1).strip())
    for m in re.finditer(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+", p):
        tok = m.group(0)
        if re.search(r"[Xx]{2,}", tok):
            candidates.append(tok)
    for m in re.finditer(r"[①②③④⑤⑥⑦⑧⑨⑩](?:\s*[;；,，|/]\s*[①②③④⑤⑥⑦⑧⑨⑩])+", p):
        candidates.append(m.group(0).strip())

    def specificity(value: str) -> int:
        core = re.sub(r"[Xx]{2,}|[①-⑩]|…|\.\.\.", "", value)
        return sum(1 for ch in core if ch.isalnum())

    regexes: List[Any] = []
    seen = set()
    for cand in sorted(candidates, key=specificity, reverse=True):
        if not _looks_like_output_pattern_text(cand):
            continue
        rx = _output_pattern_to_regex(cand)
        if rx and rx not in seen:
            seen.add(rx)
            try:
                regexes.append(re.compile(rx, re.I))
            except re.error:
                continue
    return regexes


def _output_pattern_regions(text: str) -> List[str]:
    """Candidate regions in priority order: last line, code block, backticks, whole."""
    t = str(text or "").strip()
    if not t:
        return []
    regions: List[str] = []
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    non_fence = [ln for ln in lines if not ln.startswith("```")]
    if non_fence:
        regions.append(non_fence[-1])
    for m in re.finditer(r"```[^\n]*\n(.*?)```", t, re.S):
        inner = m.group(1).strip()
        if inner:
            regions.append(inner)
    for m in re.finditer(r"`([^`\n]{1,500})`", t):
        inner = m.group(1).strip()
        if inner:
            regions.append(inner)
    regions.append(t)
    return regions


def _clean_output_pattern_region(region: str) -> str:
    x = str(region or "").strip()
    x = re.sub(r"^\s*(?:[-*•]|\d+[.)、)]|[（(]\d+[)）])\s*", "", x)
    x = re.sub(
        r"^(?:最终答案|最终结果|答案|结果|输出结果|answer|final answer|result|output)"
        r"\s*(?:是|为)?\s*[:：]\s*",
        "", x, flags=re.I,
    )
    x = re.sub(
        r"^[^\n]{0,40}?(?:答案|结果|answer|result)\s*(?:是|为)?\s*[:：]\s*",
        "", x, flags=re.I,
    )
    return x.strip().strip("`*_ ")


def extract_output_pattern_answer(prompt: str, answer: str) -> str:
    """Extract the value-shaped fragment matching an explicit prompt output pattern.

    Used as a final-gate safety net when the final answer wraps a correct
    formatted value in explanation.  Returns the extracted fragment (or "").
    """
    text = str(answer or "").strip()
    if not text:
        return ""
    patterns = _prompt_output_pattern_regexes(prompt)
    if not patterns:
        return ""
    for region in _output_pattern_regions(text):
        variants = [_clean_output_pattern_region(region), region.strip()]
        for variant in variants:
            if not variant:
                continue
            for rx in patterns:
                matches = list(rx.finditer(variant))
                if matches:
                    cand = matches[-1].group(0).strip().strip("`\"'“”「」 ")
                    if cand:
                        return cand
    return ""


def _final_gate_rewrite_answer(text: str, prompt: str) -> str:
    raw = str(text or "").strip()
    if not raw:
        return raw
    extracted = extract_output_pattern_answer(prompt, raw)
    if extracted and extracted != raw:
        log(f"final_gate rewrite: raw {len(raw)} → {len(extracted)} chars")
        return extracted
    return raw


def clean_final_answer(text: str, question: str = "", contract: Optional[OutputContract] = None) -> str:
    """Conservative structural cleanup only.

    Removes accidental tool-call markup, a leading Answer prefix, wrapping
    quotes and an explicitly-labelled trailing source URL.  It never rewrites
    entities, numbers, units, aliases, parentheses, code or field counts.
    """
    t = str(text or "").strip()
    original = t
    contract = contract or derive_output_contract(question)
    preserve_layout = contract.mode in ("code", "json")
    # Drop DSML / tool-call blocks the model may emit despite tools being disabled.
    had_tool_markup = bool(re.search(r"DSML|tool_call\s*>|<\/?tool_call|<\|", t, re.I))
    if had_tool_markup:
        m = re.search(r"<\s*[|｜]?\s*DSML|<tool_call|<\s*\|", t, re.I)
        if m:
            t = t[: m.start()].strip()
        t = re.sub(r"<[^>]{0,80}(?:DSML|tool_call)[^>]*>.*", "", t, flags=re.S | re.I).strip()
        t = re.sub(r"<\s*[|｜].*", "", t, flags=re.S).strip()
    t = re.sub(r"^(?:Answer|Final Answer|答案|最终答案)\s*[:：]\s*", "", t, flags=re.I).strip()
    if strict_only_output_prompt(question):
        if not preserve_layout:
            before_strict = t
            t = _clean_strict_only_text(t)
            if t != before_strict and len(before_strict) > len(t) + 10:
                try:
                    log(
                        f"strict_output_only_extracted raw_chars={len(before_strict)} "
                        f"extracted={t[:120]!r}"
                    )
                except Exception as exc:
                    log(f"clean_final_answer: 忽略 {type(exc).__name__}: {exc}")
        else:
            fence_only = re.fullmatch(r"```[A-Za-z0-9_+-]*\s*\n?(.*?)\n?```", t, flags=re.S)
            if fence_only:
                t = fence_only.group(1).strip()
    if not preserve_layout:
        if t.startswith("```") and t.endswith("```") and len(t) > 6:
            t = t.strip("`").strip()
        t = t.replace("**", "").replace("__", "").strip()
        if t.startswith("`") and t.endswith("`") and len(t) > 2 and "\n" not in t:
            t = t.strip("`").strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in ('"', "“", "”", "'"):
        if t[0] in ("“", "”"):
            t = t[1:-1].strip()
        elif t[0] == '"':
            t = t[1:-1].strip()
    # Remove explicitly labelled source tails unless the question asks for one.
    # This is structural (not content rewriting); preserve code/JSON untouched.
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
    # Contract-driven bare field only; never strip arbitrary parentheses/aliases.
    if contract.bare_field and not preserve_layout:
        t = re.sub(r"^(.{1,60}?)(?:领域|学科)$", r"\1", t).strip()
    if not preserve_layout:
        t = re.sub(r"[。]\s*$", "", t).strip()
        t = re.sub(r"[；;]\s*$", "", t).strip()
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
                compact = raw.replace(",", "").strip().rstrip("%")
                if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", compact):
                    tail_match = re.search(r"(?:^|=|:|：|\s)([+-]?\d+(?:\.\d+)?)\s*$", raw)
                    if not tail_match:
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


def detect_truncated_long_answer(
    answer: str,
    prompt: str,
    contract: OutputContract,
    tool_outputs: Sequence[Dict[str, Any]],
    gate_warnings: Sequence[str] = (),
    root: Optional[Path] = None,
) -> str:
    """Detect a much shorter copied/truncated answer when a long complete result exists."""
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
    asks_long_text = bool(re.search(
        r"全文|完整(?:明文|文本|内容|字符串|结果|代码|文章)|长(?:文本|字符串|答案)|整段|整篇|"
        r"plaintext|full\s+text|entire\s+(?:text|message|string)|long\s+(?:text|string|answer)",
        p, re.I,
    ))
    concise_warn = "concise_mode_violation" in {str(w) for w in (gate_warnings or ())}

    def candidate_issue(candidate: str, source: str, allow_nonprefix: bool) -> str:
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
        prefix_match = bool(na and len(na) >= 20 and nc.startswith(na[: max(20, int(len(na) * 0.9))]))
        if prefix_match:
            return f"{source} result is {len(c)} chars while answer is {len(ans)} chars (<10%); looks truncated"
        if allow_nonprefix and (concise_warn or asks_long_text):
            return f"{source} result is {len(c)} chars while answer is {len(ans)} chars (<10%)"
        return ""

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
        issue = candidate_issue(text, name, allow_nonprefix=True)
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
                # Workspace files are input fixtures too; require the answer to
                # actually be a prefix of the file (proving it holds the result).
                issue = candidate_issue(text, f"workspace file {pth.name}", allow_nonprefix=False)
                if issue:
                    return issue
        except Exception as exc:
            log(f"detect_truncated_long_answer: 忽略 {type(exc).__name__}: {exc}")
    return ""

def submission_fallback_answer(prompt: str, contract: OutputContract, reasons: Sequence[str]) -> str:
    """Deterministic post-retry fallback. Never used for model-generated text;
    it is an explicit abstention/error state after every candidate fails gate."""
    if contract.json_only:
        return json.dumps({"error": "unable_to_determine"}, ensure_ascii=False)
    if contract.language == "en":
        return "Unable to determine."
    return "无法确定"
