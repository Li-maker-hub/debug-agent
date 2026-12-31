"""Tool contracts, tool schemas and the ToolExecutor compatibility facade."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

from .agent_contract import classify_tool_result

from .browser import BrowserService
from .fetching import FetchDownloader, FetchNetPolicy, FetchProviders, FetchService
from .sandbox import Sandbox
from .skills import SKILL_REGISTRY
from .textutil import _extract_urls_from_text, _url_seen_key
from .workspace import Workspace


_CRITICAL_HEADING_RE = re.compile(
    r"top rules|timeout|round discipline|completion_criteria|exit_criteria|anti_patterns|core rule",
    re.I,
)


def _split_playbook_blocks(text: str):
    """Split markdown into (heading_title, block_text) on level-2 '## ' headings."""
    lines = str(text or "").splitlines()
    blocks = []
    cur_head = ""
    cur_lines = []
    for ln in lines:
        if ln.startswith("## ") and not ln.startswith("### "):
            if cur_lines:
                blocks.append((cur_head, "\n".join(cur_lines).strip()))
            cur_head = ln[3:].strip()
            cur_lines = [ln]
        else:
            cur_lines.append(ln)
    if cur_lines:
        blocks.append((cur_head, "\n".join(cur_lines).strip()))
    return [(h, t) for h, t in blocks if t]


def _select_playbook_text(full_text: str, blocks, budget: int, name: str) -> str:
    if len(full_text) <= budget:
        return full_text
    must_idx = {i for i, (h, _) in enumerate(blocks) if h and _CRITICAL_HEADING_RE.search(h)}
    selected = set(must_idx)
    total = sum(len(blocks[i][1]) + 2 for i in selected)
    # If critical blocks alone exceed budget, fall back to head+tail character slice.
    if total > budget:
        head_take = max(0, (budget - 200) // 3)
        tail_take = max(0, budget - 200 - head_take)
        return (
            full_text[:head_take]
            + f"\n\n[... middle omitted; use use_skill(name='{name}', section='<keyword>') ...]\n\n"
            + full_text[-tail_take:]
        )
    for i, (_h, txt) in enumerate(blocks):
        if i in selected:
            continue
        need = len(txt) + 2
        if total + need <= budget:
            selected.add(i)
            total += need
    omitted = [blocks[i][0] for i in range(len(blocks)) if i not in selected and blocks[i][0]]
    parts = []
    omitted_inserted = False
    for i, (_h, txt) in enumerate(blocks):
        if i in selected:
            parts.append(txt)
        elif not omitted_inserted:
            hint = (
                f"\n[... omitted middle sections: {', '.join(omitted) or '(details)'}. "
                f"Critical rules, exit criteria and anti_patterns are all preserved below. "
                f"To read an omitted section, call use_skill(name='{name}', section='<keyword>'). ...]\n"
            )
            parts.append(hint)
            omitted_inserted = True
    out = "\n\n".join(parts)
    return out[: budget + 200]


def _compact_skill_reminder(full_text: str, name: str) -> str:
    blocks = _split_playbook_blocks(full_text)
    picked = [txt for h, txt in blocks if h and _CRITICAL_HEADING_RE.search(h)]
    text = "\n\n".join(picked) if picked else full_text
    return text[:2200]


@dataclass
class ToolResult:
    """Uniform structured result returned by every tool call."""
    name: str
    content: str = ""
    ok: bool = True
    status: str = "ok"
    error: str = ""
    elapsed_ms: int = 0
    meta: Dict[str, Any] = field(default_factory=dict)

    def as_text(self) -> str:
        return self.content

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "ok": bool(self.ok),
            "status": self.status,
            "error": self.error,
            "elapsed_ms": int(self.elapsed_ms),
            "chars": len(self.content),
            "meta": dict(self.meta),
        }

class ToolExecutor:
    """Compatibility facade combining Fetch/Workspace/Sandbox services."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.task_start_time = time.time()
        self.downloads = self.root / "downloads"
        self.workspace = Workspace(self)
        self.providers = FetchProviders()
        self.net_policy = FetchNetPolicy()
        self.downloader = FetchDownloader(self.root, self.downloads)
        # Backward-compatible attribute aliases point at the injected services.
        self.search_cache: Dict[str, str] = self.providers.search_cache
        self.provider_health: Dict[str, Dict[str, Any]] = self.providers.health
        self.fetch_cache: Dict[Any, str] = self.net_policy.fetch_cache
        self.dead_hosts: Dict[str, float] = self.net_policy.dead_hosts
        self._seen_short_pages: Dict[str, str] = self.net_policy.seen_short_pages
        self._host_failure_counts: Dict[str, int] = self.net_policy.host_failure_counts
        self.seen_urls: set = self.net_policy.seen_urls
        self.session = self.downloader.session
        self.written_files: List[str] = []
        self.browser = BrowserService(self)
        self.fetch = FetchService(
            self.workspace, self.providers, self.net_policy, self.downloader,
            browser=self.browser,
        )
        self.sandbox = Sandbox(self)

    def close(self) -> None:
        """Release optional long-lived resources (headless browser)."""
        try:
            self.browser.close()
        except Exception:
            pass

    def browser_tool(self, args: Dict[str, Any]) -> str:
        return self.browser.execute(args)

    def apply_patch(self, args: Dict[str, Any]) -> str:
        return self.workspace.apply_patch(args)

    @property
    def provider_cooldown_seconds(self) -> float:
        return self.providers.cooldown_seconds

    @provider_cooldown_seconds.setter
    def provider_cooldown_seconds(self, value: float) -> None:
        self.providers.cooldown_seconds = float(value)

    @property
    def mirror_timeout_until(self) -> float:
        return self.net_policy.mirror_timeout_until

    @mirror_timeout_until.setter
    def mirror_timeout_until(self, value: float) -> None:
        self.net_policy.mirror_timeout_until = float(value)

    def observe_tool_result(self, text: str) -> None:
        for line in str(text or "").splitlines():
            # Do not let a failed/invented URL turn into a "seen" link.
            if re.search(r"\[(?:\d{3}|ERR|BLOCKED|SKIPPED)\]", line):
                m_code = re.search(r"\[(\d{3})\]", line)
                if not (m_code and 200 <= int(m_code.group(1)) < 400):
                    continue
            if re.match(r"\s*(?:FETCH FAILED|FETCH BLOCKED|FETCH SKIPPED|ERROR:)", line):
                continue
            for u in _extract_urls_from_text(line):
                self.seen_urls.add(_url_seen_key(u))

    # -- thin delegates: instance/class patches on ToolExecutor still apply --
    def is_seen_url(self, url: str) -> bool:
        return self.fetch.is_seen_url(url)

    def _provider_available(self, name: str) -> bool:
        return self.fetch._provider_available(name)

    def _note_provider_result(self, name: str, ok: bool, reason: str = "") -> None:
        return self.fetch._note_provider_result(name, ok, reason)

    def web_search(self, args: Dict[str, Any]) -> str:
        return self.fetch.web_search(args)

    def _read_response(self, url: str, timeout: float = 12.0,
                       post_data: Any = None,
                       headers: Dict[str, str] | None = None) -> Dict[str, Any]:
        return self.fetch._read_response(url, timeout=timeout,
                                         post_data=post_data, headers=headers)

    def _save_download(self, url: str, raw: bytes, ext: str) -> str:
        return self.fetch._save_download(url, raw, ext)

    @staticmethod
    def _extract_pdf(raw: bytes) -> str:
        return FetchService._extract_pdf(raw)

    @staticmethod
    def _table_to_lines(soup: Any, max_rows: int = 120, max_cols: int = 30) -> int:
        return FetchService._table_to_lines(soup, max_rows, max_cols)

    @staticmethod
    def _html_to_text(html_text: str) -> Any:
        return FetchService._html_to_text(html_text)

    @staticmethod
    def _html_image_urls(html_text: str, base_url: str, limit: int = 8) -> List[str]:
        return FetchService._html_image_urls(html_text, base_url, limit)

    @staticmethod
    def _filter_focus(text: str, focus: str, max_chars: int) -> str:
        return FetchService._filter_focus(text, focus, max_chars)

    @staticmethod
    def _csv_preview(text: str, focus: str, max_rows: int = 120) -> Any:
        return FetchService._csv_preview(text, focus, max_rows)

    @staticmethod
    def _xlsx_preview(raw: bytes, focus: str = "", max_rows: int = 100) -> str:
        return FetchService._xlsx_preview(raw, focus, max_rows)

    def fetch_one(self, url: str, focus: str = "", max_chars: int = 9000,
                  post_data: Any = None,
                  headers: Dict[str, str] | None = None) -> str:
        return self.fetch.fetch_one(url, focus, max_chars, post_data, headers)

    def web_fetch(self, args: Dict[str, Any]) -> str:
        return self.fetch.web_fetch(args)

    def web_links(self, args: Dict[str, Any]) -> str:
        return self.fetch.web_links(args)

    def crawl(self, args: Dict[str, Any]) -> str:
        return self.fetch.crawl(args)

    def _path_within_root(self, raw_path: str) -> bool:
        return self.workspace._path_within_root(raw_path)

    def _resolve_path(self, path: str) -> Path:
        return self.workspace._resolve_path(path)

    def read_file(self, args: Dict[str, Any]) -> str:
        return self.workspace.read_file(args)

    def write_file(self, args: Dict[str, Any]) -> str:
        return self.workspace.write_file(args)

    def list_files(self, args: Dict[str, Any]) -> str:
        return self.workspace.list_files(args)

    def _python_env(self) -> Dict[str, str]:
        return self.sandbox._python_env()

    def _route_python_command(self, cmd: str, timeout: int | None = 30) -> str | None:
        return self.sandbox._route_python_command(cmd, timeout)

    def _auto_chart_after_low_ocr(self, code: str, output: str) -> str:
        return self.sandbox._auto_chart_after_low_ocr(code, output)

    def run_python(self, args: Dict[str, Any]) -> str:
        return self.sandbox.run_python(args)

    def run_command(self, args: Dict[str, Any]) -> str:
        return self.sandbox.run_command(args)

    def use_skill(self, args: Dict[str, Any]) -> str:
        name = str(args.get("name") or "").strip().replace("-", "_")
        section = str(args.get("section") or "").strip()
        playbooks = SKILL_REGISTRY["playbooks"]
        if not playbooks:
            return "No skill playbooks are installed."
        if not name:
            return "Available skills:\n" + "\n".join(
                f"- {n}: {m.get('description', '')}" for n, m in playbooks.items()
            )
        pb = playbooks.get(name)
        if not pb:
            return f"ERROR: unknown skill '{name}'. Available: " + ", ".join(playbooks.keys())
        full_text = str(pb.get("text") or "").strip()
        try:
            budget = int(args.get("max_chars") or 12500)
        except (TypeError, ValueError):
            budget = 12500
        # Model tool messages allow settings.max_tool_result_chars * 2 (14000) chars;
        # stay safely below that so use_skill output is never mid-word cut off.
        budget = max(1500, min(budget, 13000))

        cache = getattr(self, "_use_skill_cache", None)
        if cache is None:
            cache = self._use_skill_cache = set()
        cache_key = f"{name}::{section.lower() or '<all>'}"

        blocks = _split_playbook_blocks(full_text)
        if section:
            sec_l = section.lower()
            matched = [b for b in blocks if sec_l in b[0].lower()]
            if not matched:
                heads = ", ".join(h for h, _ in blocks if h)[:400]
                return f"Section '{section}' not found in skill '{name}'. Available sections: {heads}"
            joined = "\n\n".join(b[1] for b in matched)
            if len(joined) > budget:
                joined = joined[:budget] + f"\n...[section '{section}' truncated at {budget} chars]"
            out = joined
        else:
            out = _select_playbook_text(full_text, blocks, budget, name)

        if cache_key in cache and not section:
            reminder = _compact_skill_reminder(full_text, name)
            return (
                f"[Note: playbook '{name}' was already loaded earlier in this task. "
                "To avoid context bloat, here is its compact critical-rules reminder (full text is in the earlier tool message unless archived):\n\n"
                + reminder
                + f"\n\n(If you need a specific omitted section verbatim, call use_skill(name='{name}', section='<heading keyword>')).]"
            )
        cache.add(cache_key)
        return out

    def execute(self, name: str, args: Dict[str, Any]) -> str:
        try:
            if name == "web_search":
                return self.web_search(args)
            if name == "web_fetch":
                return self.web_fetch(args)
            if name == "crawl":
                return self.crawl(args)
            if name == "web_links":
                return self.web_links(args)
            if name == "run_python":
                return self.run_python(args)
            if name == "run_command":
                return self.run_command(args)
            if name == "read_file":
                return self.read_file(args)
            if name == "write_file":
                return self.write_file(args)
            if name == "list_files":
                return self.list_files(args)
            if name == "use_skill":
                return self.use_skill(args)
            if name == "browser":
                return self.browser_tool(args)
            if name == "apply_patch":
                return self.apply_patch(args)
            return f"ERROR: unknown tool {name}"
        except Exception as exc:
            return f"TOOL ERROR ({name}): {type(exc).__name__}: {str(exc)[:300]}"

    def execute_result(self, name: str, args: Dict[str, Any], elapsed_ms: int = 0) -> ToolResult:
        """Execute a tool and wrap the string output in a structured result."""
        try:
            raw = self.execute(name, args)
        except Exception as exc:  # noqa: BLE001 - execute already catches, keep safe
            raw = f"TOOL ERROR ({name}): {type(exc).__name__}: {str(exc)[:300]}"
        text = str(raw or "")
        info = classify_tool_result(text)
        ok = bool(info.get("ok"))
        status = str(info.get("status") or ("ok" if ok else "tool_error"))
        return ToolResult(
            name=name, content=text, ok=ok, status=status,
            error="" if ok else text[:300], elapsed_ms=int(elapsed_ms),
            meta={"arg_keys": sorted(str(k) for k in (args or {}).keys())},
        )

def tool_def(name: str, description: str, properties: Dict[str, Any], required: List[str]) -> Dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


TOOLS = [
    tool_def(
        "web_search",
        "Search the web for candidate sources. Pass 1-4 complementary queries in 'queries' whenever possible (short keyword queries, exact names in quotes, add year/date/unit and official site:domain when useful). Returns titles, URLs and snippets.",
        {
            "query": {"type": "string", "description": "A single search query"},
            "queries": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Up to 4 complementary queries to run in parallel",
            },
            "max_results": {"type": "integer", "description": "Results per query (default 6)"},
        },
        [],
    ),
    tool_def(
        "use_skill",
        "Load the instructions of a research skill playbook listed in the compact skill index in the system prompt. Returns the complete playbook when it fits, otherwise preserves critical rules and exit/anti-pattern sections and lets you read omitted sections with 'section'. Do not call it repeatedly for the same skill. Call it only when the skill's one-line description matches the current task or tool phase.",
        {
            "name": {"type": "string", "description": "Skill name from the skill index"},
            "section": {"type": "string", "description": "Optional heading keyword (e.g. 'Step 3' or 'anti_patterns') to read only matching sections"},
            "max_chars": {"type": "integer", "description": "Max characters to return (default 12500, cap 13000)"},
        },
        [],
    ),
    tool_def(
        "web_fetch",
        "Open one or more URLs (GET by default; optional POST data/headers) and return readable text. Supports HTML, PDF, CSV/TSV, JSON, XLSX and images (images are saved to downloads/ for OCR/pixel analysis). HTML and plain-text pages are saved under downloads/ with a 'Saved:' path and 'Full length: N chars' header, so long files can be counted/parsed with run_python. Batch calls must start with `BATCH_SUMMARY ok=K/N` and one `[status] URL saved=... title=...` receipt per URL; copy batch URLs verbatim from earlier tool output only (never guess subdomains). If ok<N or a receipt has `NEW_URL_NOT_IN_TRANSCRIPT`/4xx, re-extract exact links from the source page and refetch missing pages. For long pages/tables/posts pass 'focus' with distinctive keywords or an exact caption phrase to extract matching paragraphs/rows. Prefer official/primary pages and data tables; do not rely on search snippets alone. For large PDFs fetch ONE URL at a time; if a batch times out, check list_files on downloads/ for already-saved files before retrying.",
        {
            "url": {"type": "string", "description": "URL to open"},
            "urls": {"type": "array", "items": {"type": "string"}, "description": "Up to 8 URLs to open in parallel"},
            "focus": {"type": "string", "description": "Optional keywords to focus extraction on"},
            "max_chars": {"type": "integer", "description": "Max characters per page returned (default 9000; clamp up to 200000; full text is still saved to downloads/)"},
            "post_data": {"type": "object", "description": "Optional POST body (form fields as an object; a raw string is also accepted by the tool); omit for GET"},
            "headers": {"type": "object", "description": "Optional extra request headers"},
        },
        [],
    ),
    tool_def(
        "crawl",
        "Filtered breadth-first crawl for same-site multi-page lists/catalogs without an obvious URL pattern. If the prompt gives an enumerable URL pattern (page-1..page-30, id=1..N, ?p=1..N), prefer one batched web_fetch call per up to 8 URLs, or pass url_pattern to filter crawl precisely. Fetches up to max_pages (default 20, max 50), saves raw HTML under downloads/crawl_<hash>/page_001.html... plus index.json (url/title/status/len/hash/error). Failed pages are retried once and still occupy a pending slot; Pagination links are prioritized. Returns 'pages=N links=M limit_reached=true|false pending=K failed=K matched=N saved=<dir> titles=[...] next=[...]'; if limit_reached=true, failed>0 or pending>0, check index.json and fetch the remaining/failed pages before finalizing.",
        {
            "url": {"type": "string", "description": "Starting URL"},
            "max_pages": {"type": "integer", "description": "Maximum pages to save (default 20, max 50)"},
            "same_domain": {"type": "boolean", "description": "Stay on the same registrable domain (default true)"},
            "url_pattern": {"type": "string", "description": "Optional Python regex; only matching URLs are queued/saved (start URL must also match). Use to exclude category/navigation pages."},
        },
        ["url"],
    ),
    tool_def(
        "web_links",
        "List links found on a page, optionally filtered by a keyword or regex. Useful for finding data files, tables, subpages, archives or next pages.",
        {
            "url": {"type": "string"},
            "pattern": {"type": "string", "description": "Optional keyword/regex filter"},
            "max_results": {"type": "integer"},
        },
        ["url"],
    ),
    tool_def(
        "run_python",
        "Run Python code with the configured interpreter in the task workspace (single attempt, default 45s, max 120s; NEVER auto-retried on timeout, and automatically shortened near the task deadline so time is left to submit). STRICT SANDBOX: network imports (requests/urllib/httpx/socket) are BLOCKED here — use web_fetch/crawl for HTTP; installed libs include pymupdf (or fitz), pypdf, bs4, lxml, PIL, Crypto (PyCryptodome), numpy, but pandas/openpyxl/cryptography are NOT installed (parse .xlsx locally with stdlib zipfile + xml.etree.ElementTree). Use this for ALL Python work: calculations, parsing saved HTML/tables/PDFs (for long PDFs search pages with pymupdf locally instead of only reading the first 5 pages), image OCR/pixel analysis (`import ocr; print(ocr.ocr_image('downloads/x.jpg'))` for screenshot text; `import chart; print(chart.analyze_chart('downloads/x.png'))` for line charts), crypto/cipher decoding (`import ciphers as C`), and testing snippets. Heavy loops must be split into chunks whose progress is persisted to a workspace file and resumed in later calls (first run a 1-2s pilot to measure iterations/sec). Print concise results with print(); never slice-truncate a long string before printing/copying it (print(len(s)) first, then print the full value or save it to a file). For long scripts, write a .py file and execute it inside run_python via `exec(open('script.py', encoding='utf-8').read())`.",
        {
            "code": {"type": "string", "description": "Python source code"},
            "timeout": {"type": "integer", "description": "Seconds, 1-120 (default 45; max 120; single attempt, never auto-retried, capped near task hard deadline)"},
        },
        ["code"],
    ),
    tool_def(
        "run_command",
        "Run ONE simple non-Python shell command in the task workspace (single attempt, default 30s, max 120s; NEVER auto-retried on timeout, and shortened near the task deadline) for compiling/running C/C++ programs, listing files, or test suites. STRICT SANDBOX: network commands like curl/wget/powershell are blocked (use web_fetch/crawl instead); no `&& || & | > < ;` shell chaining/redirection and no `..` parent-directory paths; use list_files to inspect directories, and run_python for multi-step logic or to write output files. Check the startup tool probe in the system prompt before calling a compiler marked no. Commands/loops expected to exceed the timeout must be split into chunks with progress saved to a workspace file for resumption.",
        {
            "command": {"type": "string", "description": "Shell command to run in task workspace"},
            "timeout": {"type": "integer", "description": "Seconds, 1-120 (default 30; max 120; single attempt, never auto-retried, capped near task hard deadline)"},
        },
        ["command"],
    ),
    tool_def(
        "read_file",
        "Read a UTF-8 text file (workspace-relative or absolute path).",
        {"path": {"type": "string"}},
        ["path"],
    ),
    tool_def(
        "write_file",
        "Write a UTF-8 file (workspace-relative or absolute path). Use when the task asks to create/modify code or output files.",
        {"path": {"type": "string"}, "content": {"type": "string"}},
        ["path", "content"],
    ),
    tool_def("list_files", "List files in the task workspace (or in an optional directory path).", {"path": {"type": "string", "description": "Optional directory path (absolute or workspace-relative)"}}, []),
    tool_def(
        "apply_patch",
        "Atomically edit existing workspace files with either a unified diff (`patch`) or a single `path` + `old` + `new` fragment replacement. Supports dry_run=true to preview, returns hit line numbers, and leaves files untouched on any conflict. Prefer this over rewriting whole files when fixing an existing project.",
        {
            "patch": {"type": "string", "description": "Unified diff text (---/+++ and @@ hunks)"},
            "path": {"type": "string", "description": "File to edit when using old/new mode"},
            "old": {"type": "string", "description": "Exact old fragment to replace (old/new mode)"},
            "new": {"type": "string", "description": "Replacement fragment (old/new mode)"},
            "replace_all": {"type": "boolean", "description": "Replace every occurrence of old (default false; ambiguous matches fail)"},
            "dry_run": {"type": "boolean", "description": "Preview only; do not write files"},
        },
        [],
    ),
    tool_def(
        "browser",
        "Headless browser for JavaScript-heavy or interactive pages. action=open loads url (http/https public pages, data:text/html, about:blank or a workspace file URL), waits wait_ms, saves the HTML and a screenshot under downloads/ and returns title, saved paths and visible text. Follow-up actions reuse the same page: click(selector), type(selector,text[,submit]), scroll(delta_y), extract(selector), close. Uses the same SSRF private-host guard as web_fetch.",
        {
            "action": {"type": "string", "description": "open|click|type|scroll|extract|close (default open)"},
            "url": {"type": "string", "description": "URL for action=open"},
            "selector": {"type": "string", "description": "CSS selector for click/type/extract"},
            "text": {"type": "string", "description": "Text to fill for action=type"},
            "submit": {"type": "boolean", "description": "Press Enter after typing (action=type)"},
            "delta_y": {"type": "integer", "description": "Pixels to scroll vertically (action=scroll, default 600)"},
            "wait_ms": {"type": "integer", "description": "Milliseconds to wait after the action (default 300, max 10000)"},
            "screenshot": {"type": "boolean", "description": "Save a full-page screenshot on open (default true)"},
            "max_chars": {"type": "integer", "description": "Max visible text characters returned (default 6000)"},
        },
        [],
    ),
]
