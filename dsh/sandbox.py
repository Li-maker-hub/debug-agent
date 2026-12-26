"""Subprocess bounds, strict-sandbox checks and the Sandbox tool service."""

from __future__ import annotations

import ast
import io
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tokenize
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import (
    ALLOW_EXTERNAL_PATHS,
    LOCAL_PY_SCAN_MAX_BYTES,
    LOCAL_PY_SCAN_MAX_FILES,
    MAX_TOOL_TIMEOUT_SECONDS,
    STRICT_SANDBOX,
    _probe_local_tool_status,
    log,
)
from .net import decode_bytes
from .skills import SKILLS_DIR

def run_with_hard_timeout(fn, timeout: float, label: str = "operation"):
    """Run fn() in a daemon thread and enforce a wall-clock timeout.

    requests' (connect, read) timeouts do not bound total wall time (and some
    providers retry/redirect internally), so a hard outer bound is needed to
    keep one slow model/search call from consuming the whole task budget.
    """
    box: "queue.Queue[Tuple[bool, Any]]" = queue.Queue(maxsize=1)

    def _worker() -> None:
        try:
            box.put((True, fn()))
        except BaseException as exc:  # noqa: BLE001 - re-raised in caller
            box.put((False, exc))

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    try:
        ok, value = box.get(timeout=max(0.05, float(timeout)))
    except queue.Empty:
        raise TimeoutError(f"{label} exceeded wall-clock timeout {timeout:.1f}s")
    if not ok:
        raise value
    return value


def _terminate_process_tree(proc: subprocess.Popen) -> None:
    """Best-effort termination of a timed-out process and its children."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4.0,
            )
        else:
            os.killpg(os.getpgid(proc.pid), 9)
    except Exception as exc:
        log(f"_terminate_process_tree: 忽略 {type(exc).__name__}: {exc}")
    try:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=2.0)
    except Exception as exc:
        log(f"_terminate_process_tree: 忽略 {type(exc).__name__}: {exc}")


def run_subprocess_bounded(
    cmd: Any,
    *,
    shell: bool = False,
    cwd: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    timeout: float = 30.0,
) -> Tuple[int, bytes, bytes]:
    """Run a subprocess with real timeout cancellation (kills process tree)."""
    popen_kwargs: Dict[str, Any] = {
        "shell": shell,
        "cwd": cwd,
        "env": env,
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
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _terminate_process_tree(proc)
        try:
            proc.communicate(timeout=2.0)
        except Exception as exc:
            log(f"run_subprocess_bounded: 忽略 {type(exc).__name__}: {exc}")
        raise
    return int(proc.returncode if proc.returncode is not None else -1), out or b"", err or b""


def run_jobs_bounded(jobs: Sequence[Tuple[str, Any]], timeout: float) -> Dict[str, Any]:
    """Run named zero-arg callables concurrently with a hard wall-clock cap.

    Returns results for jobs that completed before the cap; slower jobs are
    abandoned (daemon threads) so a single blocked provider cannot stall a
    search round. Exceptions are treated as empty results by callers.
    """
    box: "queue.Queue[Tuple[str, Any, Optional[BaseException]]]" = queue.Queue()
    n = len(jobs)
    if n == 0:
        return {}

    def _worker(name: str, fn: Any) -> None:
        try:
            box.put((name, fn(), None))
        except BaseException as exc:  # noqa: BLE001
            box.put((name, None, exc))

    for name, fn in jobs:
        threading.Thread(target=_worker, args=(name, fn), daemon=True).start()
    out: Dict[str, Any] = {}
    deadline = time.time() + max(0.1, float(timeout))
    for _ in range(n):
        remaining = deadline - time.time()
        if remaining <= 0:
            break
        try:
            name, value, exc = box.get(timeout=remaining)
        except queue.Empty:
            break
        out[name] = [] if exc is not None or value is None else value
    return out

_PY_FORBIDDEN_IMPORT_ROOTS = (
    "requests", "urllib3", "httpx", "socket", "paramiko",
    "subprocess", "multiprocessing", "winreg", "ctypes", "ftplib",
)


def _python_module_forbidden(name: str) -> bool:
    """Return True when a Python import path is blocked in strict sandbox."""
    mod = str(name or "").strip()
    if not mod:
        return False
    if mod == "urllib":
        return True
    if mod.startswith("urllib."):
        # urllib.parse is pure string parsing; request/error/robotparser are
        # network-capable and stay blocked.
        return not (mod == "urllib.parse" or mod.startswith("urllib.parse."))
    if mod == "http.client" or mod.startswith("http.client."):
        return True
    if mod == "concurrent.futures.process" or mod.endswith("ProcessPoolExecutor"):
        return True
    root = mod.split(".", 1)[0]
    return root in _PY_FORBIDDEN_IMPORT_ROOTS


def _python_import_violation(code: str) -> Optional[str]:
    """AST check: return the first forbidden imported module, else None.

    Allows ``urllib.parse`` and ordinary stdlib computation modules (json, re,
    hashlib, math, csv, ...); blocks network/process/registry-capable imports.
    Syntax errors are ignored here so the interpreter can report them.
    """
    try:
        tree = ast.parse(str(code or ""))
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _python_module_forbidden(alias.name):
                    return alias.name
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            for alias in node.names:
                if alias.name == "*":
                    full = module
                else:
                    full = f"{module}.{alias.name}" if module else alias.name
                if _python_module_forbidden(full):
                    return full
    return None


def _python_dynamic_violation(code: str) -> bool:
    """Fallback check for dynamic imports / network calls.

    Prefer AST so string literals like 'requests.log' are never mistaken for
    attribute access on a forbidden module.
    """
    text = str(code or "")
    forbidden_root = {
        "requests", "urllib3", "httpx", "socket", "paramiko",
        "subprocess", "multiprocessing", "winreg", "ctypes", "ftplib",
    }
    try:
        tree = ast.parse(text)
    except SyntaxError:
        tree = None
    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fname = ""
                if isinstance(node.func, ast.Name):
                    fname = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    fname = node.func.attr
                if fname == "ProcessPoolExecutor":
                    return True
                if fname in ("__import__", "import_module") and node.args:
                    arg0 = node.args[0]
                    if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                        mod = arg0.value
                        if _python_module_forbidden(mod):
                            return True
            if isinstance(node, ast.Attribute):
                if node.attr == "ProcessPoolExecutor":
                    return True
                root = node
                while isinstance(root, ast.Attribute):
                    root = root.value
                if isinstance(root, ast.Name):
                    if root.id.lower() in forbidden_root:
                        return True
                    if root.id.lower() == "urllib":
                        cur: ast.AST = node
                        while isinstance(cur, ast.Attribute):
                            if cur.attr in ("request", "error", "robotparser"):
                                return True
                            cur = cur.value
                    if root.id.lower() == "http" and node.attr == "client":
                        return True
        return False
    # Incomplete/non-parseable snippet: strip string/comment tokens before the
    # attribute regex so printed file names like 'requests.log' are ignored.
    try:
        pieces: List[str] = []
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.STRING:
                pieces.append("''")
            elif tok.type == tokenize.COMMENT:
                continue
            else:
                pieces.append(tok.string)
        code_only = " ".join(pieces)
    except Exception:
        code_only = text
    if re.search(
        r"(?:__import__|import_module)\s*\(\s*['\"]"
        r"(?:requests|urllib3|httpx|socket|paramiko|subprocess|multiprocessing|winreg|ctypes|ftplib"
        r"|urllib(?!\.parse)|http\.client)\b",
        text, re.I,
    ):
        return True
    return bool(re.search(
        r"\b(?:requests|urllib3|httpx|socket|paramiko|subprocess|multiprocessing|winreg|ctypes|ftplib)\s*\."
        r"|\burllib\.(?:request|error|robotparser)\b"
        r"|\bhttp\.client\b|\bProcessPoolExecutor\b",
        code_only, re.I,
    ))


# Installed in every strict-sandbox run_python child before user code executes.
# It catches imports performed indirectly through workspace .py files or
# dynamic/obfuscated calls that AST inspection cannot see.
_STRICT_SANDBOX_RUNTIME_RUNNER = r'''
import sys as _hb_sys
def _hb_guard(event, args):
    if (event.startswith("socket.") or event.startswith("subprocess.")
            or event.startswith("multiprocessing.")
            or event in {"os.system", "os.posix_spawn", "os.spawn", "os.fork",
                         "os.forkpty", "os.exec", "os.execv", "os.execve", "pty.spawn"}):
        raise PermissionError("strict sandbox runtime blocked event: " + event)
_hb_sys.addaudithook(_hb_guard)
_p = _hb_sys.argv[1]
_hb_sys.argv = ["-c"]
with open(_p, "r", encoding="utf-8", errors="replace") as _hb_fh:
    _hb_src = _hb_fh.read()
exec(compile(_hb_src, "<run_python>", "exec"), {"__name__": "__main__", "__file__": _p})
'''


def _workspace_python_import_violation(root: Path) -> Optional[str]:
    """Return a workspace .py file importing a forbidden module, else None.

    Scan at most 50 .py files (each at most 200 KB).  This closes the bypass
    where submitted code only says ``import local_helper`` while the helper
    file itself imports requests/socket/subprocess.
    """
    root_path = str(Path(root).resolve())
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(root_path, topdown=True, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            if not name.lower().endswith(".py"):
                continue
            if scanned >= LOCAL_PY_SCAN_MAX_FILES:
                return None
            full = os.path.join(dirpath, name)
            try:
                if not os.path.isfile(full):
                    continue
                if os.path.getsize(full) > LOCAL_PY_SCAN_MAX_BYTES:
                    scanned += 1
                    continue
                with open(full, "r", encoding="utf-8", errors="replace") as fh:
                    source = fh.read(LOCAL_PY_SCAN_MAX_BYTES + 1)
            except OSError:
                continue
            scanned += 1
            violation = _python_import_violation(source)
            if not violation and _python_dynamic_violation(source):
                violation = "dynamic processes/network/ctypes usage"
            if violation:
                try:
                    rel = os.path.relpath(full, root_path).replace("\\", "/")
                except ValueError:
                    rel = name
                return f"{rel} imports forbidden module {violation}"
    return None

class Sandbox:
    """Execution service for run_python / run_command (strict-sandbox aware)."""

    def __init__(self, owner: Any) -> None:
        self.owner = owner

    def _python_env(self) -> Dict[str, str]:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["HB_SKILLS_DIR"] = str(SKILLS_DIR)
        helper_dirs = [str(SKILLS_DIR / "crypto_cipher"), str(SKILLS_DIR / "attachment_clues")]
        env["PYTHONPATH"] = os.pathsep.join(
            helper_dirs + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
        )
        return env

    def _route_python_command(self, cmd: str, timeout: Optional[int] = 30) -> Optional[str]:
        """Run `python -c ...` / `python script.py` through run_python.

        The runner's shell may resolve a different/absent `python` on PATH and
        cmd.exe mangles multiline -c arguments.  Routing here keeps a single
        configured interpreter and preserves the strict-sandbox checks.
        """
        m = re.match(r'^\s*(?:"?(?:python(?:3(?:\.\d+)?)?(?:\.exe)?|py)"?)\s+([\s\S]+)$', cmd, re.I)
        if not m:
            return None
        rest = m.group(1).strip()
        if rest.startswith("-c"):
            code = rest[2:].strip()
            if len(code) >= 2 and code[0] == code[-1] and code[0] in ('"', "'"):
                code = code[1:-1]
            code = code.replace('\\"', '"')
            py_args: Dict[str, Any] = {"code": code}
            if timeout is not None:
                py_args["timeout"] = timeout
            return self.owner.run_python(py_args)
        try:
            import shlex
            parts = shlex.split(rest, posix=False)
        except Exception:
            parts = rest.split()
        if not parts:
            return None
        script = parts[0].strip('"').strip("'")
        if script.lower().endswith(".py"):
            argv = [p.strip('"').strip("'") for p in parts[1:]]
            wrapper = (
                "import runpy, sys\n"
                f"sys.argv = {([script] + argv)!r}\n"
                f"runpy.run_path({script!r}, run_name='__main__')\n"
            )
            py_args = {"code": wrapper}
            if timeout is not None:
                py_args["timeout"] = timeout
            return self.owner.run_python(py_args)
        return None

    def _auto_chart_after_low_ocr(self, code: str, output: str) -> str:
        """When OCR finds very little text on a local image, also run chart.py.

        Ranking screenshots usually produce many OCR lines, while a line chart
        often yields only axis numbers. Deterministically appending the chart
        table prevents the model from stopping at unreadable OCR.
        """
        if "analyze_chart" in code or "CHART image=" in output:
            return ""
        if not re.search(r"\bocr_image\s*\(|\bocr_lines\s*\(", code):
            return ""
        ocr_line_count = len(re.findall(r"(?m)^\s*y\s*=\s*\d+", output))
        if not (0 < ocr_line_count <= 5):
            return ""
        paths = re.findall(r"['\"]([^'\"]+\.(?:png|jpe?g|webp|bmp|tiff?))['\"]", code, re.I)
        for raw_path in paths:
            try:
                p = (self.owner.root / raw_path).resolve()
                if not p.is_file() or not p.is_relative_to(self.owner.root.resolve()):
                    continue
            except Exception:
                continue
            try:
                rel = str(p.relative_to(self.owner.root)).replace("\\", "/")
            except Exception:
                rel = raw_path
            try:
                rc, stdout_raw, _stderr_raw = run_subprocess_bounded(
                    [sys.executable, "-c", f"import chart; print(chart.analyze_chart({rel!r}))"],
                    cwd=str(self.owner.root), env=self._python_env(), timeout=8,
                )
                chart_out = decode_bytes(stdout_raw, "utf-8").strip()
            except Exception:
                continue
            if rc == 0 and chart_out.startswith("CHART image=") and "color_series: none" not in chart_out:
                return (
                    f"\n[AUTO CHART] OCR returned only {ocr_line_count} text line(s) for {rel}. "
                    "Ran chart.analyze_chart(rel) automatically; table follows:\n"
                    + chart_out[:2200]
                    + "\nIf the requested x positions are not shown, call "
                    + f"chart.analyze_chart({rel!r}, x_values=[...]) — x_range is inferred automatically."
                )
        return ""

    def run_python(self, args: Dict[str, Any]) -> str:
        code = str(args.get("code") or "")
        if not code.strip():
            return "ERROR: code required."
        if STRICT_SANDBOX:
            violation = _python_import_violation(code)
            if violation:
                return (
                    "ERROR: strict sandbox blocks network/subprocess/external-path code: "
                    f"forbidden import {violation}; import urllib.parse/json/re/hashlib/math/csv "
                    "and use workspace files only."
                )
            if _python_dynamic_violation(code) or re.search(
                r"os\.system\s*\(|shutil\.rmtree\s*\(|open\s*\(\s*[ur]?['\"]/"
                r"|open\s*\(\s*[ur]?['\"][A-Za-z]:",
                code, re.I,
            ):
                return "ERROR: strict sandbox blocks network/subprocess/external-path code; use workspace files and stdlib computation only."
            local_violation = _workspace_python_import_violation(self.owner.root)
            if local_violation:
                return (
                    "ERROR: strict sandbox blocks workspace Python files that import network/process "
                    f"modules: {local_violation}; remove the forbidden import or use web_search/web_fetch "
                    "for network access."
                )
        if STRICT_SANDBOX and not ALLOW_EXTERNAL_PATHS:
            # Negative lookbehind prevents regex escapes like r'\d:\d' and URL
            # schemes like http:// (the 'p:/' substring) from being read as a
            # Windows drive path.
            for match in re.finditer(r"(?<![\\/A-Za-z0-9])([A-Za-z]:[\\/][^'\"\s\)\],;]+)", code):
                if not self.owner._path_within_root(match.group(1)):
                    return "ERROR: strict sandbox blocks external absolute paths in code."
        timeout_raw = args.get("timeout")
        timeout_explicit = timeout_raw not in (None, "")
        try:
            timeout = int(timeout_raw if timeout_raw is not None else 30)
        except Exception:
            timeout = 30
        timeout = max(1, min(MAX_TOOL_TIMEOUT_SECONDS, timeout))
        env = self._python_env()
        code_file: Optional[str] = None
        if STRICT_SANDBOX:
            try:
                fd, code_file = tempfile.mkstemp(
                    prefix=".hb_run_", suffix=".py", dir=str(self.owner.root)
                )
                os.close(fd)
                with open(code_file, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(code)
            except Exception as exc:
                if code_file:
                    try:
                        os.unlink(code_file)
                    except OSError:
                        pass
                return f"ERROR: {type(exc).__name__}: {str(exc)[:200]}"
        try:
            attempts = [timeout]
            if not timeout_explicit and timeout < MAX_TOOL_TIMEOUT_SECONDS:
                attempts.append(MAX_TOOL_TIMEOUT_SECONDS)
            rc = 1
            stdout_raw = b""
            stderr_raw = b""
            for attempt_idx, attempt_timeout in enumerate(attempts):
                cmd = (
                    [sys.executable, "-c", _STRICT_SANDBOX_RUNTIME_RUNNER, code_file]
                    if code_file is not None else [sys.executable, "-c", code]
                )
                try:
                    rc, stdout_raw, stderr_raw = run_subprocess_bounded(
                        cmd, cwd=str(self.owner.root), env=env, timeout=attempt_timeout,
                    )
                    break
                except subprocess.TimeoutExpired:
                    if attempt_idx == len(attempts) - 1:
                        return (
                            f"ERROR: Python execution timed out after {attempt_timeout}s "
                            f"(max allowed timeout is {MAX_TOOL_TIMEOUT_SECONDS}s). "
                            "Split heavy work into smaller chunks and persist progress to a workspace "
                            "file so the next call resumes; pass timeout explicitly only when needed "
                            "(up to 120s)."
                        )
                    log(
                        f"run_python auto-retry: omitted timeout {attempt_timeout}s timed out; "
                        f"rerunning same code with timeout={attempts[-1]}s"
                    )
            out = decode_bytes(stdout_raw, "utf-8")
            err = decode_bytes(stderr_raw, "utf-8")
            if STRICT_SANDBOX and "strict sandbox runtime blocked event:" in err:
                m = re.search(r"strict sandbox runtime blocked event:\s*([^\s'\"]+)", err)
                ev = m.group(1) if m else "socket/subprocess"
                return (
                    f"ERROR: strict sandbox blocks runtime socket/subprocess event ({ev}); "
                    "use web_search/web_fetch/crawl for network access and run_python computation only."
                )
            combined = out
            if err.strip():
                combined += ("\n[stderr]\n" if combined.strip() else "[stderr]\n") + err
            if rc != 0 and not err.strip():
                combined += f"\n[exit_code={rc}]"
            if not combined.strip():
                combined = "(no output)"
            chart_note = self._auto_chart_after_low_ocr(code, combined)
            if chart_note:
                combined += chart_note
            return combined[:7000]
        except Exception as exc:
            return f"ERROR: {type(exc).__name__}: {str(exc)[:300]}"
        finally:
            if code_file:
                try:
                    os.unlink(code_file)
                except OSError:
                    pass

    def run_command(self, args: Dict[str, Any]) -> str:
        cmd = str(args.get("command") or "").strip()
        if not cmd:
            return "ERROR: command required."
        timeout_raw = args.get("timeout")
        timeout_explicit = timeout_raw not in (None, "")
        try:
            _cmd_timeout = max(
                1, min(MAX_TOOL_TIMEOUT_SECONDS,
                       int(timeout_raw if timeout_raw is not None else 30))
            )
        except Exception:
            _cmd_timeout = 30
        routed = self._route_python_command(cmd, _cmd_timeout if timeout_explicit else None)
        if routed is not None:
            return routed
        first_token = cmd.split()[0].strip('"').strip("'").lower()
        if first_token.endswith(".exe"):
            first_token = first_token[:-4]
        if first_token in ("gcc", "g++", "clang", "clang++", "cl", "javac") and not shutil.which(first_token):
            return (
                f"ERROR: `{first_token}` is not installed in this environment "
                f"(startup probe: {_probe_local_tool_status()}). Use run_python with the stdlib "
                "to implement the computation instead of compiling C/C++/Java."
            )
        if STRICT_SANDBOX:
            if re.search(r"(?:^|[\\/\s'\"])\.\.(?:[\\/]|$)", cmd) or re.search(r"[&|<>;]", cmd):
                return (
                    "ERROR: strict sandbox blocks unsafe shell metacharacters or parent-directory paths. "
                    "Fix: pass ONE plain command with no `&& || & | > < ;` and no `..`; use list_files/read_file "
                    "to inspect files, and use run_python for multi-step logic or writing output files "
                    "(Python open(..., 'w') needs no shell redirection)."
                )
            if re.search(
                r"\b(?:del|erase|rd|rmdir|format|shutdown|taskkill|powershell|curl|wget|ssh|scp"
                r"|iwr|invoke-webrequest|invoke-restmethod|certutil|bitsadmin|mshta|ftp|tftp|net\s+user|reg\s+delete)\b"
                r"|remove-item|invoke-expression|iex\b|[>`]\s*[A-Za-z]:",
                cmd, re.I,
            ):
                return "ERROR: strict sandbox blocks destructive/system/network commands."
        if STRICT_SANDBOX and not ALLOW_EXTERNAL_PATHS:
            for match in re.finditer(r"(?<![\\/A-Za-z0-9])([A-Za-z]:[\\/][^\s'\"<>|&;]+)", cmd):
                if not self.owner._path_within_root(match.group(1)):
                    return "ERROR: strict sandbox blocks external absolute paths in commands."
        timeout = _cmd_timeout
        try:
            env = self._python_env()
            attempts = [timeout]
            if not timeout_explicit and timeout < MAX_TOOL_TIMEOUT_SECONDS:
                attempts.append(MAX_TOOL_TIMEOUT_SECONDS)
            rc = 1
            stdout_raw = b""
            stderr_raw = b""
            for attempt_idx, attempt_timeout in enumerate(attempts):
                try:
                    rc, stdout_raw, stderr_raw = run_subprocess_bounded(
                        cmd, shell=True, cwd=str(self.owner.root), env=env, timeout=attempt_timeout,
                    )
                    break
                except subprocess.TimeoutExpired:
                    if attempt_idx == len(attempts) - 1:
                        return (
                            f"ERROR: command timed out after {attempt_timeout}s "
                            f"(max allowed timeout is {MAX_TOOL_TIMEOUT_SECONDS}s). "
                            "Split the work into smaller chunks and persist progress to a workspace "
                            "file so the next command resumes; pass timeout explicitly only when "
                            "needed (up to 120s)."
                        )
                    log(
                        f"run_command auto-retry: omitted timeout {attempt_timeout}s timed out; "
                        f"rerunning same command with timeout={attempts[-1]}s"
                    )
            out = decode_bytes(stdout_raw, "utf-8")
            err = decode_bytes(stderr_raw, "utf-8")
            combined = out
            if err.strip():
                combined += ("\n[stderr]\n" if combined.strip() else "[stderr]\n") + err
            if rc != 0:
                combined += f"\n[exit_code={rc}]"
            if not combined.strip():
                combined = "(no output)"
            return combined[:5000]
        except Exception as exc:
            return f"ERROR: {type(exc).__name__}: {str(exc)[:300]}"
