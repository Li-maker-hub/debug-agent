"""Search, fetch, link extraction and crawl services (FetchService)."""

from __future__ import annotations

import csv
import hashlib
import html as html_lib
import io
import json
import os
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed, wait as futures_wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup, NavigableString

from .config import settings, log
from .net import (
    HTML_HEADERS_MOBILE,
    HTML_HEADERS_PC,
    PC_UA,
    _html_image_variants_hint,
    date_span_hint,
    decode_bytes,
    extract_client_redirect,
    is_archive_mirror,
    is_private_host,
    registrable_host,
    safe_filename_from_url,
)
from .providers import (
    baidu_search,
    bing_search,
    consume_provider_reason,
    note_provider_health,
    plugin_search_jobs,
    provider_available,
    provider_cooldown_seconds,
    so360_search,
    toutiao_search,
    wikipedia_search,
)
from .sandbox import run_jobs_bounded
from .textutil import (
    _is_pagination_link,
    _parse_fetch_receipt,
    _url_seen_key,
    canonical_url,
    clean_inline,
    content_tokens,
    relevance_score,
)

_AUTHORITY_SUFFIXES = (
    ".gov", ".gov.cn", ".gov.uk", ".gov.au", ".gov.ca", ".go.jp", ".gouv.fr",
    ".edu", ".edu.cn", ".edu.au", ".ac.uk", ".int", ".mil",
)
_AUTHORITY_WHITELIST = {
    "europa.eu", "un.org", "who.int", "worldbank.org", "imf.org", "oecd.org",
    "wto.org", "unesco.org", "fao.org", "undp.org", "unicef.org", "nato.int",
    "icrc.org", "w3.org", "ietf.org", "rfc-editor.org",
}


def _authority_bonus(url: str) -> float:
    """Rank official/authoritative domains higher while preserving relevance."""
    try:
        host = (urlparse(str(url or "")).netloc or "").lower().split(":")[0]
    except Exception:
        return 0.0
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return 0.0
    if any(host == s.lstrip(".") or host.endswith(s) for s in _AUTHORITY_SUFFIXES):
        return 1.5
    if any(host == d or host.endswith("." + d) for d in _AUTHORITY_WHITELIST):
        return 1.5
    return 0.0


def merge_search_results(
    query: str,
    provider_results: Dict[str, List[Dict[str, str]]],
    order: List[str],
    max_results: int,
) -> List[Dict[str, Any]]:
    """Canonical-URL dedup, multi-source annotation and authority-weighted rank."""
    merged: List[Dict[str, Any]] = []
    by_canon: Dict[str, Dict[str, Any]] = {}
    for name in order:
        for src in provider_results.get(name) or []:
            url = str(src.get("url") or "").strip()
            canon = canonical_url(url) or url
            if not canon:
                continue
            source = str(src.get("source") or name or "unknown")
            if canon in by_canon:
                item = by_canon[canon]
                sources = item.setdefault("sources", [str(item.get("source") or "")])
                if source and source not in sources:
                    sources.append(source)
                continue
            item = dict(src)
            item["url"] = url
            item["source"] = source
            item["sources"] = [source]
            by_canon[canon] = item
            merged.append(item)

    def _rank_key(item: Dict[str, Any]) -> float:
        rel = relevance_score(query, item.get("title", ""), item.get("snippet", ""))
        return -(float(rel) + _authority_bonus(item.get("url", "")))

    merged.sort(key=_rank_key)
    if not merged:
        return []
    out: List[Dict[str, Any]] = []
    for item in merged:
        if len(item.get("sources") or []) <= 1:
            item.pop("sources", None)
        out.append(item)
        if len(out) >= max_results:
            break
    return out


def simplify_search_query(query: str) -> str:
    """Build a shorter fallback query: strip quotes/punctuation, cap words/chars."""
    text = html_lib.unescape(str(query or ""))
    text = re.sub(r"[\"'“”‘’「」『』《》【】()（）\[\]]+", " ", text)
    text = re.sub(r"[^\w\u4e00-\u9fff]+", " ", text, flags=re.UNICODE)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""
    if re.search(r"[\u4e00-\u9fff]", text):
        return text[:24].strip()
    words = text.split()
    simplified = " ".join(words[:6])
    if len(simplified) > 24 and len(words) == 1:
        simplified = simplified[:24]
    return simplified.strip()


@dataclass
class FetchProviders:
    """Provider health and search-result cache shared across searches."""
    health: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    search_cache: Dict[str, str] = field(default_factory=dict)
    cooldown_seconds: float = field(default_factory=lambda: provider_cooldown_seconds())
    browser_fallbacks: int = 0


@dataclass
class FetchNetPolicy:
    """Per-executor network caches, cooldowns and seen-URL state."""
    fetch_cache: Dict[Any, str] = field(default_factory=dict)
    dead_hosts: Dict[str, float] = field(default_factory=dict)
    host_failure_counts: Dict[str, int] = field(default_factory=dict)
    seen_short_pages: Dict[str, str] = field(default_factory=dict)
    seen_urls: Set[str] = field(default_factory=set)
    mirror_timeout_until: float = 0.0


class FetchDownloader:
    """HTTP transport: persistent session, SSRF checks and download saving."""

    def __init__(self, root: Path, downloads: Path) -> None:
        self.root = root
        self.downloads = downloads
        self.session = requests.Session()

    def read_response(
        self, url: str, timeout: float = 12.0,
        post_data: Optional[Any] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Fetch a URL with redirect handling, optional POST data/headers and
        a persistent Session (cookies survive across web_fetch calls)."""
        req_headers = dict(HTML_HEADERS_PC)
        req_headers["Accept"] = "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/*,*/*;q=0.8"
        if any(dom in url for dom in ("baidu.com", "zhihu.com", "weixin.", "toutiao.com", "docin.com")):
            req_headers = dict(HTML_HEADERS_MOBILE)
        if re.search(r"\.(?:png|jpe?g|webp|gif|bmp)(?:$|\?)", url, re.I):
            req_headers["Referer"] = f"{urlparse(url).scheme}://{urlparse(url).netloc}/"
        if headers:
            for k, v in dict(headers).items():
                if str(k).strip() and v is not None:
                    req_headers[str(k).strip()] = str(v)
        session = self.session
        current = url
        method = "POST" if post_data is not None else "GET"
        data = post_data
        try:
            r = None
            for _ in range(6):
                if is_private_host(current):
                    return {"status": 0, "final_url": current, "content_type": "", "raw": b"",
                            "error": "private/local URL blocked"}
                if method == "POST":
                    r = session.post(
                        current, data=data, headers=req_headers, timeout=(3.0, min(15.0, timeout)),
                        allow_redirects=False, stream=True,
                    )
                else:
                    r = session.get(
                        current, headers=req_headers, timeout=(3.0, min(15.0, timeout)),
                        allow_redirects=False, stream=True,
                    )
                if r.status_code in (301, 302, 303, 307, 308):
                    location = r.headers.get("location") or ""
                    status_code = r.status_code
                    r.close()
                    if not location:
                        return {
                            "status": status_code, "final_url": current,
                            "content_type": "", "raw": b"",
                            "error": f"redirect status {status_code} missing Location header",
                        }
                    if method == "POST" and status_code in (301, 302, 303):
                        method = "GET"
                        data = None
                    current = urljoin(current, location)
                    continue
                break
            if r is None:
                return {"status": 0, "final_url": current, "content_type": "", "raw": b"", "error": "no response"}
            if r.status_code in (301, 302, 303, 307, 308):
                # Redirect loop exhausted all 6 hops and is still redirecting;
                # never read/return the residual 3xx body as page/image content.
                status_code = r.status_code
                r.close()
                return {
                    "status": status_code, "final_url": current,
                    "content_type": "", "raw": b"",
                    "error": f"redirect limit exceeded (still HTTP {status_code} after 6 hops)",
                }
            try:
                chunks = []
                total = 0
                max_bytes = 12 * 1024 * 1024
                # requests' read timeout only bounds gaps BETWEEN chunks; a server
                # trickling bytes can otherwise keep a 6MB PDF downloading for minutes
                # after the outer tool already reported timeout. Enforce a total wall
                # deadline and close the response immediately when it is exceeded.
                wall_deadline = time.time() + max(5.0, float(timeout))
                for chunk in r.iter_content(64 * 1024):
                    if time.time() > wall_deadline:
                        raise requests.exceptions.Timeout(
                            f"download timed out: exceeded total wall timeout {float(timeout):.1f}s"
                        )
                    if not chunk:
                        continue
                    chunks.append(chunk)
                    total += len(chunk)
                    if total >= max_bytes:
                        break
                raw = b"".join(chunks)
                return {
                    "status": r.status_code,
                    "final_url": r.url,
                    "content_type": (r.headers.get("content-type") or "").lower(),
                    "raw": raw,
                }
            finally:
                r.close()
        except Exception:
            # Do not close the persistent session here; only the per-request
            # response is closed above. Connection errors propagate to caller.
            raise

    def save_download(self, url: str, raw: bytes, ext: str) -> str:
        tmp_path: Optional[Path] = None
        try:
            self.downloads.mkdir(parents=True, exist_ok=True)
            path = self.downloads / safe_filename_from_url(url, ext)
            # Atomic publish via .part so readers never observe half-written files.
            tmp_path = path.with_name(f"{path.name}.{os.getpid()}.part")
            tmp_path.write_bytes(raw)
            os.replace(tmp_path, path)
            tmp_path = None
            return str(path.relative_to(self.root)).replace("\\", "/")
        except Exception as exc:
            log(f"save download failed: {type(exc).__name__}: {exc}")
            return ""
        finally:
            if tmp_path is not None:
                try:
                    if tmp_path.exists():
                        tmp_path.unlink()
                except OSError:
                    pass


class FetchService:
    """Web search/fetch/crawl service with injected collaborators."""

    def __init__(self, workspace: Any, providers: FetchProviders,
                 net_policy: FetchNetPolicy, downloader: FetchDownloader,
                 browser: Any = None) -> None:
        self.workspace = workspace
        self.providers = providers
        self.net_policy = net_policy
        self.downloader = downloader
        self.browser = browser

    def is_seen_url(self, url: str) -> bool:
        return _url_seen_key(url) in self.net_policy.seen_urls

    def _provider_available(self, name: str) -> bool:
        return provider_available(name, state=self.providers.health)

    def _provider_cooldown_seconds(self) -> float:
        raw = (os.environ.get("HB_PROVIDER_COOLDOWN_S") or "").strip()
        if raw:
            try:
                return max(5.0, min(600.0, float(raw)))
            except Exception:
                pass
        return self.providers.cooldown_seconds

    def _note_provider_result(self, name: str, ok: bool, reason: str = "") -> None:
        note_provider_health(
            name, ok, reason or ("ok" if ok else "empty"),
            state=self.providers.health,
            cooldown_seconds=self._provider_cooldown_seconds(),
        )

    # ----------------------------- search -----------------------------
    def web_search(self, args: Dict[str, Any]) -> str:
        queries: List[str] = []
        if isinstance(args.get("queries"), list):
            queries.extend(str(q).strip() for q in args["queries"] if str(q).strip())
        if args.get("query"):
            queries.insert(0, str(args["query"]).strip())
        # unique, cap
        queries = list(dict.fromkeys(q for q in queries if q))[:settings.max_search_queries]
        if not queries:
            return "ERROR: web_search requires a non-empty 'query' or 'queries' list."
        max_results = int(args.get("max_results") or 6)
        max_results = max(4, min(10, max_results))

        all_out_parts: List[str] = []
        pending: List[str] = []
        for q in queries:
            if q in self.providers.search_cache:
                all_out_parts.append(self.providers.search_cache[q])
            else:
                pending.append(q)


        if pending:
            ex = ThreadPoolExecutor(max_workers=min(settings.max_search_queries, len(pending)))
            got: Dict[str, str] = {}
            batch_timeout = max(
                8.0,
                settings.search_timeout_cjk_s + settings.search_fallback_timeout_s
                + settings.search_timeout_s + 2.0,
            )
            try:
                futs = {ex.submit(self._run_search_query, q, max_results): q for q in pending}
                try:
                    for fut in as_completed(futs, timeout=batch_timeout):
                        q = futs.get(fut, "")
                        if not q:
                            continue
                        try:
                            rq, text = fut.result()
                            got[rq] = text
                        except Exception as exc:
                            log(f"search future failed: {type(exc).__name__}: {exc}")
                except TimeoutError:
                    log(f"search batch exceeded {batch_timeout:.1f}s; returning completed queries only")
            finally:
                ex.shutdown(wait=False, cancel_futures=True)
            for q in pending:
                all_out_parts.append(got.get(q, f"Query: {q}\n(search failed or timed out)"))
        return "\n\n".join(all_out_parts)[:12000]

    def _run_search_query(self, q: str, max_results: int, allow_degrade: bool = True) -> Tuple[str, str]:
        # Chinese queries: Baidu mobile (strong local snippets) + SearXNG
        # (global index) + Bing RSS. English/other queries: SearXNG plugin
        # first (real English/global results), then Bing RSS; Baidu is only
        # a fallback because it often returns dictionary/translation noise.
        cjk = bool(re.search(r"[\u4e00-\u9fff]", q))
        plugins = plugin_search_jobs(q, max_results + 2, timeout_cap=9.0)
        if cjk:
            primary = [
                ("baidu", lambda: baidu_search(q, max_results, timeout=7.0)),
                *plugins,
                ("bing", lambda: bing_search(q, max_results, timeout=5.0)),
            ]
            order = [name for name, _ in primary]
        else:
            primary = [
                *plugins,
                ("bing", lambda: bing_search(q, max_results, timeout=5.5)),
            ]
            order = [name for name, _ in primary]
        skipped = [name for name, _ in primary if not self._provider_available(name)]
        if skipped:
            log(f"provider cooldown skipped={skipped}")
        primary = [(name, fn) for name, fn in primary if self._provider_available(name)]
        order = [name for name, _ in primary]
        got: Dict[str, List[Dict[str, str]]] = {}
        # Hard wall-clock cap: one slow/blocked provider must not stretch
        # the whole search round (e.g. captcha pages or hung connections).
        primary_budget = settings.search_timeout_cjk_s if cjk else settings.search_timeout_s
        got = run_jobs_bounded(primary, timeout=primary_budget)
        for name in order:
            if name not in got:
                self._note_provider_result(name, False, "timeout")
            else:
                items = got.get(name) or []
                if items:
                    consume_provider_reason(name, "")
                    self._note_provider_result(name, True, "ok")
                else:
                    self._note_provider_result(name, False, consume_provider_reason(name, "empty"))
        merged = merge_search_results(q, got, order, max_results)
        # Round 2 fallbacks run concurrently with short timeouts so a
        # blocked provider can never stall the whole search round.
        # Also trigger when the primary results are numerous but lexically
        # unrelated to the query (common for Chinese how/why questions).
        q_units = content_tokens(q)
        need_hits = 2 if len(q_units) >= 2 else 1
        quality_hits = sum(
            1 for src in merged
            if relevance_score(q, src.get("title", ""), src.get("snippet", "")) >= need_hits
        )
        need_fallback = len(merged) < 4 or (bool(q_units) and quality_hits < 2)
        if need_fallback:
            if cjk:
                fb = [
                    ("toutiao", lambda: toutiao_search(q, max_results, timeout=4.5)),
                    ("so360", lambda: so360_search(q, max_results, timeout=4.5)),
                    ("wikipedia", lambda: wikipedia_search(q, 4, timeout=3.0)),
                ]
            elif len(merged) == 0:
                fb = [
                    ("baidu", lambda: baidu_search(q, max_results, timeout=4.5)),
                    ("wikipedia", lambda: wikipedia_search(q, 4, timeout=3.0)),
                ]
            else:
                fb = []
            fb = [(name, fn) for name, fn in fb if self._provider_available(name)]
            try:
                fb_jobs = fb
                fb_out = run_jobs_bounded(fb_jobs, timeout=settings.search_fallback_timeout_s)
                for fname, _fn in fb_jobs:
                    if fname not in fb_out:
                        self._note_provider_result(fname, False, "timeout")
                        continue
                    res2 = fb_out.get(fname) or []
                    if res2:
                        consume_provider_reason(fname, "")
                        self._note_provider_result(fname, True, "ok")
                    else:
                        self._note_provider_result(fname, False, consume_provider_reason(fname, "empty"))
                    for src in res2:
                        got.setdefault(fname, []).append(src)
                order = order + [fname for fname, _fn in fb_jobs if fname not in order]
                merged = merge_search_results(q, got, order, max_results)
            except Exception as exc:
                log(f"_run_search_query: 忽略 {type(exc).__name__}: {exc}")
        final_q_units = content_tokens(q)
        final_need_hits = 2 if len(final_q_units) >= 2 else 1
        final_quality_hits = sum(
            1 for src in merged
            if relevance_score(q, src.get("title", ""), src.get("snippet", "")) >= final_need_hits
        )
        low_relevance = (not merged) or (bool(final_q_units) and final_quality_hits < 2)
        if not merged:
            text = f"Query: {q}\n(no results from available search providers)"
        else:
            rows = [f"Query: {q}"]
            for idx, src in enumerate(merged, 1):
                rows.append(
                    f"[{idx}] {src.get('title', '')}\n"
                    f"URL: {src.get('url', '')}\n"
                    f"Snippet: {src.get('snippet', '')}"
                )
            text = "\n".join(rows)
        if allow_degrade and settings.search_query_degrade_enabled and low_relevance:
            degraded_q = simplify_search_query(q)
            if degraded_q and degraded_q != q:
                log(
                    f"search query degraded: {q!r} -> {degraded_q!r} "
                    f"(merged={len(merged)}, quality_hits={final_quality_hits})"
                )
                _dq, degraded_text = self._run_search_query(
                    degraded_q, max_results, allow_degrade=False,
                )
                if degraded_text and "(no results from available search providers)" not in degraded_text:
                    lines = degraded_text.splitlines()
                    if lines and lines[0].startswith("Query: "):
                        lines[0] = f"Query: {q} (degraded: {degraded_q})"
                    return q, "\n".join(lines)[:4200]
                log(f"search query degraded retry empty: {q!r} -> {degraded_q!r}")
        return q, text[:4200]

    # ----------------------------- fetch -----------------------------
    def _read_response(
        self, url: str, timeout: float = 12.0,
        post_data: Optional[Any] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        return self.downloader.read_response(
            url, timeout=timeout, post_data=post_data, headers=headers,
        )

    def _save_download(self, url: str, raw: bytes, ext: str) -> str:
        return self.downloader.save_download(url, raw, ext)

    @staticmethod
    def _extract_pdf(raw: bytes) -> str:
        try:
            import pymupdf  # type: ignore

            doc = pymupdf.open(stream=raw, filetype="pdf")
            try:
                pages = []
                for i, page in enumerate(doc):
                    txt = page.get_text() or ""
                    pages.append(f"\n--- page {i + 1} ---\n{txt}")
                    if i >= 39:
                        break
                text = "\n".join(pages)
                if text.strip():
                    return text
            finally:
                doc.close()
        except Exception as exc:
            log(f"pymupdf extract failed: {type(exc).__name__}: {exc}")
        try:
            from pypdf import PdfReader  # type: ignore

            reader = PdfReader(io.BytesIO(raw))
            return "\n".join((p.extract_text() or "") for p in reader.pages[:40])
        except Exception as exc:
            log(f"pypdf extract failed: {type(exc).__name__}: {exc}")
            return ""

    @staticmethod
    def _table_to_lines(soup: BeautifulSoup, max_rows: int = 120, max_cols: int = 30) -> int:
        tables = soup.find_all("table")
        count = 0
        for table in tables:
            rows = table.find_all("tr")
            if not rows:
                continue
            lines = []
            total_rows = len(rows)
            for tr in rows[:max_rows]:
                cells = tr.find_all(["th", "td"])
                vals = [clean_inline(c.get_text(" ", strip=True)).replace("|", "/") for c in cells[:max_cols]]
                if any(vals):
                    lines.append(" | ".join(vals))
            if not lines:
                continue
            note = f"[TABLE {count + 1} ({total_rows} rows, showing {min(total_rows, max_rows)}; {len(rows[0].find_all(['th','td']))} columns)]"
            block = "\n" + note + "\n" + "\n".join(lines) + f"\n[/TABLE {count + 1}]\n"
            table.replace_with(NavigableString(block))
            count += 1
        return count

    @staticmethod
    def _html_to_text(html_text: str) -> Tuple[str, str, int]:
        soup = BeautifulSoup(html_text or "", "lxml")
        title = ""
        if soup.title:
            title = clean_inline(soup.title.get_text(" ", strip=True))
        for tag in soup(["script", "style", "noscript", "svg", "canvas", "iframe", "form", "nav", "footer", "header", "aside", "button", "select", "input"]):
            tag.decompose()
        table_count = FetchService._table_to_lines(soup)
        candidates = []
        selectors = ["main", "article", "[role=main]", "#content", ".content", ".main-content", ".article", ".post", ".entry-content", ".markdown-body"]
        for sel in selectors:
            for node in soup.select(sel):
                txt = clean_inline(node.get_text("\n", strip=True))
                if len(txt) > 200:
                    candidates.append(txt)
        body_txt = clean_inline(soup.get_text("\n", strip=True)) if soup.body else clean_inline(soup.get_text("\n", strip=True))
        main_txt = max(candidates, key=len) if candidates and len(max(candidates, key=len)) >= min(len(body_txt), 400) else body_txt
        # Preserve headings that live outside the selected main container.
        if title and title not in main_txt[:300]:
            main_txt = f"Title: {title}\n{main_txt}"
        return title, main_txt, table_count

    @staticmethod
    def _html_image_urls(html_text: str, base_url: str, limit: int = 8) -> List[str]:
        """List likely content images on a page so the agent can fetch/OCR them."""
        soup = BeautifulSoup(html_text or "", "lxml")
        raw_urls: List[str] = []
        for tag in soup.find_all(["img", "source"]):
            attrs = tag.attrs or {}
            try:
                w = int(str(attrs.get("width") or "0").strip().rstrip("px") or 0)
                h = int(str(attrs.get("height") or "0").strip().rstrip("px") or 0)
            except Exception:
                w = h = 0
            if 0 < w <= 64 and 0 < h <= 64:
                continue
            for attr in ("src", "data-src", "data-original", "data-url", "data-lazy-src", "data-actualsrc", "srcset"):
                val = tag.get(attr)
                if isinstance(val, list):
                    val = val[0] if val else ""
                if not val:
                    continue
                val = str(val).strip()
                if attr == "srcset":
                    val = val.split(",")[0].strip().split(" ")[0]
                if val:
                    raw_urls.append(val)
        for meta in soup.find_all("meta"):
            prop = str(meta.get("property") or meta.get("name") or "").lower()
            if prop in ("og:image", "twitter:image") and meta.get("content"):
                raw_urls.append(str(meta.get("content")))
        out: List[str] = []
        bad_bits = (
            "avatar", "logo", "favicon", "sprite", "emoji", "qrcode", "default/",
            "crop.", "1x1", "spacer", "pixel.gif", "/icon", "icon_", "_icon",
        )
        for raw in raw_urls:
            raw = html_lib.unescape(str(raw).strip()).strip("\"'")
            if not raw or raw.startswith("data:"):
                continue
            if raw.startswith("//"):
                raw = "https:" + raw
            full = urljoin(base_url, raw)
            if not re.match(r"^https?://", full, re.I):
                continue
            low = full.lower()
            if any(b in low for b in bad_bits):
                continue
            if low.split("?")[0].endswith(".svg"):
                continue
            if not re.search(r"\.(?:png|jpe?g|webp|bmp|gif)(?:$|[?#])", low) and not any(
                k in low for k in ("image", "img", "photo", "pic", "sinaimg", "cdn")
            ):
                continue
            if full not in out:
                out.append(full)
            if len(out) >= limit:
                break
        return out

    @staticmethod
    def _filter_focus(text: str, focus: str, max_chars: int) -> str:
        if not focus:
            return text[:max_chars]
        terms = [t.lower() for t in re.split(r"[\s,;|]+", focus) if len(t.strip()) >= 2][:12]
        if not terms:
            return text[:max_chars]
        # Keep chunks: paragraph-ish lines/sections.
        chunks = re.split(r"\n+", text)
        if len(chunks) < 5:
            chunks = re.split(r"(?<=[.!?。！？])\s+", text)
        matched: List[str] = []
        for c in chunks:
            low = c.lower()
            hits = sum(1 for t in terms if t in low)
            if hits:
                matched.append(c)
        head = text[: min(1400, max_chars)]
        focus_txt = "\n".join(matched)
        if not focus_txt:
            return head
        combined = f"[first part]\n{head}\n\n[matches for: {', '.join(terms)}]\n{focus_txt}"
        return combined[:max_chars]

    @staticmethod
    def _csv_preview(text: str, focus: str, max_rows: int = 120) -> Tuple[str, int]:
        sample = text[:20000]
        delimiter = "\t" if sample.count("\t") > sample.count(",") else ","
        try:
            rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
        except Exception:
            return text[:4000], 0
        if not rows:
            return "", 0
        header = rows[0]
        body = rows[1:]
        total = len(body)
        terms = [t.lower() for t in re.split(r"\s+", (focus or "").lower()) if len(t) >= 2][:10]
        if terms:
            filtered = [r for r in body if any(t in " ".join(r).lower() for t in terms)]
            shown = filtered[:max_rows]
            note = f"[CSV/TSV: {total} data rows, {len(header)} columns; filtered by {terms}: {len(filtered)} matches]"
        else:
            shown = body[:max_rows]
            note = f"[CSV/TSV: {total} data rows, {len(header)} columns]"
        lines = [note, " | ".join(header)]
        for r in shown:
            lines.append(" | ".join(str(x).replace("\n", " ")[:300] for x in r[:40]))
        return "\n".join(lines), total

    @staticmethod
    def _xlsx_preview(raw: bytes, focus: str = "", max_rows: int = 100) -> str:
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw))
        except Exception:
            return ""
        shared: List[str] = []
        try:
            if "xl/sharedStrings.xml" in zf.namelist():
                root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in root:
                    texts = [t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t"]
                    shared.append("".join(texts))
        except Exception:
            shared = []
        # map relationships
        rels: Dict[str, str] = {}
        try:
            rel_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            for rel in rel_root:
                rid = rel.attrib.get("Id") or ""
                target = rel.attrib.get("Target") or ""
                if target.startswith("/"):
                    target = target.lstrip("/")
                elif not target.startswith("xl/"):
                    target = "xl/" + target
                rels[rid] = target
        except Exception as exc:
            log(f"_xlsx_preview: 忽略 {type(exc).__name__}: {exc}")
        sheets: List[Tuple[str, str]] = []
        try:
            wb = ET.fromstring(zf.read("xl/workbook.xml"))
            for sh in wb.iter():
                if sh.tag.endswith("}sheet") or sh.tag == "sheet":
                    name = sh.attrib.get("name") or "Sheet"
                    rid = next((v for k, v in sh.attrib.items() if k.endswith("}id") or k == "r:id"), "")
                    target = rels.get(rid, "")
                    if target and target in zf.namelist():
                        sheets.append((name, target))
        except Exception as exc:
            log(f"_xlsx_preview: 忽略 {type(exc).__name__}: {exc}")
        if not sheets:
            for name in sorted(n for n in zf.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)):
                sheets.append((name.split("/")[-1], name))
        terms = [t.lower() for t in re.split(r"\s+", (focus or "").lower()) if len(t) >= 2][:10]
        out_parts: List[str] = []
        for sheet_name, path in sheets[:5]:
            try:
                root = ET.fromstring(zf.read(path))
            except Exception:
                continue
            rows_out: List[str] = []
            total_rows = 0
            for row in root.iter():
                if not (row.tag.endswith("}row") or row.tag == "row"):
                    continue
                total_rows += 1
                vals: Dict[int, str] = {}
                for c in row:
                    if not (c.tag.endswith("}c") or c.tag == "c"):
                        continue
                    ref = c.attrib.get("r") or ""
                    m = re.match(r"([A-Z]+)", ref)
                    col = 0
                    if m:
                        for ch in m.group(1):
                            col = col * 26 + (ord(ch) - 64)
                    val = ""
                    cell_type = c.attrib.get("t") or ""
                    v_el = None
                    is_el = None
                    for child in c:
                        if child.tag.endswith("}v") or child.tag == "v":
                            v_el = child
                        elif child.tag.endswith("}is") or child.tag == "is":
                            is_el = child
                    if cell_type == "s" and v_el is not None and v_el.text:
                        try:
                            val = shared[int(v_el.text)]
                        except Exception:
                            val = v_el.text or ""
                    elif cell_type == "inlineStr" and is_el is not None:
                        val = "".join(t.text or "" for t in is_el.iter() if t.tag.endswith("}t") or t.tag == "t")
                    elif v_el is not None:
                        val = v_el.text or ""
                    vals[col - 1 if col > 0 else len(vals)] = clean_inline(val)
                line = " | ".join(vals.get(i, "") for i in range(max(vals) + 1 if vals else 0))
                if line.strip():
                    rows_out.append(line)
            if terms:
                matched = [ln for ln in rows_out if any(t in ln.lower() for t in terms)]
                shown = matched[:max_rows] if matched else rows_out[:max_rows]
                note = f"[SHEET: {sheet_name} | {total_rows} rows | filtered {len(matched)} matches]"
            else:
                shown = rows_out[:max_rows]
                note = f"[SHEET: {sheet_name} | {total_rows} rows | showing {min(len(rows_out), max_rows)}]"
            out_parts.append(note + "\n" + "\n".join(shown))
        return "\n\n".join(out_parts)

    def _fetch_with_retries(
        self, url: str, focus: str, max_chars: int, cache_key: Any,
        read_kwargs: Dict[str, Any],
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Read URL with one transient retry; return (resp, early_output)."""
        try:
            resp = None
            last_exc: Optional[Exception] = None
            for attempt in range(2):
                try:
                    resp = self._read_response(url, **read_kwargs)
                    last_exc = None
                    break
                except Exception as exc:
                    last_exc = exc
                    msg = str(exc).lower()
                    transient = (
                        isinstance(exc, (requests.exceptions.Timeout, requests.exceptions.ConnectionError))
                        or "timed out" in msg or "connection" in msg or "reset" in msg
                    )
                    if attempt == 0 and transient:
                        time.sleep(settings.fetch_retry_backoff_s)
                        continue
                    break
            if last_exc is not None:
                raise last_exc
            assert resp is not None
            return resp, None
        except Exception as exc:
            text_exc = str(exc).lower()
            timed_out = isinstance(exc, requests.exceptions.Timeout) or "timed out" in text_exc
            if timed_out and is_archive_mirror(url):
                self.net_policy.mirror_timeout_until = time.time() + settings.mirror_cooldown_s
            # Do NOT cache transient read/connection failures and do NOT mark
            # a host dead after a timeout: in multi-URL fetches the host is
            # clearly alive, and the model/user may legitimately retry later.
            # One quick reader-proxy fallback for blocked/JS pages (not for timeouts).
            if not timed_out and not isinstance(exc, requests.exceptions.ConnectionError):
                try:
                    jina_url = "https://r.jina.ai/" + url
                    rr = requests.get(jina_url, headers={"User-Agent": PC_UA, "Accept": "text/plain"}, timeout=(settings.reader_connect_timeout_s, settings.reader_timeout_s))
                    if rr.status_code == 200 and len(rr.text.strip()) > 150:
                        txt = f"URL: {url}\n[via reader fallback]\n\n{rr.text.strip()}"
                        txt = self._filter_focus(txt, focus, max_chars)
                        out = txt[:max_chars]
                        self.net_policy.fetch_cache[cache_key] = out
                        return None, out
                except Exception as exc:
                    log(f"_fetch_with_retries: 忽略 {type(exc).__name__}: {exc}")
            return None, f"FETCH FAILED for {url}: {type(exc).__name__}: {str(exc)[:200]}"

    def _follow_client_redirects(
        self, resp: Dict[str, Any], url: str,
    ) -> Tuple[Dict[str, Any], List[str]]:
        # Follow tiny 200 HTML shells that redirect via JS/meta-refresh (max 2
        # same-site hops). This is different from an HTTP redirect chain already
        # handled inside _read_response.
        client_redirects: List[str] = []
        for _hop in range(2):
            if resp.get("status") != 200:
                break
            ctype_try = str(resp.get("content_type") or "").lower()
            if "html" not in ctype_try and "text" not in ctype_try:
                break
            try:
                html_try = decode_bytes(resp.get("raw") or b"", ctype_try)
            except Exception:
                break
            target = extract_client_redirect(html_try, str(resp.get("final_url") or url))
            if not target or target in client_redirects:
                break
            if registrable_host(target) != registrable_host(url):
                break
            client_redirects.append(target)
            try:
                resp = self._read_response(target, timeout=settings.redirect_follow_timeout_s)
            except Exception as exc:
                log(f"client redirect fetch failed: {type(exc).__name__}: {exc}")
                break
        return resp, client_redirects

    @staticmethod
    def _is_js_shell_response(resp: Dict[str, Any]) -> bool:
        """Detect a 200 HTML shell whose visible text is tiny/script-dominated."""
        if int(resp.get("status") or 0) != 200:
            return False
        ctype = str(resp.get("content_type") or "").lower()
        raw = resp.get("raw") or b""
        if not raw:
            return False
        low_head = raw[:1200].lower()
        if "html" not in ctype and "text" not in ctype and b"<html" not in low_head and b"<body" not in low_head:
            return False
        try:
            html_text = decode_bytes(raw, ctype)
        except Exception:
            return False
        low = html_text.lower()
        markers = ("__next_data__", "ytinitialdata", "window.__initial_state__")
        has_marker = any(m in low for m in markers)
        has_script = "<script" in low
        if not has_marker and not has_script:
            return False
        script_chars = sum(len(m.group(0)) for m in re.finditer(r"(?is)<script.*?</script>", html_text))
        stripped = re.sub(r"(?is)<script.*?</script>|<style.*?</style>|<noscript.*?</noscript>", " ", html_text)
        stripped = re.sub(r"(?s)<[^>]+>", " ", stripped)
        visible = re.sub(r"\s+", " ", html_lib.unescape(stripped)).strip()
        if has_marker and len(visible) < 800:
            return True
        ratio = script_chars / max(1, len(html_text))
        if has_script and (len(visible) < 300 or ratio >= 0.35):
            return True
        return False

    def _try_browser_fallback(
        self, url: str, focus: str, max_chars: int, reason: str,
    ) -> Optional[str]:
        """Render a blocked/JS-shell page with the existing headless browser."""
        if not getattr(settings, "browser_fallback_enabled", True):
            return None
        browser = getattr(self, "browser", None)
        if browser is None:
            return None
        if self.providers.browser_fallbacks >= 2:
            log(f"browser fallback skipped: max 2 attempts reached ({reason})")
            return None
        try:
            remaining = (settings.started + settings.soft_deadline_seconds) - time.time()
        except Exception:
            remaining = 0.0
        if remaining < 15.0:
            log(f"browser fallback skipped: insufficient budget {remaining:.1f}s < 15s ({reason})")
            return None
        if not re.match(r"^https?://", str(url or ""), re.I):
            return None
        try:
            if is_private_host(url):
                return None
        except Exception:
            return None
        avail = getattr(browser, "is_available", None)
        if callable(avail):
            try:
                if not avail():
                    log(f"browser fallback unavailable: {getattr(browser, 'unavailable_reason', lambda: 'n/a')()}")
                    return None
            except Exception as exc:
                log(f"browser fallback availability check failed: {type(exc).__name__}: {exc}")
                return None
        self.providers.browser_fallbacks += 1
        try:
            raw_out = browser.execute({
                "action": "open",
                "url": url,
                "wait_ms": 600,
                "screenshot": False,
                "max_chars": min(6000, max(500, int(max_chars))),
            })
        except Exception as exc:
            log(f"browser fallback failed: {type(exc).__name__}: {exc}")
            return None
        if not isinstance(raw_out, str) or not raw_out.startswith("BROWSER OPEN ok"):
            log(f"browser fallback failed: {str(raw_out or '')[:160]}")
            return None
        final_url = url
        title = ""
        saved_html = ""
        body_lines: List[str] = []
        in_body = False
        for line in raw_out.splitlines():
            if not in_body:
                if line.startswith("final_url="):
                    final_url = line.split("=", 1)[1].strip() or url
                elif line.startswith("title="):
                    title = line.split("=", 1)[1].strip().strip("'\"")
                elif line.startswith("Saved HTML:"):
                    rest = line.split(":", 1)[1].strip()
                    saved_html = rest.split(" ", 1)[0] if rest else ""
                elif line.startswith("text_chars="):
                    in_body = True
                continue
            body_lines.append(line)
        body = "\n".join(body_lines).strip()
        if not body:
            log(f"browser fallback produced no visible text ({reason})")
            return None
        header = f"URL: {final_url}\nHTTP: 200\n"
        if title:
            header += f"Title: {title}\n"
        if saved_html:
            header += f"Saved: {saved_html}\n"
        header += f"fallback=browser reason={reason}\n"
        header += f"Full length: {len(body)} chars\n"
        out = header + "\n" + self._filter_focus(body, focus, max_chars)
        return out[: max_chars + 1200]

    def _check_fetch_status(
        self, resp: Dict[str, Any], url: str, host_key: str,
        client_redirects: List[str], cache_key: Any,
    ) -> Optional[str]:
        """Handle HTTP errors / homepage login walls; return early output if any."""
        status = int(resp.get("status") or 0)
        final_url = resp["final_url"]
        if resp.get("error") or status < 200 or status >= 300:
            err_note = str(resp.get("error") or "").strip()
            if 300 <= status < 400:
                # A single bad redirect chain must NOT mark the whole host dead:
                # OSS/CDN domains host many unrelated attachments on the same domain.
                out = (
                    f"FETCH FAILED (unresolved redirect) for {url}: {err_note or f'HTTP {status}'}\n"
                    "(redirect could not be followed to a 2xx resource; do NOT treat redirect/HTML bodies "
                    "as ciphertext or images — use the exact attachment URL from THIS task prompt or an alternate source URL.)"
                )
            else:
                if status in (401, 403, 412, 429, 451):
                    self.net_policy.dead_hosts[host_key] = time.time() + settings.dead_host_cooldown_s
                elif status >= 500 or status == 0:
                    self.net_policy.host_failure_counts[host_key] = self.net_policy.host_failure_counts.get(host_key, 0) + 1
                    if self.net_policy.host_failure_counts[host_key] >= 2:
                        self.net_policy.dead_hosts[host_key] = time.time() + settings.dead_host_cooldown_s
                if err_note and status < 200:
                    out = f"FETCH FAILED for {url}: {err_note} (HTTP {status})\n(do not treat as task content)"
                else:
                    out = f"HTTP {status} for {final_url}\n(blocked/not found; try another source or search result)"
            if client_redirects:
                out += "\n(client redirect: " + " -> ".join(client_redirects) + ")"
            self.net_policy.fetch_cache[cache_key] = out
            return out
        self.net_policy.host_failure_counts[host_key] = 0
        if host_key in self.net_policy.dead_hosts:
            self.net_policy.dead_hosts.pop(host_key, None)
        _tc = getattr(self, "_host_timeout_counts", None)
        if isinstance(_tc, dict) and host_key in _tc:
            _tc[host_key] = 0
        req_path = urlparse(url).path.strip("/")
        fin_path = urlparse(final_url).path.strip("/")
        if req_path and not fin_path:
            # Requested a specific page but landed on the site homepage — usually
            # a login wall / anti-bot redirect. Don't waste more rounds here.
            self.net_policy.dead_hosts[host_key] = time.time() + settings.dead_host_cooldown_s
            out = (
                f"FETCH BLOCKED for {url}: redirected to homepage ({final_url}) — likely login wall or "
                "anti-bot redirect. Do not retry this domain; use another source, a cached mirror, or "
                "search exact phrases/IDs and read snippets."
            )
            self.net_policy.fetch_cache[cache_key] = out
            return out
        return None

    def _render_fetch_content(
        self, header: str, final_url: str, ctype: str, raw: bytes,
        focus: str, max_chars: int, low_url: str, host_key: str,
    ) -> str:
        """Render the fetched payload (image/PDF/XLSX/CSV/JSON/text/HTML)."""
        is_pdf = ("pdf" in ctype) or low_url.split("?")[0].endswith(".pdf") or raw[:5] == b"%PDF-"
        is_xlsx = ("spreadsheet" in ctype or "excel" in ctype) or low_url.split("?")[0].endswith((".xlsx", ".xlsm"))
        is_csv = ("csv" in ctype) or low_url.split("?")[0].endswith((".csv", ".tsv"))
        is_json = ("json" in ctype) or low_url.split("?")[0].endswith(".json")
        is_zip = raw[:4] == b"PK\x03\x04" and low_url.split("?")[0].endswith(".zip")
        img_exts = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff")
        is_image = ctype.startswith("image/") or low_url.split("?")[0].endswith(img_exts)
        try:
            if is_image:
                fmt_ext_map = {
                    "JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif",
                    "BMP": ".bmp", "TIFF": ".tiff",
                }
                ext = ""
                dims = ""
                try:
                    from PIL import Image  # type: ignore
                    with Image.open(io.BytesIO(raw)) as im:
                        fmt = str(im.format or "").upper()
                        dims = f"{im.width}x{im.height}"
                        im.verify()
                    ext = fmt_ext_map.get(fmt) or (("." + fmt.lower()) if fmt else "")
                except Exception as exc:
                    log(f"_render_fetch_content: image decode check failed: {type(exc).__name__}")
                    ext = ""
                header += f"Content-Type: {ctype or 'image'}\n"
                if not ext or not dims:
                    # Never save an undecodable payload as an .img fake picture or
                    # claim that an image was saved successfully.
                    out = (
                        header
                        + "\nERROR: URL/Content-Type looked like an image, but the body is NOT a valid image "
                        + f"({len(raw)} bytes; likely an HTML error/redirect page, anti-bot page, or expired signed URL). "
                        + "Nothing was saved as an image. Do NOT treat this content as ciphertext or image data. "
                        + "Re-copy the exact attachment URL from THIS task prompt (check it has not expired) or find another source."
                    )
                    return out[: max_chars + 1200]
                saved = self._save_download(final_url, raw, ext)
                if saved:
                    header += f"Saved: {saved}\n"
                header += f"Image size: {dims}\n"
                out = (
                    header
                    + "\n(Image binary saved, not shown as text. Inspect it with run_python: "
                    + "`import ocr; print(ocr.ocr_image('<saved path>'))` for screenshot text, "
                    + "`import chart; print(chart.analyze_chart('<saved path>'))` for line charts, "
                    + "or PIL/numpy pixel analysis for custom chart/curve checks.)"
                )
            elif is_pdf:
                looks_like_pdf = raw[:5] == b"%PDF-"
                text = self._extract_pdf(raw)
                saved = self._save_download(final_url, raw, ".pdf")
                if saved:
                    header += f"Saved: {saved}\n"
                if not looks_like_pdf:
                    header += "(WARNING: response does not start with %PDF- magic bytes; likely an HTML error/redirect page, not a real PDF.)\n"
                if not text.strip():
                    out = header + "(PDF had no extractable text; it may be scanned or invalid — verify Saved file starts with %PDF- before treating it as a document.)"
                else:
                    out = header + "\n" + self._filter_focus(text, focus, max_chars)
            elif is_xlsx or is_zip:
                text = self._xlsx_preview(raw, focus=focus)
                saved = self._save_download(final_url, raw, ".xlsx")
                if saved:
                    header += f"Saved: {saved}\n"
                if text:
                    out = header + "\n" + text[:max_chars]
                else:
                    saved_html = self._save_download(final_url, raw, ".bin")
                    out = header + f"(Unsupported binary file; saved at {saved_html or 'n/a'})"
            elif is_csv:
                text = decode_bytes(raw, ctype)
                saved = self._save_download(final_url, raw, ".csv")
                if saved:
                    header += f"Saved: {saved}\n"
                preview, _ = self._csv_preview(text, focus)
                out = header + "\n" + preview[:max_chars]
            elif is_json:
                text = decode_bytes(raw, ctype)
                try:
                    obj = json.loads(text)
                    pretty = json.dumps(obj, ensure_ascii=False, indent=1)
                except Exception:
                    pretty = text
                saved = self._save_download(final_url, raw, ".json")
                if saved:
                    header += f"Saved: {saved}\n"
                out = header + "\n" + self._filter_focus(pretty, focus, max_chars)
            elif not self._is_probably_text_payload(ctype, low_url, raw):
                saved, bin_ext = self._save_binary_payload(final_url, ctype, raw)
                header += f"Content-Type: {ctype or 'application/octet-stream'}\n"
                if saved:
                    header += f"Saved: {saved}\n"
                header += (
                    f"(kind=binary, raw bytes saved intact, {len(raw)} bytes; not decoded as text. "
                    f"First {min(32, len(raw))} bytes hex: {raw[:32].hex()}\n"
                    f"Read raw bytes in Python with: open({saved!r}, 'rb').read() — do NOT read as utf-8 text.)"
                )
                out = header
            else:
                out = self._render_text_or_html(header, final_url, ctype, raw, focus, max_chars, host_key)
        except Exception as exc:
            out = header + f"(extract failed: {type(exc).__name__}: {str(exc)[:200]})"
        return out

    @staticmethod
    def _is_probably_text_payload(ctype: str, low_url: str, raw: bytes) -> bool:
        """Distinguish text/structured payloads from raw binary attachments."""
        ctype_l = (ctype or "").lower()
        path_part = low_url.split("?", 1)[0].split("#", 1)[0]
        _, ext = os.path.splitext(path_part)
        if not raw:
            return True
        if any(tok in ctype_l for tok in ("octet-stream", "zip", "gzip", "compress", "x-rar", "x-7z", "x-tar", "pdf")):
            return False
        if ctype_l.startswith(("audio/", "video/", "font/")):
            return False
        if ext in (".bin", ".dat", ".enc", ".cipher", ".key", ".exe", ".dll", ".so", ".wasm", ".img"):
            return False
        if ext in (".txt", ".md", ".html", ".htm", ".py", ".js", ".css", ".csv", ".tsv", ".json", ".xml"):
            return True
        if ctype_l.startswith("text/") or any(tok in ctype_l for tok in ("json", "xml", "javascript", "x-www-form-urlencoded")) or "charset=" in ctype_l:
            return True
        sample = raw[:4096]
        if b"\x00" in sample:
            return False
        ctrl = sum(1 for b in sample if b < 32 and b not in (9, 10, 11, 12, 13))
        return (ctrl / max(1, len(sample))) <= 0.03

    def _save_binary_payload(self, final_url: str, ctype: str, raw: bytes) -> Tuple[str, str]:
        path_part = urlparse(final_url).path.lower()
        _, ext = os.path.splitext(path_part)
        safe_binary_exts = {".bin", ".img", ".dat", ".enc", ".cipher", ".key", ".raw"}
        chosen_ext = ext if ext in safe_binary_exts else ".bin"
        saved = self._save_download(final_url, raw, chosen_ext)
        return saved, chosen_ext

    def _render_text_or_html(
        self, header: str, final_url: str, ctype: str, raw: bytes,
        focus: str, max_chars: int, host_key: str,
    ) -> str:
        html_text = decode_bytes(raw, ctype)
        if "html" not in ctype and "<html" not in html_text[:1000].lower() and "<body" not in html_text[:1000].lower():
            # Preserve the exact plain-text content (including blank
            # lines/whitespace) so returned length and counts match
            # the saved file; clean_inline is only for HTML text.
            text = html_text
            # Save the complete plain-text response so long files can
            # be counted/parsed with run_python instead of relying on
            # the truncated display preview.
            saved = self._save_download(final_url, raw, ".txt")
            if saved:
                header += f"Saved: {saved}\n"
            header += f"Full length: {len(html_text)} chars\n"
            return header + "\n" + self._filter_focus(text, focus, max_chars)
        title, main_text, table_count = self._html_to_text(html_text)
        header += f"Title: {title}\n"
        header += f"Full length: {len(html_text)} chars\n"
        # Save HTML for optional Python parsing (tables, links,
        # embedded JSON such as ytInitialData / __NEXT_DATA__).
        saved = self._save_download(final_url, raw, ".html")
        if saved:
            header += f"Saved: {saved}\n"
        img_urls = self._html_image_urls(html_text, final_url)
        if img_urls:
            header += f"Image URLs ({len(img_urls)}): " + " | ".join(img_urls) + "\n"
            header += "(Fetch an image URL with web_fetch to download it, then inspect with run_python OCR/PIL.)\n"
            header += _html_image_variants_hint()
        if table_count > 0:
            header += f"(tables on page: {table_count})\n"
        span_hint = date_span_hint(main_text)
        if span_hint:
            header += span_hint
        body = main_text
        visible_body = re.sub(r"\s+", "", body)
        visible_len = len(visible_body)
        page_hash = hashlib.sha1(visible_body.encode("utf-8", "replace")).hexdigest()
        if visible_len < 220:
            header += "(page text is very short; likely JS-rendered or blocked. If the saved HTML contains embedded data such as var data/__NEXT_DATA__/ytInitialData/window.__INITIAL_STATE__/application/ld+json, parse the Saved file with run_python.)\n"
            first_url = self.net_policy.seen_short_pages.get(page_hash)
            if first_url and first_url != final_url:
                header += (
                    f"(identical short/JS-shell HTML was already fetched at {first_url}; "
                    "stop fetching more pages on this template/domain — go to search snippets, "
                    "an alternate source, or report unavailable.)\n"
                )
                self.net_policy.dead_hosts[host_key] = time.time() + settings.dead_host_cooldown_s
            else:
                self.net_policy.seen_short_pages[page_hash] = final_url
        return header + "\n" + self._filter_focus(body, focus, max_chars)

    def fetch_one(
        self, url: str, focus: str = "", max_chars: int = settings.max_fetch_chars,
        post_data: Optional[Any] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> str:
        url = html_lib.unescape((url or "").strip())
        if url.startswith("//"):
            url = "https:" + url
        if not re.match(r"^https?://", url):
            return f"ERROR: invalid URL: {url[:120]}"
        if is_private_host(url):
            return "ERROR: private/local URLs are not allowed."
        max_chars = max(1500, min(200000, int(max_chars or settings.max_fetch_chars)))
        post_key = json.dumps(post_data, sort_keys=True, ensure_ascii=False) if post_data is not None else ""
        headers_key = json.dumps(headers or {}, sort_keys=True, ensure_ascii=False) if headers else ""
        cache_key = (url, focus, max_chars, post_key, headers_key)
        if cache_key in self.net_policy.fetch_cache:
            return self.net_policy.fetch_cache[cache_key]
        host_key = registrable_host(url)
        if self.net_policy.dead_hosts.get(host_key, 0) > time.time():
            out = (
                f"FETCH SKIPPED for {url}: domain {host_key} already timed out/was blocked in this task. "
                "Do not retry this site; use another source or a search snippet."
            )
            self.net_policy.fetch_cache[cache_key] = out
            return out
        if self.net_policy.mirror_timeout_until > time.time() and is_archive_mirror(url):
            out = (
                f"FETCH SKIPPED for {url}: an archive/mirror copy already timed out in this task. "
                "Do not try another archive host; use search snippets or another independent source."
            )
            self.net_policy.fetch_cache[cache_key] = out
            return out
        read_kwargs: Dict[str, Any] = {"timeout": 14.0}
        if post_data is not None:
            read_kwargs["post_data"] = post_data
        if headers:
            read_kwargs["headers"] = headers
        resp, early_out = self._fetch_with_retries(url, focus, max_chars, cache_key, read_kwargs)
        if early_out is not None:
            return early_out
        assert resp is not None
        resp, client_redirects = self._follow_client_redirects(resp, url)
        early = self._check_fetch_status(resp, url, host_key, client_redirects, cache_key)
        if early is not None:
            if int(resp.get("status") or 0) in (403, 412, 451):
                fb = self._try_browser_fallback(
                    url, focus, max_chars, f"http_{int(resp.get('status') or 0)}",
                )
                if fb is not None:
                    self.net_policy.dead_hosts.pop(host_key, None)
                    self.net_policy.fetch_cache[cache_key] = fb
                    return fb
            return early
        if self._is_js_shell_response(resp):
            duplicate_shell = False
            try:
                _shell_html = decode_bytes(resp.get("raw") or b"", str(resp.get("content_type") or ""))
                _, _shell_text, _ = self._html_to_text(_shell_html)
                _visible = re.sub(r"\s+", "", _shell_text)
                _page_hash = hashlib.sha1(_visible.encode("utf-8", "replace")).hexdigest()
                _first_url = self.net_policy.seen_short_pages.get(_page_hash)
                if _first_url and _first_url != resp.get("final_url"):
                    duplicate_shell = True
                elif len(_visible) < 220:
                    self.net_policy.seen_short_pages[_page_hash] = str(resp.get("final_url") or url)
            except Exception:
                duplicate_shell = False
            if not duplicate_shell:
                fb = self._try_browser_fallback(url, focus, max_chars, "js_shell")
                if fb is not None:
                    self.net_policy.fetch_cache[cache_key] = fb
                    return fb
        status = resp["status"]
        final_url = resp["final_url"]
        ctype = resp["content_type"]
        raw = resp["raw"]
        low_url = final_url.lower()
        header = f"URL: {final_url}\nHTTP: {status}\n"
        if client_redirects:
            header += "Client redirect: " + " -> ".join(client_redirects) + "\n"
        out = self._render_fetch_content(
            header, final_url, ctype, raw, focus, max_chars, low_url, host_key,
        )
        out = out[: max_chars + 1200]
        self.net_policy.fetch_cache[cache_key] = out
        return out

    def web_fetch(self, args: Dict[str, Any]) -> str:
        urls: List[str] = []
        if isinstance(args.get("urls"), list):
            urls.extend(str(u).strip() for u in args["urls"] if str(u).strip())
        if args.get("url"):
            urls.insert(0, str(args["url"]).strip())
        urls = list(dict.fromkeys(u for u in urls if u))[:8]
        if not urls:
            return "ERROR: web_fetch requires 'url' or 'urls'."
        focus = str(args.get("focus") or "").strip()
        max_chars = int(args.get("max_chars") or settings.max_fetch_chars)
        post_data = args.get("post_data")
        headers = args.get("headers") if isinstance(args.get("headers"), dict) else None
        if post_data is not None and not isinstance(post_data, (dict, str)):
            post_data = json.dumps(post_data, ensure_ascii=False)
        if len(urls) == 1:
            if post_data is None and not headers:
                return self.fetch_one(urls[0], focus, max_chars)
            return self.fetch_one(urls[0], focus, max_chars, post_data=post_data, headers=headers)
        # Novelty is judged against URLs printed by earlier tool results, so
        # hand-typed subdomains can be flagged before they waste a whole batch.
        novel = [not self.is_seen_url(u) for u in urls]
        ex = ThreadPoolExecutor(max_workers=min(8, len(urls)))
        parts: List[str] = [""] * len(urls)
        try:
            batch_budget = max(0.5, min(40.0, float(os.environ.get("HB_FETCH_BATCH_BUDGET_S", "22") or "22")))
        except ValueError:
            batch_budget = 22.0
        try:
            if post_data is None and not headers:
                futs = [ex.submit(self.fetch_one, u, focus, max_chars) for u in urls]
            else:
                futs = [ex.submit(self.fetch_one, u, focus, max_chars, post_data, headers) for u in urls]
            done_futs, pending_futs = futures_wait(futs, timeout=batch_budget)
            for i, f in enumerate(futs):
                if f in done_futs:
                    try:
                        parts[i] = str(f.result() or "")
                    except Exception as exc:
                        parts[i] = f"FETCH FAILED (error for {urls[i]}): {type(exc).__name__}: {str(exc)[:160]}"
                else:
                    parts[i] = (
                        f"FETCH FAILED (batch wall timeout after {batch_budget:.0f}s for {urls[i]}); "
                        "do not immediately retry the same URL in a batch"
                    )
            for f in pending_futs:
                f.cancel()
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
        receipts = [_parse_fetch_receipt(part, u) for part, u in zip(parts, urls)]
        ok_count = sum(1 for r in receipts if r["ok"])
        failed_count = len(receipts) - ok_count
        unseen_count = sum(1 for n in novel if n)
        receipt_lines = [f"BATCH_SUMMARY ok={ok_count}/{len(receipts)} failed={failed_count} new_unseen={unseen_count}"]
        for r, is_novel in zip(receipts, novel):
            tag = "NEW_URL_NOT_IN_TRANSCRIPT " if is_novel else ""
            st = str(r["status"])
            detail = f"{r['saved']}" if r["saved"] else ("ok" if r["ok"] else "no page saved")
            title_part = f" title={r['title']}" if r["title"] else ""
            receipt_lines.append(f"[{st}] {tag}{r['url']} saved={detail}{title_part}".rstrip())
        if failed_count:
            receipt_lines.append(
                "ACTION: failed URLs above were NOT saved; copy exact links from the source page HTML "
                "or earlier tool output and retry only the missing ones before counting/finalizing."
            )
        summary = "\n".join(receipt_lines)
        # Keep the per-page Saved:/Full length headers even when several long
        # pages are fetched together; the receipt table always stays first.
        body = ("\n\n" + ("=" * 70) + "\n\n").join(parts)
        limit = settings.max_tool_result_chars * 8
        combined = summary + "\n\n" + ("=" * 70) + "\n\n" + body
        if len(combined) > limit:
            room = max(0, limit - len(summary) - 240)
            tail_note = "\n...[batch page bodies truncated; receipt table above lists every URL/status/save path]"
            combined = summary + "\n\n" + ("=" * 70) + "\n\n" + body[:room] + tail_note
        return combined

    def web_links(self, args: Dict[str, Any]) -> str:
        url = str(args.get("url") or "").strip()
        if not re.match(r"^https?://", url):
            return "ERROR: web_links requires an http(s) url."
        pattern = str(args.get("pattern") or "").strip()
        max_results = min(80, max(5, int(args.get("max_results") or 40)))
        try:
            resp = self._read_response(url, timeout=settings.web_links_timeout_s)
        except Exception as exc:
            return f"FETCH FAILED for {url}: {type(exc).__name__}: {str(exc)[:160]}"
        if resp["status"] >= 400:
            return f"HTTP {resp['status']} for {url}"
        html_text = decode_bytes(resp["raw"], resp["content_type"])
        soup = BeautifulSoup(html_text, "lxml")
        seen = set()
        out: List[str] = []
        rx = None
        if pattern:
            try:
                rx = re.compile(pattern, re.I)
            except Exception:
                rx = None
        for a in soup.select("a[href]"):
            href = html_lib.unescape(a.get("href") or "").strip()
            if not href or href.startswith(("javascript:", "mailto:", "tel:")):
                continue
            full = urljoin(resp["final_url"], href)
            if not full.startswith(("http://", "https://")):
                continue
            text = clean_inline(a.get_text(" ", strip=True) or a.get("title") or "")[:140]
            if rx is not None:
                if not (rx.search(full) or rx.search(text)):
                    continue
            elif pattern and pattern.lower() not in (full + " " + text).lower():
                continue
            if full in seen:
                continue
            seen.add(full)
            out.append(f"- {text or '(no text)'} | {full}")
            if len(out) >= max_results:
                break
        if not out:
            return f"No links found on {resp['final_url']} (filter={pattern!r})."
        return f"Links from {resp['final_url']}:\n" + "\n".join(out)

    def _crawl_fetch_page(self, page_url: str, deadline: float) -> Dict[str, Any]:
        """Fetch one page, retrying transient failures/timeouts once."""
        last: Dict[str, Any] = {}
        for attempt in range(2):
            try:
                # Keep read timeout >=8s (connect timeout stays 3s in
                # _read_response); a 3s read timeout drops healthy slow pages.
                remaining = max(8.0, min(10.0, deadline - time.time()))
                last = self._read_response(page_url, timeout=remaining) or {}
            except Exception as exc:  # noqa: BLE001 - keep crawl alive
                last = {
                    "status": 0, "final_url": page_url, "content_type": "", "raw": b"",
                    "error": f"{type(exc).__name__}: {str(exc)[:120]}",
                }
            status = int(last.get("status") or 0)
            raw = last.get("raw") or b""
            if status == 200 and raw:
                return last
            if status not in (0, 429, 500, 502, 503, 504) or (status == 200 and not raw):
                if status == 200 and not raw:
                    last["status"] = 0
                    last["error"] = last.get("error") or "empty response body"
                else:
                    return last
            if attempt == 0:
                time.sleep(0.2)
        return last

    def _crawl_process_wave(
        self, batch: List[str], fetched: List[Dict[str, Any]], state: Dict[str, Any],
        crawl_dir: Path, start_host: str, same_domain: bool,
        url_pattern: Any, skip_ext: Any, max_pages: int,
    ) -> Tuple[List[str], List[str]]:
        pages_saved = int(state["pages_saved"])
        dropped_links = int(state["dropped_links"])
        queue = state["queue"]
        seen_urls = state["seen_urls"]
        discovered = state["discovered"]
        matched_urls = state["matched_urls"]
        index_rows = state["index_rows"]
        titles = state["titles"]
        failed_urls = state["failed_urls"]
        wave_priority: List[str] = []
        wave_normal: List[str] = []
        for page_url, resp in zip(batch, fetched):
            if pages_saved >= max_pages:
                break
            status = int(resp.get("status") or 0)
            final_url = str(resp.get("final_url") or page_url)
            ctype = str(resp.get("content_type") or "")
            raw = resp.get("raw") or b""
            title = ""
            if status == 200 and raw:
                html_text = decode_bytes(raw, ctype)
                soup = None
                try:
                    soup = BeautifulSoup(html_text, "lxml")
                    if soup.title:
                        title = clean_inline(soup.title.get_text(" ", strip=True))[:300]
                except Exception:
                    soup = None
                pages_saved += 1
                page_path = crawl_dir / f"page_{pages_saved:03d}.html"
                try:
                    page_path.write_bytes(raw)
                except Exception as exc:
                    log(f"crawl write failed: {type(exc).__name__}: {exc}")
                titles.append(title)
                index_rows.append({
                    "url": final_url,
                    "title": title,
                    "status": status,
                    "len": len(raw),
                    "hash": hashlib.sha1(raw).hexdigest(),
                    "file": page_path.name,
                })
                if soup is not None:
                    for a in soup.select("a[href]"):
                        href = html_lib.unescape(a.get("href") or "").strip()
                        if not href or href.startswith(("javascript:", "mailto:", "tel:", "#")):
                            continue
                        full = urljoin(final_url, href)
                        full = full.split("#", 1)[0]
                        if not full.startswith(("http://", "https://")):
                            continue
                        if skip_ext.search(urlparse(full).path or ""):
                            continue
                        if same_domain and registrable_host(full) != start_host:
                            continue
                        if url_pattern is not None and not url_pattern.search(full):
                            continue
                        if full in seen_urls:
                            continue
                        seen_urls.add(full)
                        discovered.add(full)
                        if url_pattern is not None:
                            matched_urls.add(full)
                        if len(queue) + len(wave_priority) + len(wave_normal) < 500:
                            link_text = clean_inline(a.get_text(" ", strip=True) or a.get("title") or "")
                            if _is_pagination_link(full, link_text):
                                wave_priority.append(full)
                            else:
                                wave_normal.append(full)
                        else:
                            dropped_links += 1
            else:
                failed_urls.append(page_url)
                index_rows.append({
                    "url": final_url,
                    "title": "",
                    "status": status,
                    "len": len(raw),
                    "hash": hashlib.sha1(raw).hexdigest() if raw else "",
                    "error": str(resp.get("error") or "fetch failed"),
                    "retryable": True,
                })
        state["pages_saved"] = pages_saved
        state["dropped_links"] = dropped_links
        return wave_priority, wave_normal


    def _format_crawl_summary(
        self, crawl_dir: Path, titles: List[str], failed_urls: List[str],
        queue: List[str], cursor: int, dropped_links: int, pages_saved: int,
        matched_urls: set, url_pattern: Any, discovered: set,
    ) -> str:
        try:
            rel_dir = str(crawl_dir.relative_to(self.workspace.root)).replace("\\", "/")
        except Exception:
            rel_dir = str(crawl_dir)
        title_preview = json.dumps(titles[:10], ensure_ascii=False)
        failed = len(failed_urls)
        matched = len(matched_urls) if url_pattern is not None else pages_saved
        pending = max(0, len(queue) - cursor) + dropped_links + failed
        limit_reached = bool(pending > 0)
        next_candidates: List[str] = []
        for u in failed_urls + queue[cursor:]:
            if u not in next_candidates:
                next_candidates.append(u)
        next_preview = json.dumps(next_candidates[:5], ensure_ascii=False)
        out = (
            f"pages={pages_saved} links={len(discovered)} "
            f"limit_reached={str(limit_reached).lower()} pending={pending} "
            f"failed={failed} matched={matched} "
            f"saved={rel_dir} titles={title_preview} next={next_preview}"
        )
        if failed:
            out += (
                f" RETRY: {failed} page(s) failed to fetch (see status=0/error records in index.json); "
                "retry the failed URL(s) in next=[] or via web_fetch before concluding."
            )
        if limit_reached:
            out += (
                f" NEXT: limit reached with {pending} pending page(s); inspect index.json, then "
                "continue crawling (with url_pattern/max_pages) or fetching the remaining pages before finalizing."
            )
        return out

    def crawl(self, args: Dict[str, Any]) -> str:
        """Breadth-first same-domain crawl with bounded concurrency and disk index.

        Saves raw pages under downloads/crawl_<hash>/page_001.html... and an
        index.json (url/title/status/len/hash) so the model can parse pages
        with run_python instead of issuing many one-off web_fetch calls.
        """
        start = html_lib.unescape(str(args.get("url") or "").strip())
        if start.startswith("//"):
            start = "https:" + start
        if not re.match(r"^https?://", start):
            return "ERROR: crawl requires an http(s) url."
        if is_private_host(start):
            return "ERROR: private/local URLs are not allowed."
        try:
            raw_pages = int(args.get("max_pages") or 20)
        except Exception:
            raw_pages = 20
        max_pages = max(1, min(50, raw_pages))
        same_raw = args.get("same_domain", True)
        same_domain = str(same_raw).strip().lower() not in ("0", "false", "no") if not isinstance(same_raw, bool) else same_raw
        pattern_raw = str(args.get("url_pattern") or "").strip()
        url_pattern = None
        if pattern_raw:
            try:
                url_pattern = re.compile(pattern_raw)
            except re.error as exc:
                return f"ERROR: crawl invalid url_pattern regex: {exc}"
        start_host = registrable_host(start)
        deadline = time.time() + 60.0
        crawl_dir = self.workspace.downloads / ("crawl_" + hashlib.sha1(start.encode("utf-8", "replace")).hexdigest()[:8])
        try:
            crawl_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            return f"ERROR: cannot create crawl directory: {exc}"
        if url_pattern is not None and not url_pattern.search(start):
            try:
                (crawl_dir / "index.json").write_text("[]", encoding="utf-8")
            except Exception as exc:
                log(f"crawl: 忽略 {type(exc).__name__}: {exc}")
            empty_next = json.dumps([], ensure_ascii=False)
            try:
                rel_early = str(crawl_dir.relative_to(self.workspace.root)).replace("\\", "/")
            except Exception:
                rel_early = str(crawl_dir)
            return (
                "pages=0 links=0 limit_reached=false pending=0 failed=0 matched=0 "
                f"saved={rel_early} titles=[] next={empty_next} "
                "NOTE: start URL did not match url_pattern; adjust the start URL or regex."
            )
        queue: List[str] = [start]
        seen_urls = {start}
        discovered: set = set()
        matched_urls: set = {start} if url_pattern is not None else set()
        index_rows: List[Dict[str, Any]] = []
        titles: List[str] = []
        pages_saved = 0
        cursor = 0
        dropped_links = 0
        failed_urls: List[str] = []
        state: Dict[str, Any] = {
            "queue": queue, "seen_urls": seen_urls, "discovered": discovered,
            "matched_urls": matched_urls, "index_rows": index_rows, "titles": titles,
            "pages_saved": 0, "dropped_links": 0, "failed_urls": failed_urls,
        }
        skip_ext = re.compile(r"\.(?:jpe?g|png|gif|webp|svg|ico|css|js|mjs|woff2?|ttf|mp4|mp3|avi|zip|rar|7z|pdf)(?:$|\?)", re.I)
        while cursor < len(queue) and pages_saved < max_pages and time.time() < deadline:
            remaining_slots = max_pages - pages_saved
            remaining_time = deadline - time.time()
            if remaining_time <= 0.5:
                break
            wave_size = min(6, remaining_slots, len(queue) - cursor)
            if wave_size <= 0:
                break
            batch = queue[cursor:cursor + wave_size]
            cursor += wave_size
            ex = ThreadPoolExecutor(max_workers=min(6, len(batch)))
            try:
                futs = [ex.submit(self._crawl_fetch_page, p, deadline) for p in batch]
                wave_timeout = max(1.0, min(26.0, deadline - time.time() + 2.0))
                done_futs, _pending_futs = futures_wait(futs, timeout=wave_timeout)
                fetched = []
                for p, f in zip(batch, futs):
                    if f in done_futs:
                        try:
                            fetched.append(f.result())
                            continue
                        except Exception:
                            pass
                    fetched.append({
                        "status": 0, "final_url": p, "content_type": "", "raw": b"",
                        "error": "crawl wave deadline exceeded",
                    })
            finally:
                ex.shutdown(wait=False, cancel_futures=True)
            wave_priority, wave_normal = self._crawl_process_wave(
                batch, fetched, state, crawl_dir, start_host, same_domain,
                url_pattern, skip_ext, max_pages,
            )
            pages_saved = int(state["pages_saved"])
            if wave_priority:
                # Pagination/next-page links jump ahead of any previously
                # queued non-pagination pages so lists/archives are covered
                # before draining unrelated detail links.
                queue[cursor:cursor] = wave_priority
            if wave_normal:
                queue.extend(wave_normal)
        pages_saved = int(state["pages_saved"])
        dropped_links = int(state["dropped_links"])
        try:
            (crawl_dir / "index.json").write_text(
                json.dumps(index_rows, ensure_ascii=False, indent=2), encoding="utf-8",
            )
        except Exception as exc:
            log(f"crawl index write failed: {type(exc).__name__}: {exc}")
        return self._format_crawl_summary(
            crawl_dir, titles, failed_urls, queue, cursor, dropped_links,
            pages_saved, matched_urls, url_pattern, discovered,
        )
