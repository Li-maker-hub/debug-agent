"""Seznam.cz search provider plugin (HTML, keyless)."""
from __future__ import annotations

import re
from typing import Dict, List
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
SKIP_HOSTS = ("seznam.cz", "szn.cz", "firmy.cz", "sreality.cz", "novinky.cz")


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def search(query: str, max_results: int = 8, timeout: float = 6.0) -> List[Dict[str, str]]:
    try:
        r = requests.get(
            "https://search.seznam.cz/",
            params={"q": query},
            headers={
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "en-GB,en;q=0.9",
            },
            timeout=(2.5, max(3.0, float(timeout))),
        )
        if r.status_code != 200 or not r.text:
            return []
    except Exception:
        return []

    soup = BeautifulSoup(r.text, "html.parser")
    site_match = re.search(r"\bsite:([^\s]+)", query, re.I)
    site = site_match.group(1).lower().strip("/") if site_match else ""
    out: List[Dict[str, str]] = []
    seen = set()
    for h3 in soup.find_all("h3"):
        a = h3.find("a", href=True)
        if not a:
            continue
        url = str(a.get("href") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        host = urlparse(url).netloc.lower()
        if any(host == h or host.endswith("." + h) for h in SKIP_HOSTS):
            continue
        if site and not (host == site or host.endswith("." + site) or site in host):
            continue
        title = _clean(h3.get_text(" ", strip=True))[:240]
        if not title:
            continue
        # Climb to a compact result container for the snippet.
        container = h3.parent
        for _ in range(4):
            if container is None:
                break
            txt = _clean(container.get_text(" ", strip=True))
            if 60 <= len(txt) <= 1400:
                break
            container = container.parent
        snippet = ""
        if container is not None:
            snippet = _clean(container.get_text(" ", strip=True))
            if snippet.startswith(title):
                snippet = snippet[len(title):].strip(" -–|·")
            snippet = snippet[:420]
        key = url.split("#", 1)[0].rstrip("/").lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "url": url,
            "title": title,
            "snippet": snippet,
            "source": "seznam",
        })
        if len(out) >= max_results:
            break
    return out