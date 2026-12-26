"""Prompt-derived output contract and conservative answer validation.

This module contains pure functions so the behaviour can be tested without
calling a model or touching the network.  The contract is derived only from the
task text (not from benchmark names or fixed question IDs) and is injected into
the system/finalizer prompts.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import settings


@dataclass
class OutputContract:
    language: str = "auto"          # zh | en | auto
    mode: str = "concise"           # concise | structured | code | json
    allow_explanation: bool = False
    numeric_only: bool = False
    json_only: bool = False
    bare_field: bool = False
    wants_source: bool = False
    target_unit: str = ""
    multi_field: bool = False
    explicit_concise: bool = False
    format_shape: str = ""          # explicit shape token such as HH:MM / YYYY-MM-DD

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# A shape token is an explicit output template whose letters are placeholders,
# not literal words (HH:MM, YYYY-MM-DD, M月D日, ...).
_FORMAT_SHAPE_TOKEN = (
    r"HH?:MM(?::SS)?"
    r"|YYYY[-/]MM[-/]DD"
    r"|YYYY年MM月DD日"
    r"|MM?月DD?日"
    r"|MM?/DD?"
)
_FORMAT_SHAPE_RE = re.compile(
    rf"(?<![A-Za-z0-9])({_FORMAT_SHAPE_TOKEN})(?![A-Za-z0-9])",
    re.I,
)
_SHAPE_OUTPUT_CUE_RE = re.compile(
    r"(?:(?:只|仅|请|直接)\s*(?:输出|返回|回复|给出|填写)[^。！？!?\n]{0,40}"
    r"|(?:only\s+)?(?:output|return|reply\s+with|respond\s+with|give)\b[^.!?\n]{0,40})"
    rf"(?:{_FORMAT_SHAPE_TOKEN})",
    re.I,
)

_NUMERIC_CORE = r"[+-]?(?:\d+(?:[,_]\d+)*(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"
_NUMERIC_FRACTION = r"[+-]?\d+(?:\.\d+)?\s*/\s*[+-]?\d+(?:\.\d+)?"
_NUMERIC_TIME = r"(?:[01]?\d|2[0-3])\s*[:：]\s*[0-5]\d(?:\s*[:：]\s*[0-5]\d)?"
_NUMERIC_DATE = (
    r"(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}"
    r"|(?:\d{4}年)?\d{1,2}月\d{1,2}日"
    r"|\d{1,2}/\d{1,2})"
)
_NUMERIC_UNITS = (
    r"%|％|‰|℃|°C|°F|°|"
    r"km|m|cm|mm|nm|mi|ft|in|kg|g|mg|t|lb|oz|"
    r"ms|s|min|h|hr|days?|d|"
    r"mL|ml|L|cm2|cm3|m2|m3|"
    r"GHz|MHz|kHz|Hz|TB|GB|MB|KB|B|Gbps|Mbps|kbps|bps|"
    r"MW|kW|W|kWh|Wh|mV|V|mA|A|MPa|kPa|Pa|kJ|J|kcal|cal|kN|N|mol|"
    r"px|dpi|rpm|dB|"
    r"人民币|万元|亿元|千元|美元|万美元|港元|欧元|日元|英镑|元|"
    r"个月|小时|分钟|毫秒|公里|千米|厘米|毫米|千克|公斤|毫克|毫升|"
    r"年|月|周|天|日|秒|米|吨|克|升|个|次|人|名|份|项|条|件|台|辆|层|岁|度|分|点|时"
)
_NUMERIC_LIKE_RE = re.compile(
    rf"(?:{_NUMERIC_CORE}|{_NUMERIC_FRACTION}|{_NUMERIC_TIME}|{_NUMERIC_DATE})"
    rf"(?:\s*(?:{_NUMERIC_UNITS}))?"
)
_CURRENCY_PREFIX_RE = re.compile(rf"[¥￥$€£]\s*(?:{_NUMERIC_CORE})")


def is_numeric_like(text: str) -> bool:
    """True for a single numeric-like written value (not prose).

    Shared by output-contract validation and contract formatting: besides plain
    numbers this accepts thousands separators/underscores, signs, decimals,
    percentages, fractions, clock times (ASCII or full-width colon), dates and
    a common unit/currency suffix or prefix.  It intentionally rejects values
    embedded in explanatory text.
    """
    s = str(text or "").strip()
    if not s:
        return False
    if _CURRENCY_PREFIX_RE.fullmatch(s):
        return True
    return bool(_NUMERIC_LIKE_RE.fullmatch(s))


_ARROW_SEP_RE = re.compile(r"→|⇒|->|=>")
_ARROW_PAIR_RE = re.compile(r"^\s*[^→>]{0,60}?(?:→|⇒|->|=>)\s*(.+)$")
_ARROW_FORMAT_HINT_RE = re.compile(
    r"(?:输出格式|格式为|格式是|中间用.{0,12}(?:箭头|→|->|⇒).{0,12}连接|"
    r"用.{0,12}(?:箭头|→|->|⇒).{0,12}(?:连接|分隔|隔开)|"
    r"output format|separat\w*.{0,24}(?:arrow|→|->)|arrow.{0,24}separat)",
    re.I,
)


def prompt_requires_arrow_output(prompt: str) -> bool:
    """True when the task explicitly asks for an arrow-separated output format."""
    p = str(prompt or "")
    if not _ARROW_SEP_RE.search(p):
        return False
    return bool(_ARROW_FORMAT_HINT_RE.search(p))


def is_arrow_numeric_like(text: str) -> bool:
    """True for a single-line arrow chain whose every segment is numeric-like."""
    raw = str(text or "").strip()
    if not raw or "\n" in raw or "\r" in raw:
        return False
    parts = [p.strip() for p in _ARROW_SEP_RE.split(raw)]
    if len(parts) < 2:
        return False
    return all(part and is_numeric_like(part) for part in parts)


def normalize_arrow_numeric_answer(
    text: str,
    contract: Optional[OutputContract] = None,
    prompt: str = "",
) -> Tuple[str, bool]:
    """Normalize an arrow-style numeric candidate to its right-most numeric part.

    Only applies to ``numeric_only`` contracts and single-line candidates of
    the form ``<prefix><arrow><value>`` (multiple arrows take the last part).
    The right side must pass ``is_numeric_like``; arbitrary prose like ``a→b``
    is returned unchanged.  When the prompt explicitly requires an
    arrow-separated output format (e.g. "原值→更正后数值") and the whole chain
    is numeric-like, the candidate is preserved unchanged.
    """
    raw = str(text or "").strip()
    if contract is None or not contract.numeric_only:
        return text, False
    if not raw or "\n" in raw or "\r" in raw:
        return text, False
    if prompt_requires_arrow_output(prompt) and is_arrow_numeric_like(raw):
        return text, False
    match = _ARROW_PAIR_RE.match(raw)
    if not match:
        return text, False
    right = match.group(1).strip()
    parts = [p.strip() for p in _ARROW_SEP_RE.split(right)]
    candidate = parts[-1] if parts else ""
    if candidate and is_numeric_like(candidate) and candidate != raw:
        return candidate, True
    return text, False


def _extract_format_shape(prompt: str) -> str:
    m = _FORMAT_SHAPE_RE.search(str(prompt or ""))
    return m.group(1) if m else ""


def _strip_urls_and_code(text: str) -> str:
    """Strip URLs and fenced/inline code before counting question marks."""
    s = str(text or "")
    s = re.sub(r"```.*?```", " ", s, flags=re.S)
    s = re.sub(r"~~~.*?~~~", " ", s, flags=re.S)
    s = re.sub(r"`[^`\n]{0,300}`", " ", s)
    s = re.sub(r"https?://[^\s<>\"'，。；;！!？）)】\]]+", " ", s, flags=re.I)
    return s


def _strip_non_instruction_segments(text: str) -> str:
    """Strip URLs, quoted examples, parenthetical notes and code blocks.

    Numeric-format instructions such as "只输出数字" must be detected from the
    actual instruction, not from a quoted word+digits example inside the task
    statement (or from URL fragments / parenthetical remarks).
    """
    s = _strip_urls_and_code(text)
    s = re.sub(r"“[^”\n]{0,300}”|「[^」\n]{0,300}」|『[^』\n]{0,300}』|‘[^’\n]{0,300}’", " ", s)
    s = re.sub(r'"[^"\n]{0,300}"', " ", s)
    s = re.sub(r"（[^）\n]{0,300}）|\([^)\n]{0,300}\)", " ", s)
    return s


def _sample_has_output_structure(sample: str) -> bool:
    """True when an '例如“...”' sample looks like an output template."""
    s = str(sample or "").strip().strip("`\"'“”「」『』 ")
    if not s or len(s) > 100:
        return False
    if re.search(r"https?://|www\.", s, re.I):
        return False
    if re.search(r"[。！？\n]", s):
        return False
    if is_numeric_like(s):
        return True
    return bool(re.search(
        r"[;；,，|/、]|[①②③④⑤⑥⑦⑧⑨⑩]|[Xx]{2,}|…|\.\.\.|<[^>]{1,30}>|\{[^}]{1,30}\}",
        s,
    ))


def derive_output_contract(prompt: str) -> OutputContract:
    """Infer an output contract from the user's task text.

    The rules are intentionally generic: explicit wording wins; otherwise
    question-like requests default to concise answers while report/code/JSON
    requests keep their natural structure and allow explanations.
    """
    p = str(prompt or "").strip()
    question_source = _strip_urls_and_code(p)
    zh_chars = len(re.findall(r"[\u4e00-\u9fff]", p))
    en_words = len(re.findall(r"\b[A-Za-z]{2,}\b", p))
    if zh_chars >= 4 and zh_chars >= en_words:
        language = "zh"
    elif en_words > zh_chars and en_words >= 3:
        language = "en"
    else:
        language = "auto"

    numeric_source = _strip_non_instruction_segments(p)
    format_shape = _extract_format_shape(p)
    numeric_only = bool(re.search(
        r"(?:只|仅|请)\s*(?:输出|返回|回复|给出|填写).{0,4}(?:数字|数值|整数|小数)"
        r"|(?:只|仅)(?:要|给|填)(?:数字|数值)"
        r"|only\s+(?:return|output|give|respond with)?\s*(?:the\s*)?"
        r"(?:number|numeric value|digits?|integer)"
        r"|\b(?:output|answer|return|respond(?:\s+with)?|reply(?:\s+with)?)\s+only\s+"
        r"(?:the\s*)?(?:number|numeric value|digits?|integer)\b",
        numeric_source, re.I,
    ))
    # An explicit request to output a non-numeric object (password, string,
    # name, word...) overrides a coincidental match on words like "数字".
    if numeric_only and re.search(
        r"(?:只|仅|请)\s*(?:输出|返回|回复|给出|填写)[^。.!！\n]{0,8}?"
        r"(?:密码|口令|字符串|名称|名字|单词|文本|标题|书名|网址|链接|文件名|代码|json)"
        r"(?=$|[\s。.!！；;，,])",
        numeric_source, re.I,
    ):
        numeric_only = False
    json_only = bool(re.search(
        r"(?:只|仅)?(?:输出|返回|以|用).{0,10}json|json\s*(?:格式|only)"
        r"|(?:valid|strict)\s+json|output only json",
        p, re.I,
    ))
    # A requested shape token (HH:MM / YYYY-MM-DD / M月D日) is a value format,
    # not ordinary prose: make it an accepted numeric-like shape in the contract.
    if format_shape and not json_only and _SHAPE_OUTPUT_CUE_RE.search(p):
        numeric_only = True
    code_mode = bool(re.search(
        r"(?:编写|实现|写出|完成|修复|调试|修改|优化|补全|重构).{0,16}(?:程序|代码|函数|脚本|算法|类|模块|方法|接口)"
        r"|写(?:一个|个)?[^。\n]{0,16}(?:程序|代码|函数|脚本|算法|类|模块)"
        r"|(?:write|implement|fix|debug|complete|refactor|optimize).{0,24}"
        r"(?:code|program|function|script|class|module|method|api)",
        p, re.I,
    ))
    report_mode = bool(re.search(
        r"(?:写一份|撰写|起草|生成一份|输出一份).{0,12}(?:报告|分析|方案|总结|文章|说明|计划)"
        r"|(?:分析|解释|论述|说明|总结|比较|评价|介绍).{0,24}"
        r"(?:原因|影响|优缺点|异同|区别|步骤|过程|机制|原理|趋势)"
        r"|(?:write|draft|produce|provide).{0,18}"
        r"(?:report|analysis|plan|summary|essay|explanation)",
        p, re.I,
    ))
    explicit_only_concise = bool(re.search(
        r"只(?:要|需|请)?(?:输出|返回|给出|回复|写|填)"
        r"|仅(?:输出|返回|给出|需)"
        r"|不要(?:解释|说明|分析|过程|多余)"
        r"|无需(?:解释|说明)"
        r"|直接(?:给出|输出|回答)(?:答案|结果)?"
        r"|一句话(?:回答|概括)?"
        r"|答案只要"
        r"|only\s+(?:output|return|give|respond with|answer)\b"
        r"|\b(?:output|answer|respond|reply|return)\s+(?:only|exactly)\b"
        r"|\brespond\s+with\s+(?:only|exactly)\b"
        r"|no\s+explanation|do not explain|just\s+(?:the\s+)?answer|answer only",
        p, re.I,
    ))
    # Imperative output requests without the word “只” (e.g. “请输出它”,
    # “输出这枚口令”, “并输出形如 FLAG-XXXXXXXX 的口令”, “还原成 FLAG 输出（大写）”
    # must still be concise.  Requests whose object is a report/analysis/code
    # are excluded and stay structured.
    imperative_output_cue = False
    for _m in re.finditer(
        r"(?:请|帮我|麻烦|并|然后|再|最后|直接)?\s*(?:输出|给出|返回|回复)"
        r"([^。！？!?；;\n]{0,100})",
        p,
    ):
        obj = _m.group(1).strip(" \t，,：:")
        if not obj:
            continue
        if re.search(
            r"报告|分析|方案|总结|文章|说明|计划|步骤|过程|原因|解释|论述|评价|"
            r"比较|代码|程序|函数|脚本|思路|建议|优缺点|区别|文件|目录|路径",
            obj,
        ):
            continue
        imperative_output_cue = True
        break
    trailing_output_cue = bool(re.search(
        r"(?:还原|解出|提取|恢复|转换|转成|整理)[^。！？!?\n]{0,80}输出"
        r"(?:\s*[（(][^）)\n]{0,30}[）)])?\s*(?:[。.!！]|$)",
        p,
    ))
    format_cue = bool(re.search(
        r"按(?:照)?\s*[“\"「『][^”\"」』\n]{1,100}[”\"」』]\s*(?:的)?格式"
        r"|格式(?:为|是|应为|须为|必须为)\s*[：:]?\s*"
        r"(?:[“\"「『][^”\"」』\n]{1,100}[”\"」』]|[A-Za-z0-9;；,，|/①-⑩Xx.\-…<>{}\[\]]{2,100})"
        r"|以\s*[“\"「『][^”\"」』\n]{1,20}[”\"」』]\s*(?:分隔|隔开|分开|连接|拼接)"
        r"|用\s*[“\"「『][^”\"」』\n]{1,20}[”\"」』]\s*(?:分隔|隔开|分开|连接|拼接)"
        r"|输出\s*[“\"「『][^”\"」』\n]{1,100}[”\"」』]",
        p, re.I,
    ))
    example_cue = False
    for _m in re.finditer(
        r"(?:例如|比如|譬如|e\.g\.?|for\s+example)\s*[：:,，]?\s*"
        r"[“\"「『]([^”\"」』\n]{1,100})[”\"」』]",
        p, re.I,
    ):
        if _sample_has_output_structure(_m.group(1)):
            example_cue = True
            break
    placeholder_cue = bool(re.search(
        r"(?<![A-Za-z0-9-])[A-Za-z]{2,}(?:-[A-Za-z0-9]+)*-[Xx]{2,}(?:-[A-Za-z0-9]+)*(?![A-Za-z0-9-])"
        r"|[①②③④⑤⑥⑦⑧⑨⑩]\s*[;；,，|/]\s*[①②③④⑤⑥⑦⑧⑨⑩]",
        p,
    ))
    explicit_concise = explicit_only_concise or (
        not code_mode
        and not report_mode
        and (
            imperative_output_cue
            or trailing_output_cue
            or format_cue
            or example_cue
            or placeholder_cue
        )
    )
    explain_requested = bool(re.search(
        r"解释|说明|分析|写一份|报告|详细|步骤|论述|explain|analysis|report|detail",
        p, re.I,
    ))
    has_question_cue = bool(re.search(
        r"[?？]|什么|谁|哪|多少|何时|几|怎么|如何|是否|吗|为什么|"
        r"which|who|what|when|where|how\b",
        question_source, re.I,
    ))
    has_request_cue = bool(re.search(
        r"(?:请|帮我|麻烦|需要|想要).{0,10}(?:查|找|统计|列出|给出|告诉|写|计算|分析|回答|确定|识别|判断|说明|介绍|比较|选择)"
        r"|^(?:查询|查找|检索|搜索|统计|列出|给出|告诉|计算|求|判断|确定|识别|说明|写出|简述|介绍|比较|选择)",
        p, re.I,
    ))
    # A bare declarative claim/statement ("X did Y in 2017.") with no explicit
    # request is usually a verification/identification task.  Treating it as a
    # 1-field concise question makes valid evidence-backed explanations fail the
    # concise gate; allow a structured answer instead.
    declarative_claim = bool(
        language == "zh"
        and not explicit_concise
        and not json_only
        and not code_mode
        and not report_mode
        and not has_question_cue
        and not has_request_cue
        and 8 <= len(p) <= 320
        and re.search(r"[。.!！]\s*$", p)
        and zh_chars >= 8
    )

    if json_only:
        mode = "json"
        allow_explanation = False
    elif code_mode:
        mode = "code"
        allow_explanation = explain_requested and not explicit_concise
    elif report_mode:
        mode = "structured"
        allow_explanation = True
    elif declarative_claim:
        mode = "structured"
        allow_explanation = True
    elif explicit_concise:
        mode = "concise"
        allow_explanation = False
    elif re.search(r"[?？]|什么|谁|哪|多少|何时|吗|which|who|what|when|where|how\s+many", question_source, re.I) and len(p) <= 800:
        mode = "concise"
        allow_explanation = False
    elif (
        len(p) <= 220
        and not re.search(
            r"写一份|撰写|报告|分析|解释|说明|总结|步骤|方案|计划|论述|介绍"
            r"|write|report|explain|analy|summar|steps|plan|describe|essay",
            p, re.I,
        )
    ):
        # Short factual noun-phrase questions (e.g. "...的学历") are concise.
        mode = "concise"
        allow_explanation = False
    else:
        mode = "structured"
        allow_explanation = True

    if explicit_concise and mode in ("concise", "json"):
        allow_explanation = False
    elif explicit_concise and mode == "structured":
        allow_explanation = False

    # A URL path such as /category/ is not a request to output only a field.
    bare_field_source = re.sub(r"https?://\S+", " ", p, flags=re.I)
    bare_field = bool(re.search(r"领域|学科|field|domain|category", bare_field_source, re.I))
    wants_source = bool(re.search(r"链接|网址|url|source|来源|出处", p, re.I))

    target_unit = ""
    for unit_pat in (
        r"多少美元|美元", r"多少港元|港元", r"多少人民币|人民币",
        r"多少欧元|欧元", r"多少日元|日元",
    ):
        m = re.search(unit_pat, p)
        if m:
            target_unit = m.group(0).replace("多少", "")
            break

    enumerates_inputs = bool(re.search(
        r"分别.{0,60}?(?:平均|总和|合计|一共|总共|共计|之和|总数|总价|总额)",
        question_source,
    ))
    asks_for_fields = has_question_cue or has_request_cue
    qmark_count = len(re.findall(r"[?？]", question_source))
    distributive_field_request = False
    for m in re.finditer(r"分别|各自|依次", question_source):
        suffix = question_source[m.end():m.end() + 12]
        # "分别满足/分别符合..." describes constraints on inputs/entities,
        # not a request for two output fields.
        if re.match(r"\s*(?:满足|符合|达到|遵守|适应|对应|具有|采用|使用)", suffix):
            continue
        prefix = question_source[max(0, m.start() - 60):m.start()]
        after = question_source[m.end():m.end() + 90]
        has_linked_targets = bool(re.search(
            r"(?:和|及|以及|与|、)[^。；;!?？\n]{0,60}$", prefix,
        ))
        has_requested_targets = bool(re.search(
            r"^[^。；;!?？\n]{0,24}"
            r"(?:计算|求|列出|给出|说明|回答|输出|比较|描述|写出|算出|告诉|统计)"
            r"[^。；;!?？\n]{0,50}(?:和|及|以及|与|、)",
            after,
        ))
        has_other_pair = bool(re.search(
            r"(?:另一|第二|another|the other|the second)[^。；;!?？\n]{0,80}$",
            prefix, re.I,
        ))
        if has_linked_targets or has_requested_targets or has_other_pair:
            distributive_field_request = True
            break
    multi_field = bool(
        qmark_count >= 2
        or (
            asks_for_fields
            and not enumerates_inputs
            and not declarative_claim
            and (
                distributive_field_request
                or re.search(r"(?:哪几|哪些).{0,24}(?:以及|和)", question_source)
            )
        )
    )

    return OutputContract(
        language=language,
        mode=mode,
        allow_explanation=allow_explanation,
        numeric_only=numeric_only,
        json_only=json_only,
        bare_field=bare_field,
        wants_source=wants_source,
        target_unit=target_unit,
        multi_field=multi_field,
        explicit_concise=explicit_concise,
        format_shape=format_shape,
    )


def contract_needs_model(
    prompt: str,
    contract: Optional[OutputContract] = None,
) -> Tuple[bool, List[str]]:
    """Return whether the fallback contract is ambiguous enough to ask the model.

    Most tasks are unambiguous after the deterministic contract derivation, so
    they must not spend a model round-trip before research starts.  Only
    explicit format/multi-field ambiguity signals or conflicting fallback
    fields trigger the short CONTRACT_PROMPT turn.
    """
    p = str(prompt or "")
    c = contract or derive_output_contract(p)
    instruction_text = _strip_urls_and_code(p)
    signals: List[str] = []

    if re.search(
        r"(?<![A-Za-z0-9_./])json(?![A-Za-z0-9_./])"
        r"|json\s*(?:格式|对象|数组|输出)"
        r"|\bin\s+json\b|format\s*[:：]\s*json\b",
        instruction_text, re.I,
    ):
        signals.append("json_format")
    if re.search(
        r"分别|各自|依次"
        r"|\bfield\s+names?\b|\b(?:key|column)\s+names?\b"
        r"|\brespond\s+with\s+(?:the\s+)?(?:following\s+)?fields?\b"
        r"|\breturn\s+(?:all\s+)?(?:the\s+)?fields?\b",
        instruction_text, re.I,
    ):
        signals.append("multi_field_distribution")
    # A shape token (HH:MM / YYYY-MM-DD) or a pure numeric-only single value
    # already tells the fallback all it needs; only unresolved format prose or
    # multi-field templates need the model.  Explicit English cues ("exactly",
    # "format:") still win because they usually introduce a concrete shape.
    format_resolved = bool(c.format_shape or (c.numeric_only and c.mode == "concise"))
    strong_format_cue = re.search(r"\bexactly\b|\bformat\s*[:：]", instruction_text, re.I)
    if ((not format_resolved) or bool(strong_format_cue)) and re.search(
        r"格式|format|模板|template|形如|按.{0,12}样式|"
        r"\bexactly\b|\bformat\s*[:：]",
        instruction_text, re.I,
    ):
        signals.append("format_template")
    # Bilingual "only output / answer only": like the Chinese form, only let
    # it trigger when the requested object is semantic/structured or when the
    # fallback is not already a single-value concise contract.
    only_output_match = re.search(
        r"(?:只|仅)\s*(?:输出|给出|回复)\s*([^。！？!?\n]{0,80})"
        r"|\b(?:output|answer|return|respond(?:\s+with)?|reply(?:\s+with)?)\s+only\s+([^.!?\n]{0,80})"
        r"|\bonly\s+(?:output|answer|return|respond\s+with|reply\s+with)\s+([^.!?\n]{0,80})",
        instruction_text, re.I,
    )
    if only_output_match and not c.numeric_only:
        only_object = next((g for g in only_output_match.groups() if g), "")
        semantic_object = re.search(
            r"整理|总结|结论|分析|解释|说明|步骤|过程|比较|列出|报告|方案|"
            r"理由|原因|建议|观点|概述|摘要|评价|论证|描述|"
            r"summar|conclusion|analysis|analy[sz]e|explain|explanation|steps?|process|compar|"
            r"report|plan|reason|justif|suggest|recommend|opinion|overview|abstract|evaluat|describ",
            only_object, re.I,
        )
        single_value_concise = bool(
            c.mode == "concise"
            and c.explicit_concise
            and not c.multi_field
            and not c.json_only
        )
        if semantic_object or not single_value_concise:
            signals.append("only_output_ambiguous")

    if c.numeric_only and (c.json_only or c.multi_field):
        signals.append("mode_conflict_numeric")
    if c.json_only and c.mode != "json":
        signals.append("mode_conflict_json")
    if c.mode == "json" and c.numeric_only:
        signals.append("mode_conflict_json_numeric")
    if c.mode == "code" and c.explicit_concise and c.allow_explanation:
        signals.append("mode_conflict_code_explanation")

    signals = list(dict.fromkeys(signals))
    return bool(signals), signals


def split_requested_fields(prompt: str) -> List[str]:
    """Split a task into short requested clauses/fields for a final checklist."""
    p = str(prompt or "").strip()
    if not p:
        return []
    # Ignore question marks inside URLs/code snippets; split only on the real
    # task clauses.
    source = _strip_urls_and_code(p)
    # Split on question marks and newlines; semicolons inside an instruction
    # are usually formatting requirements, so keep them inside the clause.
    raw = re.split(r"[?？]\s*|\n+", source)
    fields: List[str] = []
    for part in raw:
        part = part.strip(" \t，,。.;；")
        if not part:
            continue
        # Drop a pure output-format instruction from the checklist.
        if re.fullmatch(
            r"(?:只|仅|请)?(?:输出|返回|给出|回复|写|填).{0,40}",
            part,
        ):
            continue
        fields.append(part[:160])
    if not fields:
        fields = [p[:160]]
    return fields[:6]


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


_TRAD_SIMP_PAIRS = """
環环 護护 態态 區区 國国 際际 學学 術术 會会 議议 報报 導导 資资 訊讯 網网 頁页
圖图 書书 記记 錄录 評评 論论 壇坛 問问 題题 讚赞 贊赞 數数 據据 統统 計计 電电
視视 頻频 廣广 播播 節节 劇剧 娛娱 樂乐 藝艺 歷历 軍军 財财 經经 濟济 證证 醫医
療疗 藥药 體体 運运 動动 賽赛 獎奖 項项 選选 舉举 黨党 領领 與与 為为 這这 個个
們们 來来 時时 間间 後后 裡里 說说 對对 於于 過过 還还 進进 讓让 給给 從从 沒没
請请 謝谢 嗎吗 麼么 樣样 種种 開开 關关 門门 車车 馬马 鳥鸟 魚鱼 龍龙 風风 雲云
話话 語语 讀读 寫写 聽听 見见 覺觉 買买 賣卖 錢钱 價价 質质 長长 張张 強强 發发
現现 實实 設设 計计 劃划 決决 義义 務务 員员 機机 構构 權权 責责 備备 註注 冊册
額额 碼码 編编 號号 線线 標标 簽签 約约 絡络 連连 結结 傳传 輸输 載载 儲储 檔档
庫库 軟软 應应 戶户 帳账 驗验 刪删 復复 複复 雜杂 雙双 單单 邊边 遠远 臺台 灣湾
華华 僑侨 鄉乡 鎮镇 縣县 樓楼 層层 棟栋 橋桥 陽阳 陰阴 島岛 嶼屿 濱滨 觀观 遊游
覽览 勝胜 創创 產产 業业 農农 漁渔 礦矿 貿贸 銀银 債债 匯汇 漲涨 營营 潤润 虧亏
損损 淨净 負负 審审 稅税 佈布 聞闻 訪访 談谈 簡简 絲丝 蹤踪 專专 綜综 紅红 達达
親亲 執执 幣币 贈赠 辦办 週周 歲岁 級级 處处 當当 裏里 幾几 顯显 點点 賞赏 轉转
認认 腦脑 瀏浏 覽览 專专 頁页 館馆 報报 導导 標标 題题 圖图 檔档 數数 據据 庫库
"""
_TRAD_TO_SIMP = str.maketrans({
    pair[0]: pair[1]
    for pair in _TRAD_SIMP_PAIRS.split()
    if len(pair) == 2 and pair[0] != pair[1]
})


def normalize_cjk_variants(text: str) -> str:
    """Normalize common Traditional Chinese characters for lexical matching.

    This is deliberately a compact, dependency-free map used only for evidence
    overlap / field support; it never rewrites the final answer shown to users.
    """
    return str(text or "").translate(_TRAD_TO_SIMP)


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


_CONFLICT_RE = re.compile(
    r"说法不一|存在争议|互相矛盾|相互矛盾|数据不一致|conflicting (?:sources|reports|data)"
    r"|sources? disagree|contradict(?:s|ory|ed)?\b",
    re.I,
)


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
        reasons.append("no_verified_tool_round")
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


def answer_looks_like_process(text: str) -> bool:
    t = str(text or "").strip()
    if not t:
        return False
    if len(t) <= 160 and _PROCESS_RE.search(t):
        return True
    if len(t) <= 120 and _PROCESS_HINT_RE.search(t) and not re.search(r"[=：:]\s*\S+", t):
        return True
    return False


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