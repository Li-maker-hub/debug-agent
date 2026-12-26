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

# ---------------------------------------------------------------------------
# Decision scoring constants (unitless 0..1 scores / probabilities)
# ---------------------------------------------------------------------------
COMPLEXITY_BASE = 0.15  # baseline task-complexity score
COMPLEXITY_LENGTH_DIVISOR_CHARS = 4000.0  # prompt chars that yield the max length bonus
COMPLEXITY_LENGTH_BONUS_MAX = 0.35  # cap on the prompt-length bonus
COMPLEXITY_KEYWORD_BONUS = 0.15  # multi-step / table / code keyword bonus
COMPLEXITY_LONG_TEXT_BONUS = 0.15  # long-prompt bonus
COMPLEXITY_HARD_AT = 0.62  # score >= this -> hard label
COMPLEXITY_MEDIUM_AT = 0.35  # score >= this -> medium label
MEDIUM_MAX_ROUNDS = 14  # default round cap for medium tasks
MEDIUM_MAX_WEB_ROUNDS = 14  # web-only round cap for medium tasks
SIMPLE_MAX_ROUNDS = 9  # default round cap for simple tasks
SIMPLE_MAX_WEB_ROUNDS = 8  # web-only round cap for simple tasks
HARD_MAX_PLAYBOOKS = 3  # playbook slots logged for hard tasks
MEDIUM_MAX_PLAYBOOKS = 3  # playbook slots logged for medium tasks
SIMPLE_MAX_PLAYBOOKS = 2  # playbook slots logged for simple tasks
WEB_ROUTE_MAX_ROUNDS = 16  # round cap for web_research/multi_site routes
ROUND_CAP_EXTENSION = 6  # rounds added once when the last 2 steps had fresh evidence

TOOL_USEFULNESS_BASE = 0.55  # usefulness for a non-empty tool output before evidence units
TOOL_USEFULNESS_PER_EVIDENCE = 0.15  # added per structured evidence unit
TOOL_USEFULNESS_MIN_CHARS = 20  # min output length for above-low usefulness, chars
TOOL_USEFULNESS_LOW = 0.2  # usefulness for successful but very short output
ACTION_CONFIDENCE_SWITCH = 0.8  # recorded confidence when switching strategy
ACTION_CONFIDENCE_DEFAULT = 0.65  # recorded confidence for other actions

# Answer validation thresholds/probabilities (unitless 0..1).
ANSWER_OVERLAP_MIN = 0.15  # min answer/evidence token overlap to count as supported
ANSWER_PROB_OK = 0.95  # probability when validation passes
ANSWER_PROB_REJECTED = 0.15  # probability when validation fails
ANSWER_PROB_MULTI_FIELD_PARTIAL = 0.55  # probability for ok answers with multi_field_incomplete
ANSWER_PROB_HONEST_UNCERTAIN_CAP = 0.7  # probability cap for honest "cannot determine"

# ---------------------------------------------------------------------------
# Network / timeout constants (seconds unless noted)
# ---------------------------------------------------------------------------
SEARCH_TIMEOUT_S = 11.5  # primary search wall-clock budget for non-CJK queries
SEARCH_TIMEOUT_CJK_S = 10.5  # primary search wall-clock budget for CJK queries
SEARCH_FALLBACK_TIMEOUT_S = 5.2  # concurrent fallback-provider budget
READER_CONNECT_TIMEOUT_S = 2.5  # reader-proxy connect timeout
READER_TIMEOUT_S = 7.0  # reader-proxy read timeout
MIRROR_COOLDOWN_S = 180  # archive/mirror timeout cooldown
DEAD_HOST_COOLDOWN_S = 180  # blocked/failed host cooldown
FETCH_RETRY_BACKOFF_S = 0.35  # sleep before the single transient fetch retry
REDIRECT_FOLLOW_TIMEOUT_S = 12.0  # client-side redirect follow request timeout
WEB_LINKS_TIMEOUT_S = 10.0  # web_links page fetch timeout

# Truncation / preview widths (characters).
TOOL_ARCHIVE_PREVIEW_CHARS = 180  # chars of tool-output head kept in archived placeholder
MEMORY_SNIPPET_CHARS = 180  # chars for memory line/arg/source snippets
PROVIDER_TITLE_CHARS = 180  # max chars for provider result titles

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
        pass  # ignore: log 自身兜底，避免记录日志时递归报错
