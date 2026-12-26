"""Headless browser tool backed by Playwright (optional dependency).

The tool is intentionally defensive:
  * every navigation goes through the same SSRF private-host guard as net.py
    (including in-page subresource requests via route interception);
  * non-http(s) URLs are rejected except ``data:`` URLs and ``file://`` pages
    located inside the task workspace (used by offline tests/fixtures);
  * when Playwright or a Chromium executable is missing, calls return
    ``ERROR: browser unavailable ...`` instead of crashing or retrying.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import unquote, urlparse

from .config import log, settings
from .net import PC_UA, is_private_host


class BrowserUnavailable(RuntimeError):
    """Raised when Playwright/browser binaries are not usable in this host."""


def find_browser_executable() -> str:
    """Return an explicit Chromium/Chrome executable path, if one exists."""
    explicit = (os.environ.get("HB_BROWSER_EXECUTABLE") or "").strip()
    if explicit and os.path.isfile(explicit):
        return explicit
    candidates: List[Path] = []
    local = os.environ.get("LOCALAPPDATA") or ""
    if local:
        base = Path(local) / "ms-playwright"
        if base.is_dir():
            # Prefer the newer full Chromium build, then headless shell.
            for pattern in ("chromium-*/chrome-win*/chrome.exe", "chromium_headless_shell-*/chrome-headless-shell-win*/chrome-headless-shell.exe"):
                try:
                    candidates.extend(sorted(base.glob(pattern), reverse=True))
                except OSError:
                    pass
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    for candidate in (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome",
    ):
        if os.path.isfile(candidate):
            return candidate
    return ""


def _safe_slug(value: str) -> str:
    digest = hashlib.sha1((value or "").encode("utf-8", "replace")).hexdigest()[:10]
    return digest


class BrowserService:
    """Persistent headless-browser session attached to a ToolExecutor."""

    MAX_HTML_CHARS = 2_000_000
    MAX_TEXT_CHARS = 6000
    NAV_TIMEOUT_MS = 20_000
    ACTION_TIMEOUT_MS = 8_000
    MAX_WAIT_MS = 10_000

    def __init__(self, owner: Any) -> None:
        self.owner = owner
        self._pw_cm: Any = None
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._counter = 0
        self._blocked_requests = 0

    @property
    def root(self) -> Path:
        return Path(self.owner.root).resolve()

    @property
    def downloads(self) -> Path:
        return self.root / "downloads"

    # ------------------------------------------------------------------
    # availability
    # ------------------------------------------------------------------
    def unavailable_reason(self) -> str:
        if not getattr(settings, "browser_tool_enabled", True):
            return "browser tool disabled by HB_BROWSER=0"
        try:
            import playwright.sync_api  # type: ignore  # noqa: F401
        except Exception as exc:
            return f"playwright python package not installed ({type(exc).__name__})"
        return ""

    def is_available(self) -> bool:
        return not self.unavailable_reason()

    def close(self) -> None:
        for attr in ("_context", "_browser"):
            obj = getattr(self, attr, None)
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass
                setattr(self, attr, None)
        if self._pw_cm is not None:
            try:
                self._pw_cm.__exit__(None, None, None)
            except Exception:
                pass
            self._pw_cm = None
            self._pw = None
        self._page = None

    # ------------------------------------------------------------------
    # URL policy
    # ------------------------------------------------------------------
    def _validate_url(self, url: str) -> str:
        raw = str(url or "").strip()
        if not raw:
            return "ERROR: url required."
        low = raw.lower()
        if low.startswith("data:"):
            if not low.startswith("data:text/html"):
                return "ERROR: browser only allows data:text/html URLs (not arbitrary data schemes)."
            return ""
        if low.startswith("about:blank"):
            return ""
        if low.startswith("file:"):
            try:
                parsed = urlparse(raw)
                raw_path = unquote(parsed.path)
                # On Windows file:///C:/x yields path "/C:/x"; strip the leading slash.
                if re.match(r"^/[A-Za-z]:", raw_path):
                    raw_path = raw_path[1:]
                target = Path(raw_path).resolve()
                if target != self.root and self.root not in target.parents:
                    return "ERROR: browser blocked file URL outside the task workspace."
                if not target.is_file():
                    return f"ERROR: local fixture not found: {target.name}"
                return ""
            except Exception as exc:
                return f"ERROR: invalid file URL ({type(exc).__name__})."
        if not re.match(r"^https?://", raw, re.I):
            return "ERROR: browser only supports http(s), data:text/html, about:blank and workspace file URLs."
        try:
            if is_private_host(raw):
                return "ERROR: browser blocked private/local URL by SSRF policy."
        except Exception:
            return "ERROR: browser blocked URL (SSRF check failed)."
        return ""

    def _route_handler(self, route: Any) -> None:
        req = getattr(route, "request", None)
        url = str(getattr(req, "url", "") or "")
        low = url.lower()
        if low.startswith(("data:", "about:", "blob:")):
            try:
                route.continue_()
            except Exception:
                pass
            return
        if low.startswith("http://") or low.startswith("https://"):
            try:
                blocked = is_private_host(url)
            except Exception:
                blocked = True
            if blocked:
                self._blocked_requests += 1
                try:
                    route.abort()
                except Exception:
                    pass
                return
        try:
            route.continue_()
        except Exception:
            pass

    def _ensure_page(self) -> Any:
        reason = self.unavailable_reason()
        if reason:
            raise BrowserUnavailable(reason)
        if self._page is not None:
            try:
                if not self._page.is_closed():
                    return self._page
            except Exception:
                self._page = None
        try:
            from playwright.sync_api import sync_playwright  # type: ignore
        except Exception as exc:
            raise BrowserUnavailable(f"playwright import failed ({type(exc).__name__})") from exc
        try:
            self._pw_cm = sync_playwright()
            self._pw = self._pw_cm.__enter__()
            executable = find_browser_executable()
            launch_kwargs: Dict[str, Any] = {
                "headless": True,
                "args": ["--disable-dev-shm-usage", "--no-sandbox"],
            }
            if executable:
                launch_kwargs["executable_path"] = executable
            try:
                self._browser = self._pw.chromium.launch(**launch_kwargs)
            except Exception:
                # Retry once without the explicit executable (Playwright's bundled browser).
                launch_kwargs.pop("executable_path", None)
                self._browser = self._pw.chromium.launch(**launch_kwargs)
            self._context = self._browser.new_context(
                viewport={"width": 1280, "height": 900},
                user_agent=PC_UA,
                bypass_csp=True,
            )
            self._context.route("**/*", self._route_handler)
            self._page = self._context.new_page()
            self._page.set_default_timeout(self.ACTION_TIMEOUT_MS)
            return self._page
        except Exception as exc:
            self.close()
            raise BrowserUnavailable(f"browser launch failed ({type(exc).__name__}: {str(exc)[:160]})") from exc

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _save_text(self, prefix: str, text: str, suffix: str) -> str:
        self.downloads.mkdir(parents=True, exist_ok=True)
        self._counter += 1
        name = f"browser_{prefix}_{self._counter:03d}_{_safe_slug(text[:200])}{suffix}"
        path = self.downloads / name
        path.write_text(text, encoding="utf-8", errors="replace")
        try:
            return str(path.relative_to(self.root)).replace("\\", "/")
        except ValueError:
            return str(path)

    def _page_snapshot(self, page: Any, *, include_text: bool = True, max_chars: int = 2000) -> str:
        parts: List[str] = []
        try:
            parts.append(f"final_url={page.url}")
            parts.append(f"title={page.title()!r}")
        except Exception:
            pass
        if include_text:
            try:
                body = page.inner_text("body", timeout=3000)
            except Exception:
                body = ""
            body = re.sub(r"\n{3,}", "\n\n", str(body or "")).strip()
            parts.append(f"text_chars={len(body)}")
            if body:
                parts.append(body[:max_chars])
        return "\n".join(parts)

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------
    def execute(self, args: Dict[str, Any]) -> str:
        action = str(args.get("action") or "open").strip().lower()
        if action == "close":
            self.close()
            return "BROWSER CLOSED"
        reason = self.unavailable_reason()
        if reason:
            return f"ERROR: browser unavailable: {reason}"
        try:
            if action == "open":
                return self._open(args)
            if action == "click":
                return self._click(args)
            if action == "type":
                return self._type(args)
            if action == "scroll":
                return self._scroll(args)
            if action == "extract":
                return self._extract(args)
            return f"ERROR: unknown browser action '{action}'. Use open|click|type|scroll|extract|close."
        except BrowserUnavailable as exc:
            return f"ERROR: browser unavailable: {exc}"
        except Exception as exc:
            return f"ERROR: browser {action} failed: {type(exc).__name__}: {str(exc)[:240]}"

    def _open(self, args: Dict[str, Any]) -> str:
        url = str(args.get("url") or "").strip()
        err = self._validate_url(url)
        if err:
            return err
        page = self._ensure_page()
        wait_ms = args.get("wait_ms")
        try:
            wait_ms_int = int(wait_ms) if wait_ms is not None else 300
        except Exception:
            wait_ms_int = 300
        wait_ms_int = max(0, min(self.MAX_WAIT_MS, wait_ms_int))
        t0 = time.time()
        page.goto(url, wait_until="domcontentloaded", timeout=self.NAV_TIMEOUT_MS)
        if wait_ms_int:
            page.wait_for_timeout(wait_ms_int)
        else:
            try:
                page.wait_for_load_state("networkidle", timeout=1500)
            except Exception:
                pass
        try:
            html = page.content()
        except Exception:
            html = ""
        truncated = len(html) > self.MAX_HTML_CHARS
        if truncated:
            html = html[: self.MAX_HTML_CHARS]
        html_rel = self._save_text("page", html, ".html")
        screenshot_rel = ""
        want_shot = args.get("screenshot", True)
        if want_shot not in (False, 0, "0", "false", "False"):
            try:
                self.downloads.mkdir(parents=True, exist_ok=True)
                self._counter += 1
                shot_path = self.downloads / f"browser_shot_{self._counter:03d}_{_safe_slug(page.url)}.png"
                page.screenshot(path=str(shot_path), full_page=True, timeout=self.ACTION_TIMEOUT_MS)
                try:
                    screenshot_rel = str(shot_path.relative_to(self.root)).replace("\\", "/")
                except ValueError:
                    screenshot_rel = str(shot_path)
            except Exception as exc:
                log(f"browser screenshot failed: {type(exc).__name__}: {exc}")
        try:
            title = page.title()
        except Exception:
            title = ""
        try:
            body = page.inner_text("body", timeout=3000)
        except Exception:
            body = ""
        body = re.sub(r"\n{3,}", "\n\n", str(body or "")).strip()
        try:
            max_chars = max(200, min(self.MAX_TEXT_CHARS, int(args.get("max_chars") or self.MAX_TEXT_CHARS)))
        except Exception:
            max_chars = self.MAX_TEXT_CHARS
        lines = [
            f"BROWSER OPEN ok action=open url={url}",
            f"final_url={page.url}",
            f"title={title!r}",
            f"Saved HTML: {html_rel} ({len(html)} chars{' truncated' if truncated else ''})",
        ]
        if screenshot_rel:
            lines.append(f"Saved screenshot: {screenshot_rel}")
        if self._blocked_requests:
            lines.append(f"blocked_private_requests={self._blocked_requests}")
        lines.append(f"text_chars={len(body)} elapsed_ms={int((time.time()-t0)*1000)}")
        lines.append(body[:max_chars])
        return "\n".join(lines)

    def _click(self, args: Dict[str, Any]) -> str:
        selector = str(args.get("selector") or "").strip()
        if not selector:
            return "ERROR: selector required for click."
        page = self._ensure_page()
        page.click(selector, timeout=self.ACTION_TIMEOUT_MS)
        try:
            page.wait_for_timeout(max(0, min(self.MAX_WAIT_MS, int(args.get("wait_ms") or 300))))
        except Exception:
            pass
        return "BROWSER CLICK ok selector=" + selector + "\n" + self._page_snapshot(page, max_chars=2500)

    def _type(self, args: Dict[str, Any]) -> str:
        selector = str(args.get("selector") or "").strip()
        text = args.get("text")
        if not selector or text is None:
            return "ERROR: selector and text required for type."
        page = self._ensure_page()
        page.fill(selector, str(text), timeout=self.ACTION_TIMEOUT_MS)
        if args.get("submit"):
            try:
                page.press(selector, "Enter", timeout=self.ACTION_TIMEOUT_MS)
            except Exception:
                pass
        try:
            page.wait_for_timeout(max(0, min(self.MAX_WAIT_MS, int(args.get("wait_ms") or 300))))
        except Exception:
            pass
        return f"BROWSER TYPE ok selector={selector} chars={len(str(text))}\n" + self._page_snapshot(page, max_chars=2000)

    def _scroll(self, args: Dict[str, Any]) -> str:
        page = self._ensure_page()
        try:
            delta = int(args.get("delta_y") if args.get("delta_y") is not None else args.get("y", 600))
        except Exception:
            delta = 600
        delta = max(-50_000, min(50_000, delta))
        try:
            page.mouse.wheel(0, delta)
        except Exception:
            page.evaluate(f"window.scrollBy(0, {delta})")
        try:
            page.wait_for_timeout(max(0, min(self.MAX_WAIT_MS, int(args.get("wait_ms") or 300))))
        except Exception:
            pass
        try:
            scroll_y = page.evaluate("() => window.scrollY || 0")
        except Exception:
            scroll_y = None
        return f"BROWSER SCROLL ok delta_y={delta} scroll_y={scroll_y}\n" + self._page_snapshot(page, max_chars=2500)

    def _extract(self, args: Dict[str, Any]) -> str:
        selector = str(args.get("selector") or "").strip()
        if not selector:
            return "ERROR: selector required for extract."
        page = self._ensure_page()
        try:
            max_chars = max(100, min(20000, int(args.get("max_chars") or 5000)))
        except Exception:
            max_chars = 5000
        try:
            texts = page.locator(selector).all_inner_texts()
        except Exception:
            texts = []
        cleaned = [re.sub(r"\s+", " ", str(t or "")).strip() for t in texts]
        cleaned = [t for t in cleaned if t]
        if not cleaned:
            txt = page.inner_text(selector, timeout=self.ACTION_TIMEOUT_MS)
            cleaned = [str(txt or "").strip()] if str(txt or "").strip() else []
        joined = "\n".join(cleaned)
        return f"BROWSER EXTRACT ok selector={selector} matches={len(cleaned)} chars={len(joined)}\n{joined[:max_chars]}"