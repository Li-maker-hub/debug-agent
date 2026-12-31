"""Runtime settings singleton, environment flags and diagnostics logging."""

from __future__ import annotations

import os
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from typing import Dict, Set


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    """All runtime constants and tunables, mutable for tests via attributes."""

    # File names / output envelope
    trace_name: str = "agent_trace.jsonl"
    harness_internal_files: Set[str] = field(
        default_factory=lambda: {"agent_trace.jsonl", "agent_events.jsonl", "decision_trace.jsonl", "summary.json"}
    )
    hb_open: str = "<hb_result>"
    hb_close: str = "</hb_result>"

    # Round / tool budgets
    max_rounds: int = field(default_factory=lambda: int(os.environ.get("HB_MAX_ROUNDS", "16")))
    max_web_rounds: int = field(default_factory=lambda: int(os.environ.get("HB_MAX_WEB_ROUNDS", "16")))
    absolute_max_rounds: int = field(init=False)
    max_tool_timeout_seconds: int = 120
    list_files_max_lines: int = 300
    list_files_show_limit: int = 200
    list_files_max_scan: int = 5000
    list_files_time_budget: float = 2.0
    local_py_scan_max_files: int = 50
    local_py_scan_max_bytes: int = 200_000
    max_tool_result_chars: int = 7000
    max_fetch_chars: int = 9000
    max_search_queries: int = 4
    finalizer_max_tokens: int = 8192
    finalizer_length_retry_max_tokens: int = 16384

    # Deadlines / sandbox flags
    soft_deadline_seconds: float = field(
        default_factory=lambda: float(os.environ.get("HB_SOFT_DEADLINE", "125"))
    )
    hard_deadline_seconds: float = field(
        default_factory=lambda: float(os.environ.get("HB_HARD_DEADLINE", "166"))
    )
    strict_sandbox: bool = field(
        default_factory=lambda: _env_bool("HB_STRICT_SANDBOX", True)
    )
    allow_external_paths: bool = field(
        default_factory=lambda: _env_bool("HB_ALLOW_EXTERNAL_PATHS", False)
    )
    browser_tool_enabled: bool = field(
        default_factory=lambda: _env_bool("HB_BROWSER", True)
    )
    browser_fallback_enabled: bool = field(
        default_factory=lambda: _env_bool("HB_BROWSER_FALLBACK", True)
    )
    search_query_degrade_enabled: bool = field(
        default_factory=lambda: _env_bool(
            "HB_SEARCH_QUERY_DEGRADE", _env_bool("HB_QUERY_DEGRADE", True)
        )
    )
    apply_patch_enabled: bool = field(
        default_factory=lambda: _env_bool("HB_APPLY_PATCH", True)
    )

    # Task budget scoring: score_task() only selects real runtime budgets.
    complexity_base: float = 0.15
    complexity_length_divisor_chars: float = 4000.0
    complexity_length_bonus_max: float = 0.35
    complexity_keyword_bonus: float = 0.15
    complexity_long_text_bonus: float = 0.15
    complexity_hard_at: float = 0.62
    complexity_medium_at: float = 0.35
    medium_max_rounds: int = 14
    medium_max_web_rounds: int = 14
    simple_max_rounds: int = 9
    simple_max_web_rounds: int = 8
    hard_max_playbooks: int = 3
    medium_max_playbooks: int = 3
    simple_max_playbooks: int = 2
    web_route_max_rounds: int = 16
    round_cap_extension: int = 6

    # Answer validation diagnostics (never reject on lexical overlap)
    answer_overlap_min: float = 0.15

    # Network / timeout constants (seconds unless noted)
    search_timeout_s: float = 11.5
    search_timeout_cjk_s: float = 10.5
    search_fallback_timeout_s: float = 5.2
    reader_connect_timeout_s: float = 2.5
    reader_timeout_s: float = 7.0
    mirror_cooldown_s: float = 180
    dead_host_cooldown_s: float = 180
    fetch_retry_backoff_s: float = 0.35
    redirect_follow_timeout_s: float = 12.0
    web_links_timeout_s: float = 10.0

    # Truncation / preview widths (characters)
    tool_archive_preview_chars: int = 180
    memory_snippet_chars: int = 180
    provider_title_chars: int = 180

    started: float = field(default_factory=time.time)
    debug_key: str = ""
    tool_probe: str = ""

    def __post_init__(self) -> None:
        self.absolute_max_rounds = self.max_rounds + 12


settings = Settings()

# Backward-compatible private debug state accessor used by main().
_DEBUG_STATE: Dict[str, str] = {}


def _probe_local_tool_status() -> str:
    """One-line list of compilers actually present on PATH (cached per process)."""
    if settings.tool_probe:
        return settings.tool_probe
    parts = ["python=available"]
    for name in ("gcc", "g++", "clang", "clang++", "cl", "javac"):
        parts.append(f"{name}={'yes' if shutil.which(name) else 'no'}")
    line = ", ".join(parts)
    settings.tool_probe = line
    return line


def redact_sensitive(text: str, key: str = "") -> str:
    out = str(text or "")
    # Short keys (e.g. "k" in unit tests) would mangle ordinary words like
    # "unknown"/"ok" via naive substring replacement; real credentials are long.
    if key and len(str(key)) >= 8:
        out = out.replace(str(key), "[redacted]")
    out = re.sub(r"(?i)(x-harness-[a-z-]+\s*[:=]\s*)\S+", r"\1[redacted]", out)
    out = re.sub(r"(https?://)[^/\s:@]+:[^/\s@]+@", r"\1[redacted]@", out)
    out = re.sub(
        r"(?i)(authorization\s*[:=]\s*bearer\s+)\S+|(bearer\s+)[A-Za-z0-9._\-]{8,}",
        lambda m: (m.group(1) or m.group(2) or "") + "[redacted]",
        out,
    )
    out = re.sub(r"(?i)(['\"]?(?:cookie|set-cookie)['\"]?\s*[:=]\s*)[^\r\n]+", r"\1[redacted]", out)
    out = re.sub(
        r"(?i)(['\"]?(?:api[_-]?key|access[_-]?token|token|secret|password)['\"]?\s*[:=]\s*['\"]?)[^\s'\",;&}\]]+",
        r"\1[redacted]",
        out,
    )
    out = re.sub(
        r"(?i)([?&](?:key|token|api_key|access_token|secret)=)[^&\s#]+",
        r"\1[redacted]",
        out,
    )
    return out


def log(msg: str) -> None:
    """Best-effort diagnostics on stderr; never include credentials."""
    try:
        key = settings.debug_key or _DEBUG_STATE.get("key") or ""
        text = redact_sensitive(str(msg), key)
        print(f"[agent {time.time() - settings.started:6.1f}s] {text}", file=sys.stderr, flush=True)
        log_path = os.environ.get("HB_AGENT_LOG")
        if log_path:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(f"{time.time():.3f} [{time.time() - settings.started:6.1f}s] {text}\n")
    except Exception:
        pass  # ignore: log 自身兜底，避免记录日志时递归报错