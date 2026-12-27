"""Contract submodule output_contract (split from dsh.agent_contract, pure refactor)."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple

from .contract_text import (
    _SHAPE_OUTPUT_CUE_RE,
    _TRAD_TO_SIMP,
    _extract_format_shape,
    _sample_has_output_structure,
    _strip_non_instruction_segments,
    _strip_urls_and_code,
)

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

def normalize_cjk_variants(text: str) -> str:
    """Normalize common Traditional Chinese characters for lexical matching.

    This is deliberately a compact, dependency-free map used only for evidence
    overlap / field support; it never rewrites the final answer shown to users.
    """
    return str(text or "").translate(_TRAD_TO_SIMP)
