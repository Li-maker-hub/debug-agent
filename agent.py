"""Thin CLI entry point for the debug-agent (implementation lives in dsh)."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

_ROOT = str(Path(__file__).resolve().parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from dsh import loop as dsh_loop  # noqa: E402
from dsh import model as dsh_model  # noqa: E402
from dsh.config import log, redact_sensitive, settings  # noqa: E402
from dsh.trace import TraceWriter, make_external_trace_path  # noqa: E402


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception as exc:
            log(f"main: 忽略 {type(exc).__name__}: {exc}")
    try:
        base_url, key, prompt = dsh_model.parse_args(sys.argv[1:])
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 2
    settings.debug_key = key
    if any(ord(ch) > 127 for ch in base_url) or any(ord(ch) > 127 for ch in key):
        print("baseurl/key contains non-ASCII characters", file=sys.stderr)
        return 2

    answer = "Unable to determine."
    outputs: List[Dict[str, str]] = []
    trace_path = make_external_trace_path(settings.trace_name)
    gate_report: Dict[str, Any] = {
        "ok": False, "reasons": [], "warnings": [], "submission_blocked": True,
    }
    try:
        answer, outputs, trace_path, gate_report = dsh_loop.run_agent(base_url, key, prompt)
    except Exception as exc:
        log(f"FATAL: {type(exc).__name__}: {dsh_model.sanitize_error(str(exc), key)}")
        try:
            trace_path = make_external_trace_path(settings.trace_name)
            if not trace_path.exists():
                trace = TraceWriter(trace_path)
                trace.add("user", content=prompt[:8000])
                trace.add("assistant", content=answer)
                trace.close()
        except Exception as exc:
            log(f"main: 忽略 {type(exc).__name__}: {exc}")

    safe_answer = redact_sensitive(str(answer or "Unable to determine."), key).strip() or "Unable to determine."
    safe_outputs: List[Any] = []
    for item in outputs or []:
        if isinstance(item, dict):
            safe_outputs.append({
                k: (redact_sensitive(v, key) if isinstance(v, str) and k != "path" else v)
                for k, v in item.items()
            })
        else:
            safe_outputs.append(item)
    result: Dict[str, Any] = {
        "answer": safe_answer,
        "outputs": safe_outputs,
        "trace": str(trace_path.resolve()),
    }
    # The runner protocol allows exactly these three fields in <hb_result>.
    # Keep failure diagnostics on stderr instead of adding a fourth JSON key.
    error_info: Dict[str, Any] | None = None
    if gate_report.get("model_unavailable"):
        error_info = {
            "type": "model_unavailable",
            "message": "model service timeout or failure; no model response succeeded",
            "reasons": list(gate_report.get("reasons") or []),
        }
    elif gate_report.get("submission_blocked") or not gate_report.get("ok"):
        error_info = {
            "type": "submission_gate_failed",
            "reasons": list(gate_report.get("reasons") or []),
        }
    if error_info is not None:
        log("submission status: " + json.dumps(error_info, ensure_ascii=False))
    # Give the model gateway a brief window to finish asynchronous token-usage
    # accounting before the runner uploads the answer immediately on exit.
    time.sleep(4.0)
    print(settings.hb_open)
    print(json.dumps(result, ensure_ascii=False))
    print(settings.hb_close)
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    _rc = main()
    # A timed-out tool can leave non-daemon ThreadPoolExecutor workers running in
    # background daemon threads; Python's exit hooks would otherwise join them and
    # cause the runner to record a timeout even after <hb_result> was printed.
    # Keep main() returning normally for in-process callers/tests, and hard-exit
    # only for the real CLI process once stdout/stderr are flushed.
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        if os.environ.get("HB_NO_HARD_EXIT", "").strip() not in ("1", "true", "yes"):
            os._exit(_rc)
    raise SystemExit(_rc)