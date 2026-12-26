"""Runtime constants, environment flags and diagnostics logging."""

from __future__ import annotations

import os
import re
import shutil
import sys
import time
from typing import Any, Dict

# ---------------------------------------------------------------------------
# Constants / logging
# ---------------------------------------------------------------------------
TRACE_NAME = "agent_trace.jsonl"
HARNESS_INTERNAL_FILES = {TRACE_NAME, "decision_trace.jsonl", "summary.json"}
DECISION_LOG_NAME = "decision_trace.jsonl"
HB_OPEN = "<hb_result>"
HB_CLOSE = "</hb_result>"
MAX_ROUNDS = int(os.environ.get("HB_MAX_ROUNDS", "16"))
MAX_WEB_ROUNDS = int(os.environ.get("HB_MAX_WEB_ROUNDS", "16"))
# Medium tasks get 14 rounds (web_research/multi_site routes get 16); evidence
# driven cap extension adds 6 rounds at a time.  Keep a generous absolute loop
# bound so the loop can still run one wrap-up step after a cap extension.
ABSOLUTE_MAX_ROUNDS = MAX_ROUNDS + 12
MAX_TOOL_TIMEOUT_SECONDS = 120
LIST_FILES_MAX_LINES = 300
LIST_FILES_SHOW_LIMIT = 200
LIST_FILES_MAX_SCAN = 5000
LIST_FILES_TIME_BUDGET = 2.0
LOCAL_PY_SCAN_MAX_FILES = 50
LOCAL_PY_SCAN_MAX_BYTES = 200_000
MAX_TOOL_RESULT_CHARS = 7000
MAX_FETCH_CHARS = 9000
MAX_SEARCH_QUERIES = 4
FINALIZER_MAX_TOKENS = 8192
FINALIZER_LENGTH_RETRY_MAX_TOKENS = 16384
SOFT_DEADLINE_SECONDS = float(os.environ.get("HB_SOFT_DEADLINE", "125"))
HARD_DEADLINE_SECONDS = float(os.environ.get("HB_HARD_DEADLINE", "166"))
STRICT_SANDBOX = (os.environ.get("HB_STRICT_SANDBOX", "1").strip().lower() not in ("0", "false", "no", "off"))
ALLOW_EXTERNAL_PATHS = (os.environ.get("HB_ALLOW_EXTERNAL_PATHS", "0").strip().lower() in ("1", "true", "yes"))

STARTED = time.time()
_DEBUG_STATE = {"key": ""}


def _probe_local_tool_status() -> str:
    """One-line list of compilers actually present on PATH (cached per process)."""
    cached = _DEBUG_STATE.get("tool_probe")
    if isinstance(cached, str) and cached:
        return cached
    parts = ["python=available"]
    for name in ("gcc", "g++", "clang", "clang++", "cl", "javac"):
        parts.append(f"{name}={'yes' if shutil.which(name) else 'no'}")
    line = ", ".join(parts)
    _DEBUG_STATE["tool_probe"] = line
    return line


def redact_sensitive(text: str, key: str = "") -> str:
    out = str(text or "")
    if key:
        out = out.replace(key, "[redacted]")
    out = re.sub(
        r"(?i)(authorization\s*[:=]\s*bearer\s+)\S+|(bearer\s+)[A-Za-z0-9._\-]{8,}",
        lambda m: (m.group(1) or m.group(2) or "") + "[redacted]",
        out,
    )
    out = re.sub(r"(?i)(cookie|set-cookie)\s*[:=][^\r\n]*", r"\1: [redacted]", out)
    out = re.sub(
        r"(?i)((?:api[_-]?key|access[_-]?token|token|secret|password)\s*[:=]\s*['\"]?)[^\s'\",;&]+",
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
        text = redact_sensitive(str(msg), _DEBUG_STATE.get("key") or "")
        print(f"[agent {time.time() - STARTED:6.1f}s] {text}", file=sys.stderr, flush=True)
        log_path = os.environ.get("HB_AGENT_LOG")
        if log_path:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(f"{time.time():.3f} [{time.time() - STARTED:6.1f}s] {text}\n")
    except Exception:
        pass