"""Thin CLI entry point and compatibility facade for the debug-agent.

The implementation lives in the :mod:`dsh` package.  This module keeps the
historical ``import agent`` surface intact (including monkeypatch-friendly
module attributes) while ``main`` remains the bench-runner entry point.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import time
import types
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import requests

_ROOT = str(Path(__file__).resolve().parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# Importing dsh.net installs the IPv4-first socket.getaddrinfo wrapper.
from dsh.agent_contract import OutputContract  # noqa: E402
from dsh.memory import WorkingMemory  # noqa: E402
from dsh.answer import (  # noqa: E402
    _answers_conflict,
    _clean_output_pattern_region,
    _clean_strict_only_text,
    _extract_strict_answer_shape,
    _final_gate_rewrite_answer,
    _finalizer_empty_note,
    _latest_missing_clue,
    _looks_like_output_pattern_text,
    _output_pattern_field_regex,
    _output_pattern_regions,
    _output_pattern_to_regex,
    _prompt_output_pattern_regexes,
    clean_final_answer,
    coverage_gate_issue,
    detect_truncated_long_answer,
    extract_direct_chain_path_candidate,
    extract_output_pattern_answer,
    extract_parsed_counts,
    extract_prompt_total_count,
    extract_research_computed_candidate,
    is_abstain_answer,
    parse_last_crawl_status,
    parse_web_fetch_coverage,
    strict_only_output_prompt,
    strict_output_format_issue,
    submission_fallback_answer,
)
from dsh.config import (  # noqa: E402
    ABSOLUTE_MAX_ROUNDS,
    ALLOW_EXTERNAL_PATHS,
    DECISION_LOG_NAME,
    FINALIZER_LENGTH_RETRY_MAX_TOKENS,
    FINALIZER_MAX_TOKENS,
    HARD_DEADLINE_SECONDS,
    HARNESS_INTERNAL_FILES,
    HB_CLOSE,
    HB_OPEN,
    LIST_FILES_MAX_LINES,
    LIST_FILES_MAX_SCAN,
    LIST_FILES_SHOW_LIMIT,
    LIST_FILES_TIME_BUDGET,
    LOCAL_PY_SCAN_MAX_BYTES,
    LOCAL_PY_SCAN_MAX_FILES,
    MAX_FETCH_CHARS,
    MAX_ROUNDS,
    MAX_SEARCH_QUERIES,
    MAX_TOOL_RESULT_CHARS,
    MAX_TOOL_TIMEOUT_SECONDS,
    MAX_WEB_ROUNDS,
    SOFT_DEADLINE_SECONDS,
    STARTED,
    STRICT_SANDBOX,
    TRACE_NAME,
    _DEBUG_STATE,
    _probe_local_tool_status,
    log,
    redact_sensitive,
)
from dsh.decision import (  # noqa: E402
    JevDecisionLayer,
    _apply_web_route_budget,
    _extend_round_caps_after_evidence,
    _tool_result_failed,
)
from dsh.fetching import FetchService  # noqa: E402
from dsh.loop import (  # noqa: E402
    AgentLoop,
    RunState,
    _archive_tool_content,
    _compress_tool_output,
    collapse_old_tool_messages,
    execute_tool_calls,
    parse_dsml_tool_calls,
    parse_tool_arguments,
    run_agent,
    trim_messages,
)
from dsh.model import (  # noqa: E402
    _budget_timeout,
    call_model,
    clean_message_payload,
    discover_model,
    estimate_messages_tokens,
    parse_args,
    record_llm_call,
    sanitize_error,
)
from dsh.net import (  # noqa: E402
    _CLIENT_REDIRECT_HINT_MAX_CHARS,
    _DATE_IN_TEXT_RE,
    _ORIGINAL_GETADDRINFO,
    HTML_HEADERS_MOBILE,
    HTML_HEADERS_PC,
    MOBILE_UA,
    PC_UA,
    _html_image_variants_hint,
    _install_ipv4_preference,
    _is_private_ip,
    _prefer_ipv4_getaddrinfo,
    date_span_hint,
    decode_bytes,
    extract_client_redirect,
    is_archive_mirror,
    is_private_host,
    registrable_host,
    safe_filename_from_url,
)
from dsh.prompts import (  # noqa: E402
    FINALIZE_PROMPT,
    FINALIZER_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
)
from dsh.providers import (  # noqa: E402
    _BAIDU_BLOCKED_UNTIL,
    _PROVIDER_STATE,
    baidu_search,
    bing_search,
    decode_toutiao_url,
    plugin_search_jobs,
    skill_search,
    so360_search,
    toutiao_search,
    wikipedia_search,
)
from dsh.sandbox import (  # noqa: E402
    _PY_FORBIDDEN_IMPORT_ROOTS,
    _STRICT_SANDBOX_RUNTIME_RUNNER,
    Sandbox,
    _python_dynamic_violation,
    _python_import_violation,
    _python_module_forbidden,
    _terminate_process_tree,
    _workspace_python_import_violation,
    run_jobs_bounded,
    run_subprocess_bounded,
    run_with_hard_timeout,
)
from dsh.skills import (  # noqa: E402
    SKILL_REGISTRY,
    SKILLS_DIR,
    ZH_INSTRUCTION_PHRASES,
    ZH_STOP_TERMS,
    _has_visual_attachment,
    _playbook_choice,
    _semantic_cosine,
    _semantic_terms,
    _skill_search_text,
    load_skills,
    select_playbooks,
    semantic_choice,
    session_search_providers,
    skills_prompt_block,
)
from dsh.textutil import (  # noqa: E402
    STOPWORDS,
    _URL_TEXT_RE,
    _extract_urls_from_text,
    _is_pagination_link,
    _parse_fetch_receipt,
    _url_seen_key,
    canonical_url,
    clean_inline,
    content_tokens,
    relevance_score,
)
from dsh.tools import (  # noqa: E402
    TOOLS,
    ToolExecutor,
    ToolResult,
    tool_def,
)
from dsh.trace import TraceWriter  # noqa: E402
from dsh.workspace import Workspace  # noqa: E402


class _AgentFacadeModule(types.ModuleType):
    """Propagate monkeypatches on ``agent`` to the owning dsh modules."""

    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name, value)
        if name.startswith("__"):
            return
        for mod_name, mod in list(sys.modules.items()):
            if mod is self or not (mod_name == "dsh" or mod_name.startswith("dsh.")):
                continue
            mod_dict = getattr(mod, "__dict__", None)
            if mod_dict is not None and name in mod_dict:
                try:
                    mod_dict[name] = value
                except Exception:
                    pass


sys.modules[__name__].__class__ = _AgentFacadeModule


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    try:
        base_url, key, prompt = parse_args(sys.argv[1:])
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 2
    _DEBUG_STATE["key"] = key
    if any(ord(ch) > 127 for ch in base_url) or any(ord(ch) > 127 for ch in key):
        print("baseurl/key contains non-ASCII characters", file=sys.stderr)
        return 2

    answer = "Unable to determine."
    outputs: List[Dict[str, str]] = []
    trace_path = Path.cwd().resolve() / TRACE_NAME
    gate_report: Dict[str, Any] = {
        "ok": False,
        "reasons": [],
        "warnings": [],
        "probability": 0.0,
        "evidence_overlap": 0.0,
        "honest_uncertain": False,
        "submission_blocked": True,
    }
    try:
        answer, outputs, trace_path, gate_report = run_agent(base_url, key, prompt)
    except Exception as exc:
        log(f"FATAL: {type(exc).__name__}: {sanitize_error(str(exc), key)}")
        try:
            trace_path = Path.cwd().resolve() / TRACE_NAME
            if not trace_path.exists():
                trace = TraceWriter(trace_path)
                trace.add("user", content=prompt[:8000])
                trace.add("assistant", content=answer)
                trace.close()
        except Exception:
            pass

    result = {
        "answer": str(answer or "Unable to determine.").strip() or "Unable to determine.",
        "outputs": outputs,
        "trace": str(trace_path.resolve()),
    }
    if gate_report.get("model_unavailable"):
        result["error"] = {
            "type": "model_unavailable",
            "message": "model service timeout or failure; no model response succeeded",
            "reasons": list(gate_report.get("reasons") or []),
        }
    elif gate_report.get("submission_blocked") or not gate_report.get("ok"):
        result["error"] = {
            "type": "submission_gate_failed",
            "reasons": list(gate_report.get("reasons") or []),
        }
    print(HB_OPEN)
    print(json.dumps(result, ensure_ascii=False))
    print(HB_CLOSE)
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())