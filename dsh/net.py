"""Network helpers: IPv4-first DNS, SSRF guards, decoding and redirect parsing."""

from __future__ import annotations

import hashlib
import html as html_lib
import ipaddress
import os
import re
import socket
from typing import Any, List
from urllib.parse import urljoin, urlparse

_ORIGINAL_GETADDRINFO = socket.getaddrinfo


def _prefer_ipv4_getaddrinfo(host: Any, port: Any, family: int = 0, type: int = 0,
                             proto: int = 0, flags: int = 0):
    """Return IPv4 DNS results before IPv6 results for AF_UNSPEC lookups.

    On hosts where IPv6 egress is blackholed, Python/requests tries each AAAA
    address first and waits for the OS connect timeout before falling back to
    IPv4. Resolving AF_INET first and appending AF_INET6 makes urllib3 /
    socket.create_connection try IPv4 immediately while still allowing
    IPv6-only hosts to work via the appended entries.
    """
    if family not in (0, socket.AF_UNSPEC):
        return _ORIGINAL_GETADDRINFO(host, port, family, type, proto, flags)
    v4 = []
    v6 = []
    try:
        v4 = list(_ORIGINAL_GETADDRINFO(host, port, socket.AF_INET, type, proto, flags))
    except OSError:
        v4 = []
    try:
        v6 = list(_ORIGINAL_GETADDRINFO(host, port, socket.AF_INET6, type, proto, flags))
    except OSError:
        v6 = []
    if v4 or v6:
        return v4 + v6
    # Preserve original error semantics (EAI_NONAME / EAI_AGAIN / etc.).
    return _ORIGINAL_GETADDRINFO(host, port, family, type, proto, flags)


def _install_ipv4_preference() -> None:
    """Install the IPv4-first socket.getaddrinfo wrapper once at startup."""
    current = socket.getaddrinfo
    if getattr(current, "_hb_ipv4_first", False):
        return
    try:
        _prefer_ipv4_getaddrinfo._hb_ipv4_first = True  # type: ignore[attr-defined]
    except Exception:
        pass  # ignore: DNS 回退失败保持静默
    socket.getaddrinfo = _prefer_ipv4_getaddrinfo  # type: ignore[assignment]


_install_ipv4_preference()

def _is_private_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(str(value).split("%")[0])
        return bool(
            ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
            or ip.is_unspecified or ip.is_multicast
        )
    except Exception:
        return False


def is_private_host(url: str) -> bool:
    """Block local/private destinations, including DNS-resolved addresses."""
    try:
        p = urlparse(url)
        if p.scheme not in ("http", "https"):
            return True
        host = (p.hostname or "").lower().rstrip(".")
        if not host:
            return True
        if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith((".localhost", ".local", ".internal")):
            return True
        if _is_private_ip(host):
            return True
        # Security note (TOCTOU / DNS rebinding): this resolves the host once
        # for the policy check while requests resolves it again at connect
        # time. An attacker-controlled DNS name could return a public address
        # here and a private address at connect time; a full fix would pin the
        # validated IP to the connection. Blocking explicit private literals
        # and all-private resolutions still stops ordinary SSRF mistakes.
        try:
            infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
        except OSError:
            # Unresolvable hosts will fail at connect time; do not misclassify.
            return False
        addresses = {str(info[4][0]) for info in infos if info and len(info) >= 5 and info[4]}
        if not addresses:
            return False
        # Some DNS/proxy setups return a mix of public addresses and a
        # placeholder/reserved IPv6 (for example 2001::1).  Only block when
        # every resolved address is private; a mixed answer should be allowed
        # to reach the real HTTP client/proxy.
        return all(_is_private_ip(addr) for addr in addresses)
    except Exception:
        return True


def safe_filename_from_url(url: str, ext: str = "") -> str:
    p = urlparse(url)
    name = (p.path.rstrip("/").split("/")[-1] or "download").strip()
    name = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "_", name)[:80]
    if not name:
        name = "download"
    if ext and not name.lower().endswith(ext.lower()):
        name += ext
    digest = hashlib.sha1((url or "").encode("utf-8", "replace")).hexdigest()[:8]
    stem, suffix = os.path.splitext(name)
    return f"{stem[:55]}_{digest}{suffix or ext}"


def decode_bytes(raw: bytes, content_type: str = "") -> str:
    charset = ""
    m = re.search(r"charset=([\w\-]+)", content_type or "", re.I)
    if m:
        charset = m.group(1)
    encodings = []
    if charset:
        encodings.append(charset)
    encodings += ["utf-8", "gb18030", "big5", "latin-1"]
    for enc in encodings:
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "replace")

PC_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
)
def registrable_host(url: str) -> str:
    try:
        host = (urlparse(url).netloc or "").lower().split(":")[0].lstrip(".")
        if host.startswith("www."):
            host = host[4:]
        parts = [p for p in host.split(".") if p]
        if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "gov", "ac", "edu"):
            return ".".join(parts[-3:])
        if len(parts) >= 2:
            return ".".join(parts[-2:])
        return host
    except Exception:
        return ""


def is_archive_mirror(url: str) -> bool:
    """True for web archive / cached-copy hosts used as fallback mirrors."""
    try:
        host = (urlparse(url).hostname or "").lower()
        return host in {
            "web.archive.org", "archive.org", "archive.md", "archive.ph",
            "archive.today", "archive.is", "archive.li", "archive.fo",
        } or host.startswith("archive.") or host.endswith(".archive.org")
    except Exception:
        return False


HTML_HEADERS_PC = {
    "User-Agent": PC_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
}
HTML_HEADERS_MOBILE = {
    "User-Agent": MOBILE_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
}

_DATE_IN_TEXT_RE = re.compile(
    r"(?<!\d)(20\d{2})[-/.年]\s*(1[0-2]|0?[1-9])[-/.月]\s*(3[01]|[12]\d|0?[1-9])(?!\d)"
)


def date_span_hint(text: str) -> str:
    """Report observed date range in extracted page text (useful for rolling mirrors)."""
    try:
        dates = sorted({
            f"{int(y):04d}-{int(m):02d}-{int(d):02d}"
            for y, m, d in _DATE_IN_TEXT_RE.findall(str(text or ""))
        })
    except Exception:
        return ""
    if len(dates) >= 2:
        return f"Date span in page: {dates[0]} .. {dates[-1]} ({len(dates)} dates)\n"
    return ""


def _html_image_variants_hint() -> str:
    return (
        "(If OCR on a thumbnail is blurry or low-confidence, try the same image URL with a larger "
        "size segment such as large/original/mw2000 replacing small/middle/thumbnail, then OCR again.)\n"
    )


_CLIENT_REDIRECT_HINT_MAX_CHARS = 26000


def extract_client_redirect(html_text: str, base_url: str) -> str:
    """Return a safe HTTP redirect target from a tiny JS/meta-refresh shell.

    Static pages occasionally return a 200 HTML stub that redirects via
    ``window.location.replace`` or ``<meta http-equiv=refresh>`` instead of an
    HTTP 3xx (e.g. a path migrated to a new URL). Following one or two same-site
    hops avoids wasting research rounds on a 600-byte shell page.
    """
    text = str(html_text or "")
    if not text or len(text) > _CLIENT_REDIRECT_HINT_MAX_CHARS:
        return ""
    if not re.search(r"location\s*\.\s*(?:replace|assign|href)|http-equiv\s*=\s*[\"']?refresh", text, re.I):
        return ""
    candidates: List[str] = []

    def add(raw: str) -> None:
        val = html_lib.unescape(str(raw or "")).strip()
        val = val.replace("\\/", "/").replace("\\u0026", "&").strip()
        if not val or val.startswith(("#", "javascript:", "data:")):
            return
        target = urljoin(base_url, val)
        if re.match(r"^https?://", target, re.I) and target not in candidates:
            candidates.append(target)

    # 1) <meta http-equiv="refresh" content="0; url=/new/path">
    for m in re.finditer(r"<meta\b[^>]*>", text, re.I):
        tag = m.group(0)
        if not re.search(r"http-equiv\s*=\s*[\"']?refresh", tag, re.I):
            continue
        cm = re.search(r"content\s*=\s*[\"']([^\"']+)[\"']", tag, re.I) or re.search(r"content\s*=\s*([^\s>]+)", tag, re.I)
        if cm:
            um = re.search(r"url\s*=\s*([^;\"'\s>]+)", cm.group(1), re.I)
            if um:
                add(um.group(1).strip("'\""))

    # 2) JS redirect table: var redirects = {"": "../../../../posts/x.html", ...}
    for table in re.findall(r"(?:var|let|const)?\s*redirects\s*=\s*\{([^}]{0,4000})\}", text, re.I | re.S):
        for km in re.finditer(r"[\"']{0,2}\s*:\s*[\"']([^\"']+)[\"']", table):
            # The empty key is the default redirect used when no hash is set.
            prefix = table[max(0, km.start() - 8): km.start()]
            if re.search(r"[\"']\s*$", prefix) or km.start() <= 3:
                add(km.group(1))
                break

    # 3) Direct location assignment / replace / assign calls.
    for pat in (
        r"(?:window\s*\.\s*)?location\s*\.\s*(?:replace|assign)\s*\(\s*[\"']([^\"']+)[\"']",
        r"(?:window\s*\.\s*)?location(?:\s*\.\s*href)?\s*=\s*[\"']([^\"']+)[\"']",
    ):
        for m in re.finditer(pat, text, re.I):
            add(m.group(1))

    for target in candidates:
        if target.rstrip("/") == str(base_url or "").rstrip("/"):
            continue
        try:
            if is_private_host(target):
                continue
        except Exception:
            continue
        return target
    return ""
