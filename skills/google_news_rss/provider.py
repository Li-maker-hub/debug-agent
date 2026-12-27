"""Google News RSS search provider plugin (keyless)."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Dict, List

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", str(text or ""))
    return re.sub(r"\s+", " ", text).strip()


def search(query: str, max_results: int = 8, timeout: float = 7.0) -> List[Dict[str, str]]:
    cjk = bool(re.search(r"[\u4e00-\u9fff]", query or ""))
    try:
        r = requests.get(
            "https://news.google.com/rss/search",
            params={
                "q": query,
                "hl": "zh-CN" if cjk else "en-US",
                "gl": "CN" if cjk else "US",
                "ceid": "CN:zh-Hans" if cjk else "US:en",
            },
            headers={"User-Agent": UA, "Accept": "application/rss+xml,application/xml,text/xml,*/*"},
            timeout=(2.5, min(6.0, max(3.0, float(timeout)))),
        )
        if r.status_code != 200 or not r.text:
            return []
        text = r.text.strip()
        if "<rss" not in text[:500] and "<?xml" not in text[:100]:
            return []
        root = ET.fromstring(text)
    except Exception:
        return []

    out: List[Dict[str, str]] = []
    seen = set()
    for item in root.findall(".//item"):
        title = _clean(item.findtext("title") or "")
        link = (item.findtext("link") or "").strip()
        desc = _clean(item.findtext("description") or "")
        if not title or not link.startswith(("http://", "https://")):
            continue
        key = link.split("#", 1)[0].rstrip("/").lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "url": link,
            "title": title[:240],
            "snippet": desc[:420],
            "source": "google_news_rss",
        })
        if len(out) >= max(1, int(max_results)):
            break
    return out