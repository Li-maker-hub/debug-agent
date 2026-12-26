"""Real-model runner for frozen held-out / OOD evaluation sets.

The runner only reads ``tasks.jsonl`` (never ``answers.jsonl``).  Each task is
executed in a fresh temporary workspace via the normal ``agent.py`` CLI; raw
results go under ``evals/heldout_runs/<timestamp>/raw/<id>/`` and scoring is
delegated to ``scripts/report_metrics.py`` with ``--answers``.

Typical usage (PowerShell):

  $env:BASE_URL = "http://127.0.0.1:3065/v1"
  $env:API_KEY = "<gateway key>"
  $env:HB_MODEL = "deepseek-v4.1-flash"
  python evals/run_heldout.py

Reuse for the distribution-shift set:

  python evals/run_heldout.py --tasks evals/ood/tasks.jsonl `
      --answers evals/ood/answers.jsonl --runs-root evals/ood_runs

Smoke run: ``--only w01,w02``; first N tasks: ``--limit 5``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

EVAL_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVAL_DIR.parent
AGENT_PATH = REPO_ROOT / "agent.py"
REPORT_METRICS = REPO_ROOT / "scripts" / "report_metrics.py"
DEFAULT_TASKS = EVAL_DIR / "heldout" / "tasks.jsonl"
DEFAULT_ANSWERS = EVAL_DIR / "heldout" / "answers.jsonl"
DEFAULT_RUNS_ROOT = EVAL_DIR / "heldout_runs"
DEFAULT_TIMEOUT_S = 200.0

PRINT_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Task loading / workspace helpers
# ---------------------------------------------------------------------------
def load_tasks(path: Path) -> List[Dict[str, Any]]:
    tasks: List[Dict[str, Any]] = []
    for line_no, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except Exception as exc:
            raise ValueError(f"invalid task JSON at line {line_no}: {exc}") from exc
        if not isinstance(item, dict):
            raise ValueError(f"task at line {line_no} is not an object")
        tasks.append(item)
    return tasks


def select_tasks(
    tasks: List[Dict[str, Any]],
    only: Optional[str] = None,
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    selected = list(tasks)
    if only:
        wanted = [x.strip() for x in only.split(",") if x.strip()]
        wanted_set = set(wanted)
        selected = [t for t in selected if str(t.get("id")) in wanted_set]
    if limit is not None:
        selected = selected[: max(0, int(limit))]
    return selected


def _safe_task_dirname(task_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", str(task_id or "task")).strip("._")
    return safe or "task"


def write_workspace_files(workspace: Path, files: Dict[str, Any]) -> None:
    """Materialize task['files'] under workspace, rejecting path escapes."""
    for rel, content in (files or {}).items():
        rel_path = Path(str(rel))
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise ValueError(f"task file path escapes workspace: {rel!r}")
        target = workspace / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            target.write_text(content, encoding="utf-8")
        else:
            target.write_text(str(content), encoding="utf-8")


# ---------------------------------------------------------------------------
# Result envelope / telemetry helpers
# ---------------------------------------------------------------------------
def parse_hb_result(stdout: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """Extract the JSON object between the last <hb_result> pair in stdout."""
    text = str(stdout or "").replace("\r\n", "\n").replace("\r", "\n")
    start = text.rfind("<hb_result>")
    if start < 0:
        return None, "missing <hb_result>"
    end = text.find("</hb_result>", start + len("<hb_result>"))
    if end < 0:
        return None, "missing </hb_result>"
    payload = text[start + len("<hb_result>") : end].strip()
    if not payload:
        return None, "empty <hb_result> payload"
    try:
        data = json.loads(payload)
    except Exception as exc:
        return None, f"invalid JSON in <hb_result>: {type(exc).__name__}: {exc}"
    if not isinstance(data, dict):
        return None, "<hb_result> JSON is not an object"
    return data, ""


def count_assistant_rounds(trace_path: Optional[Path]) -> Optional[int]:
    if trace_path is None or not trace_path.is_file():
        return None
    count = 0
    parsed_any = False
    try:
        for line in trace_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except Exception:
                continue
            if not isinstance(item, dict):
                continue
            parsed_any = True
            if item.get("role") == "assistant":
                count += 1
    except Exception:
        return None
    return count if parsed_any else None


def find_debug_summary(debug_dir: Path) -> Optional[Path]:
    if not debug_dir.is_dir():
        return None
    direct = debug_dir / "summary.json"
    if direct.is_file():
        return direct
    candidates = sorted(
        (p for p in debug_dir.glob("summary_*.json") if p.is_file()),
        key=lambda p: (p.stat().st_mtime, p.name),
    )
    return candidates[-1] if candidates else None


def _synthetic_tokens(summary: Dict[str, Any]) -> Optional[int]:
    calls = summary.get("llm_calls")
    total = 0
    seen = False
    if isinstance(calls, list):
        for call in calls:
            if not isinstance(call, dict):
                continue
            for key in ("prompt_tokens", "input_tokens", "completion_tokens", "output_tokens"):
                value = call.get(key)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    total += int(value)
                    seen = True
    if seen:
        return total
    llm_summary = summary.get("llm_summary")
    if isinstance(llm_summary, dict):
        prompt = llm_summary.get("provider_prompt_tokens")
        completion = llm_summary.get("provider_completion_tokens")
        vals = [v for v in (prompt, completion) if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if vals and any(v > 0 for v in vals):
            return int(sum(vals))
    return None


def read_debug_telemetry(debug_dir: Path) -> Dict[str, Any]:
    """Read tokens/contract_source/gate from debug summary; missing -> None."""
    summary_path = find_debug_summary(debug_dir)
    result: Dict[str, Any] = {
        "tokens": None,
        "contract_source": None,
        "contract_calls": None,
        "model_calls": None,
        "gate": None,
        "model_unavailable": False,
        "submission_blocked": False,
        "summary_file": str(summary_path) if summary_path else None,
        "summary_loaded": False,
        "summary_warning": None,
    }
    if summary_path is None:
        result["summary_warning"] = (
            "debug summary missing; falling back to hb_result error field"
        )
        return result
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8", errors="replace"))
    except Exception as exc:
        result["summary_warning"] = (
            f"debug summary unreadable ({type(exc).__name__}); "
            "falling back to hb_result error field"
        )
        return result
    if not isinstance(summary, dict):
        result["summary_warning"] = (
            "debug summary is not a JSON object; falling back to hb_result error field"
        )
        return result
    result["summary_loaded"] = True
    result["tokens"] = _synthetic_tokens(summary)
    source = summary.get("contract_source")
    result["contract_source"] = str(source) if isinstance(source, str) and source else None
    calls = summary.get("llm_calls")
    if isinstance(calls, list):
        result["model_calls"] = len(calls)
        result["contract_calls"] = sum(
            1 for call in calls
            if isinstance(call, dict) and str(call.get("phase") or "") == "contract"
        )
    gate_raw = summary.get("gate")
    if isinstance(gate_raw, dict):
        reasons = gate_raw.get("reasons")
        reason_list = [str(x) for x in reasons] if isinstance(reasons, list) else []
        llm_summary = summary.get("llm_summary")
        llm_model_unavailable = (
            bool(llm_summary.get("model_unavailable"))
            if isinstance(llm_summary, dict) else False
        )
        model_unavailable_raw = gate_raw.get("model_unavailable")
        model_unavailable = (
            bool(model_unavailable_raw)
            if isinstance(model_unavailable_raw, bool)
            else (llm_model_unavailable or "model_unavailable" in reason_list)
        )
        submission_blocked = bool(gate_raw.get("submission_blocked"))
        result["model_unavailable"] = model_unavailable
        result["submission_blocked"] = submission_blocked
        result["gate"] = {
            "ok": gate_raw.get("ok"),
            "used_fallback": gate_raw.get("used_fallback"),
            "submission_blocked": submission_blocked,
            "model_unavailable": model_unavailable,
            "reasons": reason_list,
        }
    return result


def resolve_runner_status(
    telemetry: Dict[str, Any],
    existing_error: Any = None,
) -> Tuple[Any, bool, bool, Optional[str]]:
    """Recover error/model_unavailable/submission_blocked from telemetry.

    ``<hb_result>`` only carries answer/outputs/trace, so the legacy
    ``error`` field is absent.  The debug summary gate is authoritative when
    present; when the summary is missing, keep any legacy error and attach a
    warning so callers can surface the fallback.
    """
    gate = telemetry.get("gate") if isinstance(telemetry.get("gate"), dict) else None
    loaded = bool(telemetry.get("summary_loaded"))
    warning = telemetry.get("summary_warning")
    if warning is not None:
        warning = str(warning)
    model_unavailable = bool(telemetry.get("model_unavailable"))
    submission_blocked = bool(telemetry.get("submission_blocked"))
    error = existing_error
    if isinstance(error, dict):
        etype = str(error.get("type") or "")
        if etype == "model_unavailable":
            model_unavailable = True
            submission_blocked = True
        elif etype == "submission_gate_failed":
            submission_blocked = True
    if loaded and gate is not None and error is None:
        reasons = list(gate.get("reasons") or [])
        if model_unavailable:
            error = {
                "type": "model_unavailable",
                "message": "model service timeout or failure; no model response succeeded",
                "reasons": reasons,
            }
            submission_blocked = True
        elif submission_blocked or gate.get("ok") is False:
            error = {
                "type": "submission_gate_failed",
                "reasons": reasons,
            }
    return error, model_unavailable, submission_blocked, warning


# ---------------------------------------------------------------------------
# Subprocess execution
# ---------------------------------------------------------------------------
def _kill_process_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5.0,
            )
        else:
            os.killpg(os.getpgid(proc.pid), 9)
    except Exception:
        pass
    try:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=2.0)
    except Exception:
        pass


def _decode(data: Any) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return str(data)


def _redact_and_truncate(text: str, key: str, limit: int = 2000) -> str:
    out = str(text or "")
    if key:
        out = out.replace(key, "[redacted]")
    return out[:limit]


def build_task_env(debug_dir: Path, model: str) -> Dict[str, str]:
    env = os.environ.copy()
    env["HB_MODEL"] = model
    env["HB_AGENT_DEBUG_DIR"] = str(debug_dir)
    # Default strict sandbox is enabled by dsh.config when the env var is unset.
    env.pop("HB_STRICT_SANDBOX", None)
    env.pop("HB_PROMPT", None)
    # Do not leak the runner's model credentials into tool subprocess environments.
    env.pop("API_KEY", None)
    env.pop("BASE_URL", None)
    no_proxy = env.get("NO_PROXY") or env.get("no_proxy") or ""
    env["NO_PROXY"] = (no_proxy + ",127.0.0.1,localhost").strip(",")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def run_one_task(
    task: Dict[str, Any],
    *,
    base_url: str,
    api_key: str,
    model: str,
    run_dir: Path,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> Dict[str, Any]:
    task_id = str(task.get("id") or "task")
    category = str(task.get("category") or "unknown")
    prompt = str(task.get("prompt") or "")
    safe_id = _safe_task_dirname(task_id)
    raw_dir = Path(run_dir) / "raw" / safe_id
    debug_dir = (raw_dir / "debug").resolve()
    raw_dir.mkdir(parents=True, exist_ok=True)
    debug_dir.mkdir(parents=True, exist_ok=True)

    workspace = Path(tempfile.mkdtemp(prefix=f"hb_heldout_{safe_id}_"))
    started = time.monotonic()
    timed_out = False
    exit_code: Optional[int] = None
    stdout = ""
    stderr = ""
    error: Any = None
    answer = ""
    trace_value: Any = None
    hb_result_valid = False
    try:
        try:
            write_workspace_files(workspace, task.get("files") or {})
        except Exception as exc:
            error = {"type": "workspace_error", "message": f"{type(exc).__name__}: {exc}"}
        else:
            cmd = [
                sys.executable,
                str(AGENT_PATH),
                "--baseurl",
                base_url,
                "--key",
                api_key,
                "prompt",
                prompt,
            ]
            popen_kwargs: Dict[str, Any] = {
                "cwd": str(workspace),
                "env": build_task_env(debug_dir, model),
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
            }
            if os.name == "nt":
                popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            else:
                popen_kwargs["start_new_session"] = True
            proc = subprocess.Popen(cmd, **popen_kwargs)
            try:
                out_b, err_b = proc.communicate(timeout=float(timeout_s))
                stdout = _decode(out_b)
                stderr = _decode(err_b)
                exit_code = proc.returncode
            except subprocess.TimeoutExpired as exc:
                timed_out = True
                stdout = _decode(exc.stdout)
                stderr = _decode(exc.stderr)
                _kill_process_tree(proc)
                try:
                    tail_out, tail_err = proc.communicate(timeout=3.0)
                    stdout += _decode(tail_out)
                    stderr += _decode(tail_err)
                except Exception:
                    pass
                exit_code = proc.returncode
                error = {"type": "timeout", "message": f"timed out after {timeout_s}s"}

            data, parse_error = parse_hb_result(stdout)
            hb_result_valid = data is not None
            if data is not None:
                answer = str(data.get("answer") or "").strip()
                trace_value = data.get("trace")
                # Legacy protocol field: kept as a fallback when a summary is
                # missing, but the three-field protocol no longer emits it.
                if data.get("error") is not None:
                    error = data.get("error")
            elif not timed_out:
                error = {"type": "hb_result_parse_error", "message": parse_error}

        elapsed_s = round(time.monotonic() - started, 3)
        trace_path = workspace / "agent_trace.jsonl"
        if not trace_path.is_file() and isinstance(trace_value, str) and trace_value:
            candidate = Path(trace_value)
            if not candidate.is_absolute():
                candidate = workspace / candidate
            if candidate.is_file():
                trace_path = candidate
        rounds = count_assistant_rounds(trace_path)
        telemetry = read_debug_telemetry(debug_dir)
        error, model_unavailable, submission_blocked, status_warning = resolve_runner_status(
            telemetry, error
        )
        warnings: List[str] = []
        if status_warning:
            warnings.append(status_warning)
            print(f"[runner][WARN] {task_id}: {status_warning}", file=sys.stderr, flush=True)

        result: Dict[str, Any] = {
            "id": task_id,
            "category": category,
            "prompt": prompt,
            "answer": answer,
            "trace": trace_value,
            "error": error,
            "model_unavailable": model_unavailable,
            "submission_blocked": submission_blocked,
            "warnings": warnings,
            "exit_code": exit_code,
            "elapsed_s": elapsed_s,
            "timed_out": timed_out,
            "hb_result_valid": hb_result_valid,
            "rounds": rounds,
            "tokens": telemetry["tokens"],
            "gate": telemetry["gate"],
            "contract_source": telemetry["contract_source"],
            "contract_calls": telemetry["contract_calls"],
            "model_calls": telemetry["model_calls"],
            "summary_file": telemetry["summary_file"],
            "stdout": _redact_and_truncate(stdout, api_key),
            "stderr": _redact_and_truncate(stderr, api_key),
        }
        (raw_dir / "result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return result
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def prediction_row(result: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": result.get("id"),
        "category": result.get("category"),
        "answer": result.get("answer", ""),
        "error": result.get("error"),
        "model_unavailable": bool(result.get("model_unavailable")),
        "submission_blocked": bool(result.get("submission_blocked")),
        "rounds": result.get("rounds"),
        "tokens": result.get("tokens"),
        "elapsed_s": result.get("elapsed_s"),
        "exit_code": result.get("exit_code"),
        "timed_out": result.get("timed_out", False),
        "hb_result_valid": result.get("hb_result_valid", False),
        "gate": result.get("gate"),
        "contract_source": result.get("contract_source"),
        "contract_calls": result.get("contract_calls"),
        "model_calls": result.get("model_calls"),
    }


# ---------------------------------------------------------------------------
# Manifest check / scoring / reporting
# ---------------------------------------------------------------------------
def verify_manifests() -> Tuple[bool, str]:
    try:
        proc = subprocess.run(
            [sys.executable, str(REPORT_METRICS), "--verify-manifests"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    except Exception as exc:
        return False, f"manifest verification failed to launch: {type(exc).__name__}: {exc}"
    combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    return proc.returncode == 0, combined


def mask_base_url(base_url: str) -> str:
    try:
        parts = urlsplit(str(base_url or ""))
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        if not parts.scheme or not host:
            return "<redacted>"
        return f"{parts.scheme}://{host}{parts.path}"
    except Exception:
        return "<redacted>"


def score_run(run_dir: Path, answers_path: Path) -> Tuple[int, str]:
    metrics_path = run_dir / "metrics.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(REPORT_METRICS),
            # Score the whole run dir so debug summaries (plan/verify/samples/
            # model routing) and tasks.jsonl difficulty metadata are included.
            "--input",
            str(run_dir),
            "--answers",
            str(answers_path),
            "--out",
            str(metrics_path),
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = (proc.stdout or "").strip()
    if proc.stderr and proc.stderr.strip():
        if output:
            output += "\n"
        output += proc.stderr.strip()
    return proc.returncode, output


def print_aggregate_summary(metrics: Dict[str, Any]) -> None:
    by_category = metrics.get("by_category") or {}
    print("\n## Category summary")
    print("| category | n | task_success_rate | field_accuracy | avg_rounds | avg_tokens | avg_elapsed_s |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    for cat in sorted(by_category):
        c = by_category[cat]
        success = c.get("task_success_rate", 0.0) * 100
        field_acc = c.get("field_accuracy", 0.0) * 100
        print(
            f"| {cat} | {c.get('n', 0)} | "
            f"{success:.1f}% ({c.get('task_successes', 0)}/{c.get('n', 0)}) | "
            f"{field_acc:.1f}% | "
            f"{c.get('avg_rounds') if c.get('avg_rounds') is not None else 'n/a'} | "
            f"{c.get('avg_tokens') if c.get('avg_tokens') is not None else 'n/a'} | "
            f"{c.get('avg_elapsed_s') if c.get('avg_elapsed_s') is not None else 'n/a'} |"
        )
    labels = metrics.get("failure_labels_zh") or {}
    failures = metrics.get("failure_categories") or {}
    print("\n## Failure distribution (8 classes)")
    print("| class | count |")
    print("|---|---:|")
    for key, count in failures.items():
        label = labels.get(key, "")
        print(f"| {label + ' ' if label else ''}({key}) | {count} |")


def _print_progress(done: int, total: int, result: Dict[str, Any]) -> None:
    task_id = result.get("id")
    elapsed = result.get("elapsed_s")
    elapsed_text = f"{float(elapsed):.1f}s" if isinstance(elapsed, (int, float)) else "n/a"
    if result.get("timed_out"):
        status = "失败(timeout)"
    elif result.get("exit_code") != 0:
        status = f"失败(exit={result.get('exit_code')})"
    elif not result.get("hb_result_valid"):
        status = "失败(invalid_hb_result)"
    else:
        status = "ok"
    with PRINT_LOCK:
        print(f"[{done}/{total}] {task_id} {status} {elapsed_text}", flush=True)


def _display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except Exception:
        return str(path)


def _new_run_dir(runs_root: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = runs_root / stamp
    suffix = 1
    while candidate.exists():
        candidate = runs_root / f"{stamp}_{suffix}"
        suffix += 1
    candidate.mkdir(parents=True, exist_ok=False)
    return candidate


def _is_model_unavailable_result(result: Dict[str, Any]) -> bool:
    if result.get("model_unavailable"):
        return True
    error = result.get("error")
    return isinstance(error, dict) and error.get("type") == "model_unavailable"


def _execute_single_run(
    args: argparse.Namespace,
    *,
    base_url: str,
    api_key: str,
    model: str,
    tasks: List[Dict[str, Any]],
    answers_path: Path,
    runs_root: Path,
    repeat_index: int,
    repeat_total: int,
) -> Tuple[int, Path]:
    run_dir = _new_run_dir(runs_root).resolve()
    started_wall = time.monotonic()
    started_at = datetime.now().astimezone().isoformat(timespec="seconds")

    results_by_id: Dict[str, Dict[str, Any]] = {}
    done = 0
    total = len(tasks)
    with ThreadPoolExecutor(max_workers=args.parallel) as pool:
        future_map = {
            pool.submit(
                run_one_task,
                task,
                base_url=base_url,
                api_key=api_key,
                model=model,
                run_dir=run_dir,
                timeout_s=args.timeout,
            ): str(task.get("id"))
            for task in tasks
        }
        for future in as_completed(future_map):
            task_id = future_map[future]
            try:
                result = future.result()
            except Exception as exc:
                result = {
                    "id": task_id,
                    "category": next(
                        (str(t.get("category") or "unknown") for t in tasks if str(t.get("id")) == task_id),
                        "unknown",
                    ),
                    "answer": "",
                    "error": {"type": "runner_error", "message": f"{type(exc).__name__}: {exc}"},
                    "model_unavailable": False,
                    "submission_blocked": False,
                    "warnings": [],
                    "exit_code": None,
                    "elapsed_s": None,
                    "timed_out": False,
                    "hb_result_valid": False,
                    "rounds": None,
                    "tokens": None,
                    "gate": None,
                    "contract_source": None,
                    "contract_calls": None,
                    "model_calls": None,
                }
                raw_dir = run_dir / "raw" / _safe_task_dirname(task_id)
                raw_dir.mkdir(parents=True, exist_ok=True)
                (raw_dir / "result.json").write_text(
                    json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
            results_by_id[task_id] = result
            done += 1
            _print_progress(done, total, result)

    ordered_results = [results_by_id[str(task.get("id"))] for task in tasks]
    predictions_path = run_dir / "predictions.jsonl"
    with predictions_path.open("w", encoding="utf-8", newline="\n") as fh:
        for result in ordered_results:
            fh.write(json.dumps(prediction_row(result), ensure_ascii=False) + "\n")

    wall_s = round(time.monotonic() - started_wall, 3)
    finished_at = datetime.now().astimezone().isoformat(timespec="seconds")
    run_meta = {
        "model": model,
        "baseurl": mask_base_url(base_url),
        "parallel": args.parallel,
        "started_at": started_at,
        "finished_at": finished_at,
        "repeat_index": repeat_index,
        "repeat_total": repeat_total,
        "total": total,
        "wall_time_s": wall_s,
        "timeout_s": args.timeout,
        "tasks_file": _display_path(Path(args.tasks)),
        "answers_file": _display_path(answers_path),
    }
    (run_dir / "run_meta.json").write_text(
        json.dumps(run_meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    timeouts = sum(1 for r in ordered_results if r.get("timed_out"))
    invalid = sum(1 for r in ordered_results if not r.get("hb_result_valid"))
    model_unavailable = sum(1 for r in ordered_results if _is_model_unavailable_result(r))
    if model_unavailable or (total and timeouts / total >= 0.2):
        print(
            f"[WARNING] API/timeout anomaly detected: model_unavailable={model_unavailable}, "
            f"timeouts={timeouts}/{total}, invalid_hb_result={invalid}/{total}",
            flush=True,
        )

    score_rc, score_output = score_run(run_dir, answers_path)
    if score_output:
        print(score_output, flush=True)
    if score_rc != 0:
        print(
            f"report_metrics failed with exit code {score_rc}; raw results remain under {run_dir}",
            file=sys.stderr,
        )
        return score_rc, run_dir

    metrics_path = run_dir / "metrics.json"
    try:
        metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"failed to read {metrics_path}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2, run_dir
    print_aggregate_summary(metrics)
    print(
        f"\n## Elapsed\nwall_time_s={wall_s} total_tasks={total} "
        f"avg_task_elapsed_s={(metrics.get('primary') or {}).get('avg_elapsed_s')}"
    )
    print(f"\nrun_dir: {run_dir}")
    return 0, run_dir


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the real agent on a frozen eval set and score via report_metrics.py."
    )
    parser.add_argument("--tasks", default=str(DEFAULT_TASKS), help="tasks.jsonl path (default: heldout).")
    parser.add_argument("--answers", default=str(DEFAULT_ANSWERS), help="answers.jsonl path used only for scoring.")
    parser.add_argument("--runs-root", default=str(DEFAULT_RUNS_ROOT), help="Directory for timestamped run dirs.")
    parser.add_argument("--parallel", type=int, default=4, help="Concurrent task workers (default: 4).")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S, help="Per-task timeout seconds (default: 200).")
    parser.add_argument("--repeat", type=int, default=1, help="Run the selected set N times, each in a new timestamped run dir (default: 1).")
    parser.add_argument("--only", default="", help="Comma-separated task ids for a smoke run.")
    parser.add_argument("--limit", type=int, default=None, help="Run only the first N selected tasks.")
    parser.add_argument("--base-url", "--baseurl", dest="base_url", default="", help="Model base URL (or env BASE_URL).")
    parser.add_argument("--api-key", "--key", dest="api_key", default="", help="Model API key (or env API_KEY).")
    parser.add_argument("--model", default="", help="Model name (or env HB_MODEL).")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.parallel < 1:
        print("--parallel must be >= 1", file=sys.stderr)
        return 2
    if args.repeat < 1:
        print("--repeat must be >= 1", file=sys.stderr)
        return 2

    base_url = (args.base_url or os.environ.get("BASE_URL") or "").strip()
    api_key = (args.api_key or os.environ.get("API_KEY") or "").strip()
    model = (args.model or os.environ.get("HB_MODEL") or "").strip()
    missing = [
        name for name, value in (("BASE_URL", base_url), ("API_KEY", api_key), ("HB_MODEL", model))
        if not value
    ]
    if missing:
        print(
            "missing model configuration: " + ", ".join(missing)
            + " (set env vars BASE_URL/API_KEY/HB_MODEL or pass --base-url/--api-key/--model)",
            file=sys.stderr,
        )
        return 2

    tasks_path = Path(args.tasks).expanduser()
    answers_path = Path(args.answers).expanduser()
    if not tasks_path.is_file():
        print(f"tasks file not found: {tasks_path}", file=sys.stderr)
        return 2
    if not answers_path.is_file():
        print(f"answers file not found: {answers_path}", file=sys.stderr)
        return 2

    ok, verify_output = verify_manifests()
    if not ok:
        print("manifest verification failed; aborting before running tasks", file=sys.stderr)
        if verify_output:
            print(verify_output, file=sys.stderr)
        return 2
    print("[verify] heldout/ood manifests ok", flush=True)

    all_tasks = load_tasks(tasks_path)
    tasks = select_tasks(all_tasks, args.only, args.limit)
    if not tasks:
        print("no tasks selected", file=sys.stderr)
        return 2

    runs_root = Path(args.runs_root).expanduser().resolve()
    overall_rc = 0
    for repeat_index in range(1, args.repeat + 1):
        if args.repeat > 1:
            print(f"[repeat {repeat_index}/{args.repeat}]", flush=True)
        rc, _run_dir = _execute_single_run(
            args,
            base_url=base_url,
            api_key=api_key,
            model=model,
            tasks=tasks,
            answers_path=answers_path,
            runs_root=runs_root,
            repeat_index=repeat_index,
            repeat_total=args.repeat,
        )
        if rc != 0:
            overall_rc = rc
    return overall_rc


if __name__ == "__main__":
    raise SystemExit(main())