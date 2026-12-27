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

DEFAULT_PROVIDER_COOLDOWN_S = 100.0
_PROVIDER_STATE: Dict[str, Dict[str, Any]] = {}
_PROVIDER_REASONS: Dict[str, str] = {}


def provider_cooldown_seconds() -> float:
    raw = (os.environ.get("HB_PROVIDER_COOLDOWN_S") or "").strip()
    if raw:
        try:
            return max(5.0, min(600.0, float(raw)))
        except Exception:
            pass
    return DEFAULT_PROVIDER_COOLDOWN_S


def _provider_entry(name: str, state: Dict[str, Any] | None = None) -> Dict[str, Any]:
    box = _PROVIDER_STATE if state is None else state
    entry = box.setdefault(name, {})
    entry.setdefault("ok", 0)
    entry.setdefault("fail", 0)
    entry.setdefault("empty", 0)
    entry.setdefault("captcha", 0)
    entry.setdefault("timeout", 0)
    entry.setdefault("consecutive_failures", 0)
    entry.setdefault("cooldown_until", 0.0)
    return entry


def provider_available(name: str, state: Dict[str, Any] | None = None) -> bool:
    entry = _provider_entry(name, state)
    return float(entry.get("cooldown_until") or 0.0) <= time.time()


def note_provider_health(
    name: str,
    ok: bool,
    reason: str = "",
    state: Dict[str, Any] | None = None,
    cooldown_seconds: float | None = None,
) -> Dict[str, Any]:
    entry = _provider_entry(name, state)
    now = time.time()
    entry["last_at"] = round(now, 3)
    entry["last_ok"] = bool(ok)
    entry["last_reason"] = reason or ("ok" if ok else "empty")
    if ok:
        entry["ok"] = int(entry.get("ok") or 0) + 1
        entry["consecutive_failures"] = 0
        entry["cooldown_until"] = 0.0
    else:
        entry["fail"] = int(entry.get("fail") or 0) + 1
        entry["consecutive_failures"] = int(entry.get("consecutive_failures") or 0) + 1
        if reason == "empty":
            entry["empty"] = int(entry.get("empty") or 0) + 1
        elif reason == "captcha":
            entry["captcha"] = int(entry.get("captcha") or 0) + 1
        elif reason == "timeout":
            entry["timeout"] = int(entry.get("timeout") or 0) + 1
        if entry["consecutive_failures"] >= 2 or reason == "captcha":
            cd = float(cooldown_seconds) if cooldown_seconds is not None else provider_cooldown_seconds()
            entry["cooldown_until"] = now + max(5.0, cd)
    return entry


def mark_provider_reason(name: str, reason: str) -> None:
    _PROVIDER_REASONS[name] = reason


def consume_provider_reason(name: str, default: str = "empty") -> str:
    return _PROVIDER_REASONS.pop(name, default)


def provider_health_snapshot(state: Dict[str, Any] | None = None) -> Dict[str, Dict[str, Any]]:
    box = _PROVIDER_STATE if state is None else state
    return {k: dict(v) for k, v in box.items()}


def reset_provider_health() -> None:
    _PROVIDER_STATE.clear()
    _PROVIDER_REASONS.clear()


def baidu_search(query: str, max_results: int = 8, timeout: float = 8.0) -> List[Dict[str, str]]:
    """Baidu mobile results; data-log contains the real destination URL."""
    if not provider_available("baidu"):
        return []
    endpoints = [
        ("https://www.baidu.com/s", {"wd": query, "rn": "20", "ie": "utf-8"}, HTML_HEADERS_MOBILE),
        ("https://m.baidu.com/s", {"word": query, "rn": "20", "ie": "utf-8"}, HTML_HEADERS_MOBILE),
    ]
    captcha_hit = False
    for url, params, headers in endpoints:
        try:
            r = requests.get(url, params=params, headers=headers, timeout=(2.5, min(5.5, timeout)))
            if r.status_code != 200:
                continue
            page = r.text or ""
            soup = BeautifulSoup(page, "lxml")
            title_tag = soup.title.get_text(" ", strip=True) if soup.title else ""
            if ("安全验证" in title_tag or "验证码" in title_tag) or "wappass.baidu.com" in (r.url or "") or (len(page) < 20000 and "result" not in page):
                captcha_hit = True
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
                note_provider_health("baidu", True)
                return out
        except Exception as exc:
            log(f"baidu search error ({urlparse(url).netloc}): {type(exc).__name__}: {str(exc)[:100]}")
            continue
    if captcha_hit:
        log("baidu: captcha/blocked; cooling down for this task")
        mark_provider_reason("baidu", "captcha")
        note_provider_health("baidu", False, "captcha")
    else:
        log("provider=empty(baidu reason=no_results)")
        note_provider_health("baidu", False, "empty")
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
                mark_provider_reason("bing", "empty"); log(f"provider=empty(bing reason=http_{getattr(r, 'status_code', 'err')})")
                return []
            out = _parse_bing_html(r.text, query, max_results)
            if not out:
                mark_provider_reason("bing", "empty"); log("provider=empty(bing reason=no_relevant_html_items)")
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
            mark_provider_reason("bing", "empty"); log(f"provider=empty(bing reason=http_{getattr(r, 'status_code', 'err')})")
            return []
        text = r.text.strip()
        if not text.startswith("<?xml") and "<rss" not in text[:200]:
            mark_provider_reason("bing", "empty"); log("provider=empty(bing reason=non_rss_response)")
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
            mark_provider_reason("bing", "empty"); log(f"provider=empty(bing reason=no_relevant_items raw={len(raw_items)})")
        return out
    except Exception as exc:
        mark_provider_reason("bing", "empty"); log(f"provider=empty(bing reason={type(exc).__name__}: {str(exc)[:100]})")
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
            mark_provider_reason("so360", "empty"); log(f"provider=empty(so360 reason=http_{r.status_code})")
            return []
        if "qcaptcha.so.com" in final_url or "验证码" in body_text[:4000] or "访问异常页面" in body_text[:4000]:
            mark_provider_reason("so360", "captcha"); log("provider=empty(so360 reason=anti_bot_captcha_redirect)")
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
            mark_provider_reason("so360", "empty"); log("provider=empty(so360 reason=no_selector_match)")
        return out
    except Exception as exc:
        mark_provider_reason("so360", "empty"); log(f"provider=empty(so360 reason={type(exc).__name__}: {str(exc)[:100]})")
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
