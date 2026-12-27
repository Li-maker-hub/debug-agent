"""SearXNG search provider plugin.

Scans a small list of reachable public SearXNG instances through their JSON
API and returns normalized result dicts: url/title/snippet/source.

This module is intentionally self-contained so it can be loaded dynamically by
agent.py without importing the rest of the agent.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any, Dict, List
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_INSTANCES = [
    "https://searxng.world",
    "https://searx.be",
    "https://opnxng.com",
]
INSTANCE_COOLDOWN_S = 120.0
_INSTANCE_COOLDOWN_UNTIL: Dict[str, float] = {}
_NEXT_INSTANCE_INDEX = 0


def _resolve_instances(instances: List[str] | None = None) -> List[str]:
    """Explicit arg > SEARXNG_URL env (comma separated) > default public list."""
    if instances:
        raw_list = list(instances)
    else:
        env = (os.environ.get("SEARXNG_URL") or "").strip()
        if env:
            raw_list = [x.strip() for x in env.split(",") if x.strip()]
        else:
            raw_list = list(DEFAULT_INSTANCES)
    out: List[str] = []
    for base in raw_list:
        base = str(base or "").strip().rstrip("/")
        if base and base not in out:
            out.append(base)
    return out


def _ordered_instances(instances: List[str]) -> List[str]:
    global _NEXT_INSTANCE_INDEX
    if not instances:
        return []
    now = time.time()
    alive = [b for b in instances if _INSTANCE_COOLDOWN_UNTIL.get(b, 0.0) <= now]
    pool = alive or list(instances)
    start = _NEXT_INSTANCE_INDEX % len(pool)
    _NEXT_INSTANCE_INDEX += 1
    return pool[start:] + pool[:start]

_STOP = {
    "the", "a", "an", "of", "in", "on", "at", "to", "for", "and", "or", "with",
    "by", "from", "is", "was", "are", "were", "be", "been", "that", "this",
    "his", "her", "their", "its", "as", "who", "which", "what", "when", "where",
    "site", "com", "www", "http", "https",
}
_JOB_HINT = re.compile(r"\b(job|jobs|salary|vacancy|vacancies|hiring|career|careers|employment)\b", re.I)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _tokens(query: str) -> List[str]:
    return [
        t.strip('"').strip("'").lower()
        for t in re.findall(r'"[^"]+"|\'[^\']+\'|[\w\u4e00-\u9fff]+', query)
        if t.strip('"').strip("'").lower() not in _STOP and len(t.strip('"').strip("'")) > 1
    ]


def _site_filter(query: str):
    m = re.search(r"\bsite:([^\s]+)", query, re.I)
    return m.group(1).lower().strip("/") if m else ""


def _score(query: str, title: str, snippet: str, url: str, engine: str) -> float:
    q = query.lower()
    hay = (title + " " + snippet + " " + url).lower()
    toks = _tokens(query)
    score = 0.0
    if toks:
        hit = sum(1 for t in toks if t in hay)
        score += hit / len(toks) * 4.0
    for phrase in re.findall(r'"([^"]+)"', query):
        if phrase.lower() in hay:
            score += 3.0
    if engine in ("yandex", "google", "bing", "brave", "duckduckgo"):
        score += 0.4
    elif engine == "wikipedia":
        score += 0.3
    # Job boards are a common source of noise for biographical/research queries.
    if not _JOB_HINT.search(q) and any(d in url for d in ("indeed.com", "jora.com", "glassdoor.", "reed.co.uk", "totaljobs.com", "ziprecruiter.com")):
        score -= 4.0
    return score


def _parse_html(html: str):
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for art in soup.select("article.result"):
        a = art.select_one("h3 a") or art.select_one("a.url_header")
        if not a:
            continue
        p = art.select_one("p.content")
        url = str(a.get("href") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        out.append({
            "url": url,
            "title": _clean(a.get_text(" ", strip=True))[:300],
            "snippet": _clean(p.get_text(" ", strip=True))[:500] if p else "",
            "engine": "searxng",
        })
    return out


def search(
    query: str,
    max_results: int = 8,
    timeout: float = 9.0,
    instances: List[str] | None = None,
    session: requests.Session | None = None,
) -> List[Dict[str, str]]:
    """Query public SearXNG instances and return ranked result dicts."""
    instances = _ordered_instances(_resolve_instances(instances))
    sess = session or requests.Session()
    headers = {
        "User-Agent": UA,
        "Accept": "application/json,text/html;q=0.8,*/*;q=0.5",
        "Accept-Language": "en-GB,en;q=0.9,zh-CN;q=0.6",
    }
    raw: List[Dict[str, Any]] = []
    for base in instances:
        base = base.rstrip("/")
        try:
            r = sess.get(
                f"{base}/search",
                params={"q": query, "format": "json", "safesearch": "0"},
                headers=headers,
                timeout=(3.5, max(4.0, float(timeout))),
            )
            if r.status_code != 200:
                _INSTANCE_COOLDOWN_UNTIL[base] = time.time() + INSTANCE_COOLDOWN_S
                continue
            ctype = (r.headers.get("content-type") or "").lower()
            if "json" in ctype or r.text.lstrip().startswith("{"):
                data = r.json()
                for item in data.get("results") or []:
                    url = str(item.get("url") or "").strip()
                    if not url.startswith(("http://", "https://")):
                        continue
                    raw.append({
                        "url": url,
                        "title": _clean(item.get("title") or "")[:300],
                        "snippet": _clean(item.get("content") or "")[:500],
                        "engine": str(item.get("engine") or "searxng"),
                        "published": str(item.get("publishedDate") or ""),
                    })
            else:
                raw.extend(_parse_html(r.text))
            if raw:
                _INSTANCE_COOLDOWN_UNTIL.pop(base, None)
                break
        except Exception:
            _INSTANCE_COOLDOWN_UNTIL[base] = time.time() + INSTANCE_COOLDOWN_S
            continue

    site = _site_filter(query)
    if site:
        filtered = []
        for item in raw:
            host = urlparse(item["url"]).netloc.lower()
            if host == site or host.endswith("." + site) or site in host:
                filtered.append(item)
        if filtered:
            raw = filtered

    seen = set()
    scored = []
    for item in raw:
        u = item["url"].split("#", 1)[0]
        key = u.rstrip("/").lower()
        if key in seen:
            continue
        seen.add(key)
        if item.get("published"):
            item["snippet"] = (item["snippet"] + f" [date: {item['published']}]").strip()
        item["score"] = _score(query, item.get("title", ""), item.get("snippet", ""), u, item.get("engine", ""))
        scored.append(item)
    scored.sort(key=lambda x: x["score"], reverse=True)
    out = []
    for item in scored[: max(1, int(max_results))]:
        out.append({
            "url": item["url"],
            "title": item.get("title", "")[:240],
            "snippet": item.get("snippet", "")[:420],
            "source": f"searxng:{item.get('engine', '')}",
        })
    return out