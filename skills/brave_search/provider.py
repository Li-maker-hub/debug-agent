"""Brave Search API provider plugin (optional, enabled only with BRAVE_API_KEY)."""
from __future__ import annotations

import os
import re
from typing import Dict, List

import requests

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def search(query: str, max_results: int = 8, timeout: float = 8.0) -> List[Dict[str, str]]:
    key = (os.environ.get("BRAVE_API_KEY") or "").strip()
    if not key:
        return []
    try:
        r = requests.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": query, "count": max(1, min(10, int(max_results)))},
            headers={
                "X-Subscription-Token": key,
                "Accept": "application/json",
                "User-Agent": UA,
            },
            timeout=(2.5, min(7.0, max(3.0, float(timeout)))),
        )
        if r.status_code != 200:
            return []
        data = r.json()
    except Exception:
        return []
    out: List[Dict[str, str]] = []
    for item in ((data.get("web") or {}).get("results") or [])[: max(1, int(max_results))]:
        url = str(item.get("url") or "").strip()
        title = _clean(item.get("title") or "")
        if not url.startswith(("http://", "https://")) or not title:
            continue
        out.append({
            "url": url,
            "title": title[:240],
            "snippet": _clean(item.get("description") or "")[:420],
            "source": "brave",
        })
    return out