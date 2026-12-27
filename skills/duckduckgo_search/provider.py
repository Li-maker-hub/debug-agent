"""DuckDuckGo HTML search provider plugin (keyless)."""
from __future__ import annotations

import re
import threading
import time
from typing import Dict, List
from urllib.parse import parse_qs, unquote, urlparse

import requests
from bs4 import BeautifulSoup

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
ENDPOINT = "https://html.duckduckgo.com/html/"
MIN_INTERVAL_S = 1.2
_THROTTLE_LOCK = threading.Lock()
_LAST_REQUEST_AT = 0.0


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _throttle() -> None:
    global _LAST_REQUEST_AT
    with _THROTTLE_LOCK:
        wait = MIN_INTERVAL_S - (time.time() - _LAST_REQUEST_AT)
        if wait > 0:
            time.sleep(min(wait, MIN_INTERVAL_S))
        _LAST_REQUEST_AT = time.time()


def _unwrap_url(href: str) -> str:
    raw = str(href or "").strip()
    if not raw:
        return ""
    if raw.startswith("//"):
        raw = "https:" + raw
    try:
        parsed = urlparse(raw)
        if "duckduckgo.com" in parsed.netloc.lower() and parsed.path.startswith("/l/"):
            qs = parse_qs(parsed.query)
            target = (qs.get("uddg") or [""])[0]
            if target:
                return unquote(target)
        if raw.startswith("/l/?") or raw.startswith("/l/?"):
            qs = parse_qs(parsed.query)
            target = (qs.get("uddg") or [""])[0]
            if target:
                return unquote(target)
    except Exception:
        pass
    return raw


def search(
    query: str,
    max_results: int = 8,
    timeout: float = 8.0,
    session: requests.Session | None = None,
) -> List[Dict[str, str]]:
    """Parse DuckDuckGo HTML results into url/title/snippet/source dicts."""
    if not str(query or "").strip():
        return []
    _throttle()
    sess = session or requests.Session()
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Referer": "https://html.duckduckgo.com/",
    }
    try:
        r = sess.post(
            ENDPOINT,
            data={"q": query},
            headers=headers,
            timeout=(2.5, min(6.0, max(3.0, float(timeout)))),
        )
        if r.status_code != 200 or not r.text:
            return []
    except Exception:
        return []

    try:
        soup = BeautifulSoup(r.text, "html.parser")
    except Exception:
        return []

    out: List[Dict[str, str]] = []
    seen = set()
    for block in soup.select("div.result, div.web-result"):
        a = block.select_one("a.result__a")
        if not a:
            continue
        href = _unwrap_url(str(a.get("href") or ""))
        if not href.startswith(("http://", "https://")):
            continue
        host = urlparse(href).netloc.lower()
        if not host or host.endswith("duckduckgo.com"):
            continue
        title = _clean(a.get_text(" ", strip=True))
        if not title:
            continue
        snippet_tag = block.select_one(".result__snippet")
        snippet = _clean(snippet_tag.get_text(" ", strip=True) if snippet_tag else "")
        if not snippet:
            body = block.select_one(".result__body")
            snippet = _clean((body or block).get_text(" ", strip=True))[:420]
        key = href.split("#", 1)[0].rstrip("/").lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "url": href,
            "title": title[:240],
            "snippet": snippet[:420],
            "source": "duckduckgo",
        })
        if len(out) >= max(1, int(max_results)):
            break
    return out