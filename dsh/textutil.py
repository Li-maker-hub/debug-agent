"""Text, URL and fetch-receipt helpers."""

from __future__ import annotations

import html as html_lib
import re
from typing import Any, Dict, List
from urllib.parse import parse_qs, quote, urlparse, urlunparse

STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "were", "was", "are",
    "which", "what", "who", "whom", "whose", "where", "when", "why", "how",
    "did", "does", "has", "have", "had", "into", "than", "then", "their",
    "there", "they", "them", "these", "those", "over", "under", "between",
    "among", "during", "after", "before", "about", "also", "only", "more",
    "most", "less", "least", "list", "name", "give", "please", "according",
    "based", "data", "using", "use", "all", "any", "each", "per", "not",
    "can", "could", "would", "should", "will", "shall", "may", "might",
}


def clean_inline(text: str) -> str:
    text = html_lib.unescape(text or "")
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def content_tokens(text: str) -> set:
    tokens = re.findall(r"[A-Za-z0-9\u4e00-\u9fff]+", (text or "").lower())
    out = set()
    for tok in tokens:
        if len(tok) <= 1:
            continue
        if tok in STOPWORDS:
            continue
        out.add(tok)
    return out


def relevance_score(query: str, title: str, snippet: str) -> int:
    qt = content_tokens(query)
    if not qt:
        return 0
    text = f"{title} {snippet}".lower()
    tt = content_tokens(text)
    overlap = len(qt & tt)
    # exact phrase bonus
    phrase = re.sub(r"\s+", " ", query.strip().strip('"').lower())
    if len(phrase) >= 8 and phrase in re.sub(r"\s+", " ", text):
        overlap += 3
    return overlap


def canonical_url(url: str) -> str:
    try:
        url = html_lib.unescape((url or "").strip())
        if url.startswith("//"):
            url = "https:" + url
        p = urlparse(url)
        if not p.scheme or not p.netloc:
            return ""
        # Drop common tracking params / fragments.
        q = parse_qs(p.query, keep_blank_values=False)
        bad = {
            "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
            "gclid", "fbclid", "spm", "from", "fr", "ref", "ref_src", "scene",
        }
        kept = [(k, v) for k, v in q.items() if k.lower() not in bad]
        query = "&".join(f"{quote(k)}={quote(v[0])}" for k, v in sorted(kept))
        path = p.path or "/"
        return urlunparse((p.scheme.lower(), p.netloc.lower(), path, "", query, ""))
    except Exception:
        return ""

_URL_TEXT_RE = re.compile(r"https?://[^\s<>\"'\)\]（），。；！？]+")


def _url_seen_key(url: str) -> str:
    """Canonical key used to check whether a URL was printed in earlier tool output."""
    raw = str(url or "").strip().rstrip(".,;:")
    try:
        p = urlparse(raw)
        if not p.scheme or not p.netloc:
            return raw.lower()
        path = p.path.rstrip("/") or ""
        query = ("?" + p.query) if p.query else ""
        return f"{p.scheme.lower()}://{p.netloc.lower()}{path}{query}"
    except Exception:
        return raw.lower()


def _extract_urls_from_text(text: str) -> List[str]:
    urls: List[str] = []
    for m in _URL_TEXT_RE.finditer(str(text or "")):
        u = m.group(0).rstrip(".,;:")
        if len(u) > 11:
            urls.append(u)
    return urls


def _parse_fetch_receipt(part: str, requested_url: str = "") -> Dict[str, Any]:
    """Summarize one web_fetch part (success header or FETCH FAILED/BLOCKED/SKIPPED/HTTP N)."""
    text = str(part or "")
    url = str(requested_url or "").strip()
    status: Any = "ERR"
    m_err = re.match(r"HTTP\s+(\d{3})\s+for\s+(\S+)", text)
    m_hdr = re.search(r"(?m)^HTTP:\s*(\d{3})\b", text)
    m_url = re.search(r"(?m)^URL:\s*(\S+)", text)
    if m_err:
        status = int(m_err.group(1))
        url = m_err.group(2) or url
    elif m_hdr:
        status = int(m_hdr.group(1))
        if m_url and m_url.group(1):
            url = m_url.group(1)
    elif text.startswith("FETCH FAILED"):
        status = "ERR"
    elif text.startswith("FETCH BLOCKED"):
        status = "BLOCKED"
    elif text.startswith("FETCH SKIPPED"):
        status = "SKIPPED"
    elif text.startswith("ERROR:"):
        status = "ERR"
    ok = isinstance(status, int) and 200 <= status < 400
    saved_m = re.search(r"(?m)^Saved:\s*(\S+)", text)
    title_m = re.search(r"(?m)^Title:\s*(.+)$", text)
    return {
        "url": url,
        "status": status,
        "ok": ok,
        "saved": saved_m.group(1) if saved_m else "",
        "title": clean_inline(title_m.group(1))[:90] if title_m else "",
    }


def _is_pagination_link(url: str, text: str = "") -> bool:
    """Heuristic for next/previous/numbered pagination links."""
    u = str(url or "").lower()
    t = str(text or "").strip().lower()
    if re.search(
        r"[?&](?:page|p|pn|pageno|pagenum|pageindex|page_no|start|offset|from|next|prev|previous|curpage|currentpage)=",
        u,
    ):
        return True
    if re.search(r"/(?:page|pages|p|index|list|archive|news|notice|announcements?)[/_-]?\d+(?:/|$|\.)", u):
        return True
    if re.search(r"(?:下一页|下页|后一页|上一页|上页|尾页|末页|next(?:\s*page)?|previous(?:\s*page)?|older|newer|»|›|>>|&raquo;)", t):
        return True
    return t in {"下页", "下一页", "next", "next page", "›", "»", ">"}
