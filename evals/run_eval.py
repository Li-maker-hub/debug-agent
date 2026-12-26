"""Run offline replay evals against agent.py using scripted local tools.

Each ``cases/*.json`` file describes a prompt, workspace files, a scripted
assistant response queue, and the expected answer.  The runner starts a local
``replay_model.ReplayModelServer`` per case, invokes the real CLI subprocess in
a temporary workspace, validates the ``<hb_result>`` envelope and trace file,
prints a pass/fail table, and writes ``evals/report.json``.  Exits non-zero if
any case fails.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

EVAL_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVAL_DIR.parent
AGENT_PATH = REPO_ROOT / "agent.py"
DEFAULT_CASES_DIR = EVAL_DIR / "cases"
DEFAULT_REPORT_PATH = EVAL_DIR / "report.json"

try:
    from replay_model import ReplayModelServer
except ImportError:  # pragma: no cover - when imported as a package module
    from .replay_model import ReplayModelServer  # type: ignore


_REFUSAL_RE = re.compile(
    r"^(?:无法确定|无法回答|不能确定|不确定|不知道|暂无法确定|"
    r"unable\s+to\s+determine|cannot\s+determine|can't\s+determine|unknown)"
    r"(?:\s|[。.!！:：;；,，(（].*)?$",
    re.I,
)


def is_refusal_answer(answer: str) -> bool:
    return bool(_REFUSAL_RE.match(str(answer or "").strip()))


def parse_hb_result(stdout: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """Parse stdout as exactly one three-line <hb_result> envelope."""
    text = str(stdout or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if text.count("<hb_result>") != 1 or text.count("</hb_result>") != 1:
        return None, f"expected exactly one <hb_result> block, got stdout={text[:240]!r}"
    lines = text.split("\n")
    if len(lines) != 3:
        return None, f"expected exactly 3 stdout lines, got {len(lines)}: {lines[:6]!r}"
    if lines[0].strip() != "<hb_result>" or lines[2].strip() != "</hb_result>":
        return None, f"malformed <hb_result> delimiters: {lines[:3]!r}"
    try:
        data = json.loads(lines[1])
    except Exception as exc:
        return None, f"invalid JSON in <hb_result>: {type(exc).__name__}: {exc}"
    if not isinstance(data, dict):
        return None, "hb_result JSON is not an object"
    missing = [key for key in ("answer", "outputs", "trace") if key not in data]
    if missing:
        return None, f"hb_result missing keys: {missing}"
    if not isinstance(data.get("outputs"), list):
        return None, "hb_result outputs is not a list"
    if not isinstance(data.get("trace"), str) or not data.get("trace", "").strip():
        return None, "hb_result trace is not a non-empty path string"
    return data, ""


def check_expectation(answer: str, expect: Dict[str, Any]) -> Tuple[bool, List[str], str]:
    """Check answer against exact/regex matchers or an allowed refusal."""
    if not isinstance(expect, dict):
        return False, [], "expect must be an object"
    answer_text = str(answer or "").strip()
    criteria: List[str] = []
    problems: List[str] = []
    if expect.get("allow_refusal") and is_refusal_answer(answer_text):
        criteria.append("allow_refusal")
    has_matcher = False
    if "answer" in expect:
        has_matcher = True
        expected = str(expect["answer"]).strip()
        if answer_text == expected:
            criteria.append("answer")
        else:
            problems.append(f"answer {answer_text!r} != expected {expected!r}")
    if "regex" in expect:
        has_matcher = True
        pattern = str(expect["regex"])
        if re.search(pattern, answer_text):
            criteria.append("regex")
        else:
            problems.append(f"answer {answer_text!r} does not match regex {pattern!r}")
    if not has_matcher and not (expect.get("allow_refusal") and is_refusal_answer(answer_text)):
        if not problems:
            problems.append("expect has no matching criteria")
    ok = bool(criteria) and not problems if has_matcher else bool(criteria)
    detail = "ok" if ok else "; ".join(problems or ["answer did not satisfy expect"])
    return ok, criteria, detail


def _write_workspace_files(workspace: Path, files: Dict[str, Any]) -> None:
    for rel, content in (files or {}).items():
        rel_path = Path(str(rel))
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise ValueError(f"case file path escapes workspace: {rel!r}")
        target = workspace / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            target.write_text(content, encoding="utf-8")
        else:
            target.write_text(str(content), encoding="utf-8")


def _agent_env() -> Dict[str, str]:
    env = os.environ.copy()
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env.pop(key, None)
    no_proxy = env.get("NO_PROXY") or env.get("no_proxy") or ""
    env["NO_PROXY"] = (no_proxy + ",127.0.0.1,localhost").strip(",")
    env["HB_STRICT_SANDBOX"] = "1"
    env.pop("HB_MODEL", None)
    env.pop("HB_PROMPT", None)
    return env


def run_case(case: Dict[str, Any], case_dir: Path) -> Dict[str, Any]:
    case_id = str(case.get("id") or case_dir.stem)
    result: Dict[str, Any] = {
        "id": case_id,
        "ok": False,
        "answer": "",
        "criteria": [],
        "checks": {},
        "model_calls": 0,
        "models_calls": 0,
        "contract_calls": 0,
        "rounds": 0,
        "tokens": 0,
        "expected": {},
        "exit_code": None,
        "detail": "",
    }
    prompt = case.get("prompt")
    responses = case.get("responses")
    expect = case.get("expect")
    if not isinstance(prompt, str) or not prompt.strip():
        result["detail"] = "case missing non-empty prompt"
        return result
    if not isinstance(responses, list) or not responses:
        result["detail"] = "case missing non-empty responses queue"
        return result
    if not isinstance(expect, dict):
        result["detail"] = "case missing expect object"
        return result

    started = time.time()
    with tempfile.TemporaryDirectory(prefix=f"dsh_eval_{case_id}_") as td:
        workspace = Path(td).resolve()
        try:
            _write_workspace_files(workspace, case.get("files") or {})
        except Exception as exc:
            result["detail"] = f"failed to prepare workspace: {type(exc).__name__}: {exc}"
            return result

        server = ReplayModelServer(responses).start()
        try:
            cmd = [
                sys.executable,
                str(AGENT_PATH),
                "--baseurl", server.base_url,
                "--key", "test-key",
                "prompt", prompt,
            ]
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(workspace),
                    env=_agent_env(),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=float(case.get("timeout", 90)),
                )
                stdout = proc.stdout or ""
                stderr = proc.stderr or ""
                result["exit_code"] = proc.returncode
            except subprocess.TimeoutExpired as exc:
                result["detail"] = f"agent subprocess timed out after {exc.timeout}s"
                return result
            except Exception as exc:
                result["detail"] = f"failed to launch agent: {type(exc).__name__}: {exc}"
                return result
            finally:
                result["model_calls"] = server.chat_requests
                result["models_calls"] = server.models_requests
                result["contract_calls"] = server.contract_calls
                # Model contract turns are counted separately from research rounds.
                result["rounds"] = max(0, server.chat_requests - server.contract_calls)
                result["tokens"] = server.total_tokens
                server.stop()
            result["expected"] = dict(expect)

            checks: Dict[str, Any] = {}
            problems: List[str] = []
            checks["exit_code_zero"] = proc.returncode == 0
            if proc.returncode != 0:
                problems.append(f"exit code {proc.returncode} (stderr={stderr[-240:]!r})")

            data, parse_error = parse_hb_result(stdout)
            checks["hb_result_valid"] = data is not None
            if parse_error:
                problems.append(parse_error)

            answer = ""
            if data is not None:
                answer = str(data.get("answer") or "").strip()
                result["answer"] = answer
                trace_raw = str(data.get("trace") or "")
                trace_path = Path(trace_raw)
                trace_exists = trace_path.is_file()
                checks["trace_exists"] = trace_exists
                if not trace_exists:
                    problems.append(f"trace file does not exist: {trace_raw!r}")
                else:
                    try:
                        resolved_trace = trace_path.resolve()
                        checks["trace_in_workspace"] = resolved_trace.is_relative_to(workspace)
                        if not checks["trace_in_workspace"]:
                            problems.append(f"trace path is outside workspace: {trace_raw!r}")
                        first_line = resolved_trace.read_text(
                            encoding="utf-8", errors="replace"
                        ).splitlines()[:1]
                        trace_valid = bool(first_line) and isinstance(json.loads(first_line[0]), dict)
                        checks["trace_jsonl_valid"] = trace_valid
                        if not trace_valid:
                            problems.append("trace file is empty or first line is not JSON")
                    except Exception as exc:
                        checks["trace_in_workspace"] = False
                        checks["trace_jsonl_valid"] = False
                        problems.append(f"trace validation failed: {type(exc).__name__}: {exc}")

                expect_ok, criteria, expect_detail = check_expectation(answer, expect)
                checks["expectation"] = expect_ok
                result["criteria"] = criteria
                if not expect_ok:
                    problems.append(expect_detail)

            result["checks"] = checks
            if not problems:
                result["ok"] = True
                result["detail"] = "ok"
            else:
                result["detail"] = "; ".join(problems)
                if stderr.strip():
                    result["stderr_tail"] = stderr.strip()[-800:]
            return result
        finally:
            server.stop()
            result["duration_s"] = round(time.time() - started, 3)


def load_cases(cases_dir: Path) -> List[Tuple[Path, Dict[str, Any]]]:
    cases: List[Tuple[Path, Dict[str, Any]]] = []
    for path in sorted(cases_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"case file must contain a JSON object: {path}")
        data.setdefault("id", path.stem)
        cases.append((path, data))
    return cases


def _short(text: str, width: int) -> str:
    s = " ".join(str(text or "").split())
    if len(s) <= width:
        return s
    return s[: max(0, width - 3)] + "..."


def print_table(results: List[Dict[str, Any]]) -> None:
    id_w = max([4] + [len(str(r["id"])) for r in results])
    header = f"{'CASE':<{id_w}}  {'STATUS':<6}  {'CALLS':<5}  {'ANSWER':<32}  DETAIL"
    print(header)
    print("-" * len(header))
    for r in results:
        status = "PASS" if r.get("ok") else "FAIL"
        calls = str(r.get("model_calls", 0))
        answer = _short(str(r.get("answer") or ""), 32) or "(empty)"
        detail = _short(str(r.get("detail") or ""), 120)
        print(f"{str(r['id']):<{id_w}}  {status:<6}  {calls:<5}  {answer:<32}  {detail}")
    passed = sum(1 for r in results if r.get("ok"))
    print(f"\nSUMMARY: {passed}/{len(results)} passed")


def run_eval(cases_dir: Path = DEFAULT_CASES_DIR, report_path: Path = DEFAULT_REPORT_PATH) -> int:
    if not cases_dir.is_dir():
        print(f"cases directory not found: {cases_dir}", file=sys.stderr)
        return 2
    cases = load_cases(cases_dir)
    if not cases:
        print(f"no case files found in: {cases_dir}", file=sys.stderr)
        return 2
    results = [run_case(case, path) for path, case in cases]
    print_table(results)
    try:
        cases_dir_display = cases_dir.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        cases_dir_display = str(cases_dir)
    report = {
        "suite": "offline-replay",
        "cases_dir": cases_dir_display,
        "total": len(results),
        "passed": sum(1 for r in results if r.get("ok")),
        "failed": sum(1 for r in results if not r.get("ok")),
        "cases": results,
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"report: {report_path}")
    return 0 if report["failed"] == 0 else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run offline replay evals for debug-agent.")
    parser.add_argument("--cases-dir", default=str(DEFAULT_CASES_DIR), help="Directory of case JSON files.")
    parser.add_argument("--report", default=str(DEFAULT_REPORT_PATH), help="Path to write report.json.")
    args = parser.parse_args(argv)
    return run_eval(Path(args.cases_dir), Path(args.report))


if __name__ == "__main__":
    raise SystemExit(main())