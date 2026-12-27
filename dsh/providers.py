"""Search provider implementations and provider-plugin job dispatch."""

from __future__ import annotations

import html as html_lib
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Tuple
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from .config import settings, log
from .net import HTML_HEADERS_MOBILE, HTML_HEADERS_PC
from .skills import SKILL_REGISTRY
from .textutil import canonical_url, clean_inline, relevance_score

_BAIDU_BLOCKED_UNTIL = 0.0
_PROVIDER_STATE = {"baidu_ok": 0, "baidu_fail": 0}


def baidu_search(query: str, max_results: int = 8, timeout: float = 8.0) -> List[Dict[str, str]]:
    """Baidu mobile results; data-log contains the real destination URL."""
    global _BAIDU_BLOCKED_UNTIL
    if time.time() < _BAIDU_BLOCKED_UNTIL:
        return []
    endpoints = [
        ("https://www.baidu.com/s", {"wd": query, "rn": "20", "ie": "utf-8"}, HTML_HEADERS_MOBILE),
        ("https://m.baidu.com/s", {"word": query, "rn": "20", "ie": "utf-8"}, HTML_HEADERS_MOBILE),
    ]
    _PROVIDER_STATE["baidu_last_captcha"] = False
    for url, params, headers in endpoints:
        try:
            r = requests.get(url, params=params, headers=headers, timeout=(2.5, min(5.5, timeout)))
            if r.status_code != 200:
                continue
            page = r.text or ""
            soup = BeautifulSoup(page, "lxml")
            title_tag = soup.title.get_text(" ", strip=True) if soup.title else ""
            if ("安全验证" in title_tag or "验证码" in title_tag) or "wappass.baidu.com" in (r.url or "") or (len(page) < 20000 and "result" not in page):
                _PROVIDER_STATE["baidu_last_captcha"] = True
                # Both Baidu endpoints share the same anti-bot state; trying
                # the second endpoint just burns another timeout.
                break
            blocks = soup.select("div.result, div.c-result, div[data-log]")
            seen_urls = set()
            out: List[Dict[str, str]] = []
            for block in blocks:
                log_raw = block.get("data-log") or ""
                real_url = ""
                if log_raw:
                    try:
                        meta = json.loads(html_lib.unescape(log_raw))
                        real_url = str(meta.get("mu") or meta.get("url") or "")
                        if not real_url and isinstance(meta.get("logCommonInfo"), dict):
                            real_url = str(meta["logCommonInfo"].get("url") or "")
                    except Exception:
                        real_url = ""
                if not real_url:
                    real_url = block.get("rl-link-data-url") or ""
                real_url = html_lib.unescape(real_url).strip()
                if real_url.startswith("/"):
                    real_url = urljoin("https://www.baidu.com", real_url)
                # Anchor fallback.
                if not real_url:
                    a = block.select_one("a[href]")
                    if a:
                        real_url = a.get("href") or ""
                if not re.match(r"^https?://", real_url):
                    continue
                if "baidu.com/s?" in real_url or "m.baidu.com/from=" in real_url or "recommend_list" in real_url:
                    continue
                # Ads / non-organic markers.
                if any(x in real_url for x in ("baidu.com/baidu.php", "e.baidu.com", "baidu.com/tuiguang", "recommend_list.baidu.com")):
                    continue
                if "hosting" in real_url and "baidu" in real_url:
                    continue
                h3 = block.select_one("h3")
                title = clean_inline(h3.get_text(" ", strip=True)) if h3 else ""
                full_text = clean_inline(block.get_text(" ", strip=True))
                if not title:
                    art = block.select_one("article")
                    title = clean_inline((art or block).get_text(" ", strip=True))[:140]
                if len(title) < 2 or "大家还在搜" in title:
                    continue
                snippet = full_text
                if title and snippet.startswith(title):
                    snippet = snippet[len(title):].strip(" -|:")
                snippet = re.sub(r"\s+", " ", snippet)[:300]
                if len(full_text) < 25:
                    continue
                canon = canonical_url(real_url) or real_url
                if canon in seen_urls:
                    continue
                seen_urls.add(canon)
                out.append(
                    {
                        "url": real_url,
                        "title": title[:settings.provider_title_chars],
                        "snippet": snippet,
                        "source": "baidu",
                    }
                )
            # For Latin-script queries, drop zero-overlap noise (Baidu sometimes
            # injects unrelated feed/recommendation cards for long English queries).
            if out and not re.search(r"[\u4e00-\u9fff]", query):
                scored = [(relevance_score(query, it["title"], it["snippet"]), it) for it in out]
                relevant = [it for sc, it in scored if sc >= 1]
                if relevant:
                    out = relevant
            out = out[:max_results]
            if out:
                _PROVIDER_STATE["baidu_ok"] += 1
                return out
        except Exception as exc:
            log(f"baidu search error ({urlparse(url).netloc}): {type(exc).__name__}: {str(exc)[:100]}")
            continue
    if _PROVIDER_STATE.get("baidu_last_captcha"):
        log("baidu: captcha/blocked; cooling down for this task")
        _BAIDU_BLOCKED_UNTIL = time.time() + 120
    _PROVIDER_STATE["baidu_fail"] += 1
    return []


def decode_toutiao_url(href: str) -> str:
    value = html_lib.unescape(href or "")
    for _ in range(3):
        value = unquote(value)
    try:
        p = urlparse(value)
        q = parse_qs(p.query)
        for key in ("h5_url", "url", "target"):
            for cand in q.get(key, []):
                if cand.startswith(("http://", "https://")):
                    return cand
    except Exception as exc:
        log(f"decode_toutiao_url: 忽略 {type(exc).__name__}: {exc}")
    m = re.search(r"https?://[^\s&\"']+", value)
    return m.group(0) if m else ""


def toutiao_search(query: str, max_results: int = 6, timeout: float = 7.0) -> List[Dict[str, str]]:
    try:
        r = requests.get(
            "https://so.toutiao.com/search",
            params={"keyword": query},
            headers=HTML_HEADERS_PC,
            timeout=timeout,
        )
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text or "", "lxml")
        out: List[Dict[str, str]] = []
        seen = set()
        for a in soup.select("a[href]"):
            text = clean_inline(a.get_text(" ", strip=True))
            if len(text) < 28:
                continue
            if any(bad in text for bad in ("登录", "下载APP", "打开APP", "广告", "举报", "Copyright")):
                continue
            href = a.get("href") or ""
            real = decode_toutiao_url(href)
            if not real:
                real = "https://so.toutiao.com/search?keyword=" + quote(query)
            key = (text[:80], real)
            if key in seen:
                continue
            seen.add(key)
            out.append(
                {
                    "url": real,
                    "title": text[:120],
                    "snippet": text[:420],
                    "source": "toutiao",
                }
            )
            if len(out) >= max_results:
                break
        return out
    except Exception as exc:
        log(f"toutiao search error: {type(exc).__name__}: {str(exc)[:100]}")
        return []


def _cjk_query_relevant(query: str, title: str, snippet: str) -> bool:
    """Lenient lexical check for CJK queries (no word segmentation available)."""
    q_clean = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", query or "")
    hay = (title + " " + snippet).lower()
    grams = [q_clean[i:i + 2] for i in range(max(0, len(q_clean) - 1))]
    # ignore common single-entity filler bigrams when the query is long
    hits = sum(1 for g in set(grams) if g and g.lower() in hay)
    return hits >= 2


def _parse_bing_html(text: str, query: str, max_results: int) -> List[Dict[str, str]]:
    soup = BeautifulSoup(text or "", "lxml")
    out: List[Dict[str, str]] = []
    seen = set()
    for block in soup.select("li.b_algo"):
        h2 = block.select_one("h2")
        a = h2.select_one("a[href]") if h2 else None
        if not a:
            continue
        link = str(a.get("href") or "").strip()
        if not link.startswith(("http://", "https://")):
            continue
        title = clean_inline(h2.get_text(" ", strip=True))
        snippet = clean_inline(block.get_text(" ", strip=True))
        if snippet.startswith(title):
            snippet = snippet[len(title):].strip(" -|·")
        if not title:
            continue
        if not (_cjk_query_relevant(query, title, snippet) or relevance_score(query, title, snippet) >= 1):
            continue
        canon = canonical_url(link) or link
        if canon in seen:
            continue
        seen.add(canon)
        out.append({
            "url": link,
            "title": title[:settings.provider_title_chars],
            "snippet": snippet[:420],
            "source": "bing",
        })
        if len(out) >= max_results:
            break
    return out


def bing_search(query: str, max_results: int = 8, timeout: float = 7.0) -> List[Dict[str, str]]:
    """Bing results: RSS for Latin queries, HTML list for CJK queries."""
    try:
        cjk_q = bool(re.search(r"[\u4e00-\u9fff]", query or ""))
        if cjk_q:
            r = requests.get(
                "https://www.bing.com/search",
                params={
                    "q": query,
                    "mkt": "zh-CN",
                    "setlang": "zh-CN",
                    "cc": "CN",
                },
                headers=HTML_HEADERS_PC,
                timeout=timeout,
            )
            if r.status_code != 200 or not r.text:
                log(f"provider=empty(bing reason=http_{getattr(r, 'status_code', 'err')})")
                return []
            out = _parse_bing_html(r.text, query, max_results)
            if not out:
                log("provider=empty(bing reason=no_relevant_html_items)")
            return out

        r = requests.get(
            "https://www.bing.com/search",
            params={
                "q": query,
                "format": "rss",
                # NOTE: do not send ensearch=1 here; the current Bing endpoint
                # returns unrelated feed/hot-list items when that flag is set.
                "mkt": "en-US",
                "setlang": "en-US",
                "cc": "US",
            },
            headers=HTML_HEADERS_PC,
            timeout=timeout,
        )
        if r.status_code != 200 or not r.text:
            log(f"provider=empty(bing reason=http_{getattr(r, 'status_code', 'err')})")
            return []
        text = r.text.strip()
        if not text.startswith("<?xml") and "<rss" not in text[:200]:
            log("provider=empty(bing reason=non_rss_response)")
            return []
        root = ET.fromstring(text)
        raw_items = []
        for item in root.findall(".//item"):
            title = clean_inline(item.findtext("title") or "")
            link = (item.findtext("link") or "").strip()
            desc = clean_inline(item.findtext("description") or "")
            if not link.startswith("http"):
                continue
            score = relevance_score(query, title, desc)
            raw_items.append((score, title, link, desc))
        out = []
        for score, title, link, desc in raw_items:
            if score < 1:
                continue
            out.append(
                {
                    "url": link,
                    "title": title[:settings.provider_title_chars],
                    "snippet": desc[:420],
                    "source": "bing",
                }
            )
            if len(out) >= max_results:
                break
        if not out:
            log(f"provider=empty(bing reason=no_relevant_items raw={len(raw_items)})")
        return out
    except Exception as exc:
        log(f"provider=empty(bing reason={type(exc).__name__}: {str(exc)[:100]})")
        return []


def so360_search(query: str, max_results: int = 8, timeout: float = 6.0) -> List[Dict[str, str]]:
    try:
        r = requests.get(
            "https://www.so.com/s",
            params={"q": query},
            headers=HTML_HEADERS_PC,
            timeout=timeout,
        )
        final_url = str(getattr(r, "url", "") or "")
        body_text = r.text or ""
        if r.status_code != 200:
            log(f"provider=empty(so360 reason=http_{r.status_code})")
            return []
        if "qcaptcha.so.com" in final_url or "验证码" in body_text[:4000] or "访问异常页面" in body_text[:4000]:
            log("provider=empty(so360 reason=anti_bot_captcha_redirect)")
            return []
        soup = BeautifulSoup(body_text, "lxml")
        out = []
        for block in soup.select("li.res-list"):
            a = block.select_one("h3 a")
            if not a:
                continue
            url = (a.get("data-mdurl") or a.get("href") or "").strip()
            if not url.startswith("http"):
                continue
            title = clean_inline(a.get_text(" ", strip=True))
            snippet = clean_inline(block.get_text(" ", strip=True))[:420]
            if relevance_score(query, title, snippet) < 1:
                continue
            out.append({"url": url, "title": title[:settings.provider_title_chars], "snippet": snippet, "source": "so360"})
            if len(out) >= max_results:
                break
        if not out:
            log("provider=empty(so360 reason=no_selector_match)")
        return out
    except Exception as exc:
        log(f"provider=empty(so360 reason={type(exc).__name__}: {str(exc)[:100]})")
        return []


def wikipedia_search(query: str, max_results: int = 4, timeout: float = 4.0) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for lang in ("en", "zh"):
        try:
            r = requests.get(
                f"https://{lang}.wikipedia.org/w/api.php",
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": query,
                    "format": "json",
                    "srlimit": str(max_results),
                },
                headers=HTML_HEADERS_PC,
                timeout=timeout,
            )
            if r.status_code != 200:
                continue
            for item in (r.json().get("query") or {}).get("search") or []:
                title = clean_inline(item.get("title") or "")
                snippet = clean_inline(re.sub(r"<[^>]+>", " ", item.get("snippet") or ""))
                if not title:
                    continue
                out.append(
                    {
                        "url": f"https://{lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}",
                        "title": title,
                        "snippet": snippet[:400],
                        "source": "wikipedia",
                    }
                )
        except Exception:
            continue
    return out[:max_results]


def _provider_disabled(name: str, meta: Dict[str, Any]) -> bool:
    disabled = {
        x.strip() for x in (os.environ.get("HB_SEARCH_DISABLE_PROVIDERS") or "").split(",") if x.strip()
    }
    if name in disabled:
        return True
    req = meta.get("requires_env")
    if isinstance(req, str):
        return not (os.environ.get(req) or "").strip()
    if isinstance(req, list):
        return any(not (os.environ.get(str(k)) or "").strip() for k in req)
    return False


def skill_search(provider_name: str, query: str, max_results: int = 8, timeout: float = 9.0) -> List[Dict[str, str]]:
    """Run one provider-type skill plugin (e.g. searxng_search, seznam_search)."""
    prov = SKILL_REGISTRY["providers"].get(provider_name)
    if not prov or not callable(prov.get("func")):
        return []
    if _provider_disabled(provider_name, prov.get("meta") or {}):
        return []
    try:
        res = prov["func"](query, max_results=max_results, timeout=timeout)
    except Exception as exc:
        log(f"search provider {provider_name} failed: {type(exc).__name__}: {str(exc)[:120]}")
        return []
    out: List[Dict[str, str]] = []
    if isinstance(res, list):
        for item in res:
            if isinstance(item, dict) and item.get("url"):
                out.append({
                    "url": str(item.get("url") or ""),
                    "title": str(item.get("title") or ""),
                    "snippet": str(item.get("snippet") or ""),
                    "source": str(item.get("source") or provider_name),
                })
    return out[:max_results]

def plugin_search_jobs(query: str, max_results: int, timeout_cap: float = 9.0) -> List[Tuple[str, Any]]:
    """Build search jobs from every registered provider plugin (no fixed names)."""
    jobs: List[Tuple[str, Any]] = []
    for name, entry in SKILL_REGISTRY["providers"].items():
        if not callable((entry or {}).get("func")):
            continue
        meta = entry.get("meta") or {}
        if _provider_disabled(name, meta):
            continue
        try:
            timeout = min(timeout_cap, float(meta.get("timeout") or meta.get("timeout_s") or timeout_cap))
        except Exception:
            timeout = timeout_cap
        jobs.append((
            name,
            lambda n=name, t=timeout: skill_search(n, query, max_results=max_results, timeout=t),
        ))
    return jobs
