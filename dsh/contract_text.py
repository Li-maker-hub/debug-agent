"""Contract submodule contract_text (split from dsh.agent_contract, pure refactor)."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, List, Optional, Tuple

if TYPE_CHECKING:
    from .output_contract import OutputContract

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
