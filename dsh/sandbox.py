"""Subprocess bounds, strict-sandbox checks and the Sandbox tool service."""

from __future__ import annotations

import ast
import io
import os
import queue
import re
import shutil
import site
import subprocess
import sys
import tempfile
import threading
import time
import tokenize
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .config import settings, _probe_local_tool_status, log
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


def _site_packages_dirs() -> List[str]:
    """Interpreter site-packages dirs to re-add after launching a child with -S."""
    dirs: List[str] = []
    try:
        for raw in site.getsitepackages():
            try:
                p = os.path.realpath(os.path.abspath(str(raw)))
            except Exception:
                continue
            if p and os.path.isdir(p) and p not in dirs:
                dirs.append(p)
    except Exception:
        pass
    return dirs


# Installed in every strict-sandbox run_python child before user code executes.
# It catches imports performed indirectly through workspace .py files or
# dynamic/obfuscated calls that AST inspection cannot see, and blocks file
# access outside the workspace/interpreter/helper prefixes at runtime.
_STRICT_SANDBOX_RUNTIME_RUNNER = r'''
import os as _hb_os
import sys as _hb_sys
import tempfile as _hb_tempfile
_hb_root = _hb_os.path.realpath(_hb_os.path.abspath(
    _hb_sys.argv[2] if len(_hb_sys.argv) > 2 else _hb_os.getcwd()
))
_hb_script = _hb_os.path.realpath(_hb_os.path.abspath(_hb_sys.argv[1]))
_hb_allowed_raw = [
    _hb_root,
    _hb_tempfile.gettempdir(),
    _hb_sys.prefix,
    _hb_sys.base_prefix,
    _hb_script,
]
_hb_pycache = getattr(_hb_sys, "pycache_prefix", None)
if _hb_pycache:
    _hb_allowed_raw.append(_hb_pycache)
for _hb_dir in _hb_os.environ.get("PYTHONPATH", "").split(_hb_os.pathsep):
    if _hb_dir:
        _hb_allowed_raw.append(_hb_dir)
# The child is started with -S so a host sitecustomize (e.g. a launcher shim
# wrapping os.remove in pure Python and suppressing its audit event) cannot
# disable the audit hook. Re-add interpreter site-packages explicitly.
for _hb_site_dir in _hb_os.environ.get("HB_SANDBOX_SITE_PACKAGES", "").split(_hb_os.pathsep):
    if not _hb_site_dir:
        continue
    _hb_allowed_raw.append(_hb_site_dir)
    if _hb_site_dir not in _hb_sys.path:
        _hb_sys.path.append(_hb_site_dir)
_hb_allowed = tuple(sorted({
    _hb_os.path.normcase(_hb_os.path.realpath(_hb_os.path.abspath(_hb_p)))
    for _hb_p in _hb_allowed_raw if _hb_p
}))
_hb_path_events = {
    "open": (0,),
    "os.listdir": (0,),
    "os.scandir": (0,),
    "os.remove": (0,),
    # Windows os.unlink emits the os.remove audit event; keep both aliases
    # for cross-platform/future audit-event naming compatibility.
    "os.unlink": (0,),
    "os.rename": (0, 1),
    "os.mkdir": (0,),
    "os.rmdir": (0,),
    "os.chdir": (0,),
    "os.chmod": (0,),
    "os.chown": (0,),
    "os.utime": (0,),
    "os.truncate": (0,),
    "os.link": (0, 1),
    "os.symlink": (0, 1),
    "os.readlink": (0,),
}
_hb_busy = False
def _hb_within(_hb_path, _hb_prefix):
    if _hb_path == _hb_prefix:
        return True
    if _hb_prefix.endswith(_hb_os.sep):
        return _hb_path.startswith(_hb_prefix)
    return _hb_path.startswith(_hb_prefix + _hb_os.sep)
def _hb_check_path(_hb_raw):
    global _hb_busy
    if _hb_raw is None or isinstance(_hb_raw, int):
        return
    try:
        _hb_raw_s = _hb_os.fsdecode(_hb_raw)
    except Exception:
        return
    _hb_busy = True
    try:
        _hb_abs = _hb_os.path.abspath(_hb_raw_s)
        _hb_resolved = _hb_os.path.normcase(_hb_os.path.realpath(_hb_abs))
        _hb_has_parent_ref = ".." in _hb_raw_s.replace("\\", "/").split("/")
        _hb_escapes_root = _hb_has_parent_ref and not _hb_within(_hb_resolved, _hb_root)
        if _hb_escapes_root or not any(_hb_within(_hb_resolved, _hb_p) for _hb_p in _hb_allowed):
            raise PermissionError("strict sandbox blocked path: " + _hb_raw_s)
    finally:
        _hb_busy = False
def _hb_guard(event, args):
    global _hb_busy
    if (event.startswith("socket.") or event.startswith("subprocess.")
            or event.startswith("multiprocessing.")
            or event in {"os.system", "os.posix_spawn", "os.spawn", "os.fork",
                         "os.forkpty", "os.exec", "os.execv", "os.execve", "pty.spawn"}):
        raise PermissionError("strict sandbox runtime blocked event: " + event)
    if _hb_busy:
        return
    _hb_idxs = _hb_path_events.get(event)
    if _hb_idxs:
        for _hb_idx in _hb_idxs:
            if _hb_idx < len(args):
                _hb_check_path(args[_hb_idx])
_hb_sys.addaudithook(_hb_guard)
_p = _hb_sys.argv[1]
_hb_sys.argv = ["-c"]
with open(_p, "r", encoding="utf-8", errors="replace") as _hb_fh:
    _hb_src = _hb_fh.read()
exec(compile(_hb_src, "<run_python>", "exec"), {"__name__": "__main__", "__file__": _p})
'''


def _imported_module_roots(code: str) -> Set[str]:
    """Top-level module names imported by the submitted snippet (incl. __import__)."""
    roots: Set[str] = set()
    try:
        tree = ast.parse(str(code or ""))
    except SyntaxError:
        return roots
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name:
                    roots.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module and not node.level:
                roots.add(node.module.split(".", 1)[0])
        elif isinstance(node, ast.Call) and node.args:
            fname = ""
            if isinstance(node.func, ast.Name):
                fname = node.func.id
            elif isinstance(node.func, ast.Attribute):
                fname = node.func.attr
            if fname in ("__import__", "import_module") and isinstance(node.args[0], ast.Constant) \
                    and isinstance(node.args[0].value, str):
                roots.add(str(node.args[0].value).split(".", 1)[0])
    return roots


def _workspace_python_import_violation(
    root: Path, only_modules: Optional[Set[str]] = None,
) -> Optional[str]:
    """Return an imported local .py module violating sandbox imports, else None.

    When ``only_modules`` is given, only local modules whose top-level package/module
    matches names actually imported by the current snippet are inspected. Online the
    runner reuses one cwd across tasks: an unrelated leftover helper.py from task 3
    must not disable run_python for task 19. Modules actually imported still get
    scanned here AND enforced at runtime by the audit hook (socket/subprocess).
    """
    root_path = str(Path(root).resolve())
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(root_path, topdown=True, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames if d not in ("__pycache__", ".git") and not d.startswith(".hb_")
        )
        for name in sorted(filenames):
            if not name.lower().endswith(".py"):
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root_path).replace("\\", "/")
            if only_modules is not None:
                mod_path = rel[:-3]
                if mod_path.endswith("/__init__"):
                    mod_path = mod_path[:-9]
                top_module = mod_path.split("/", 1)[0]
                if top_module not in only_modules and mod_path.replace("/", ".") not in only_modules:
                    continue
            if scanned >= settings.local_py_scan_max_files:
                return None
            try:
                if not os.path.isfile(full):
                    continue
                if os.path.getsize(full) > settings.local_py_scan_max_bytes:
                    scanned += 1
                    continue
                with open(full, "r", encoding="utf-8", errors="replace") as fh:
                    source = fh.read(settings.local_py_scan_max_bytes + 1)
            except OSError:
                continue
            scanned += 1
            violation = _python_import_violation(source)
            if not violation and _python_dynamic_violation(source):
                violation = "dynamic processes/network/ctypes usage"
            if violation:
                return f"{rel} imports forbidden module {violation}"
    return None

class Sandbox:
    """Execution service for run_python / run_command (strict-sandbox aware)."""

    def __init__(self, owner: Any) -> None:
        self.owner = owner
        self.hard_deadline: float = 0.0

    def _budgeted_timeout(self, requested: int) -> Optional[int]:
        """Clamp one-shot tool timeout to the remaining task hard deadline.

        Returns None when remaining wall time is too short to run code safely
        and still reserve >=10s for finalization and answer submission.
        """
        cap = settings.max_tool_timeout_seconds
        if self.hard_deadline and self.hard_deadline > 0:
            rem = self.hard_deadline - time.time()
            if rem < 14.0:
                return None
            cap = min(cap, max(5, int(rem - 10.0)))
        return max(1, min(cap, int(requested)))

    def _python_env(self) -> Dict[str, str]:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["HB_SKILLS_DIR"] = str(SKILLS_DIR)
        if settings.strict_sandbox:
            env["HB_SANDBOX_SITE_PACKAGES"] = os.pathsep.join(_site_packages_dirs())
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
        if settings.strict_sandbox:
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
            local_violation = _workspace_python_import_violation(
                self.owner.root, only_modules=_imported_module_roots(code)
            )
            if local_violation:
                return (
                    "ERROR: strict sandbox blocks workspace Python files that import network/process "
                    f"modules: {local_violation}; remove the forbidden import or use web_search/web_fetch "
                    "for network access."
                )
        if settings.strict_sandbox and not settings.allow_external_paths:
            # Negative lookbehind prevents regex escapes like r'\d:\d' and URL
            # schemes like http:// (the 'p:/' substring) from being read as a
            # Windows drive path.
            for match in re.finditer(r"(?<![\\/A-Za-z0-9])([A-Za-z]:[\\/][^'\"\s\)\],;]+)", code):
                if not self.owner._path_within_root(match.group(1)):
                    return "ERROR: strict sandbox blocks external absolute paths in code."
        timeout_raw = args.get("timeout")
        try:
            timeout = int(timeout_raw if timeout_raw is not None else 45)
        except Exception:
            timeout = 45
        timeout = self._budgeted_timeout(timeout)
        if timeout is None:
            return (
                "ERROR: insufficient remaining task budget (<14s) to run Python safely; "
                "submit your best verified answer from existing evidence now instead of starting new code."
            )
        env = self._python_env()
        code_file: Optional[str] = None
        if settings.strict_sandbox:
            try:
                # Keep transient script files outside task cwd so `os.walk('.')`
                # does not surface vanishing .hb_run_*.py files to the model.
                # Strict runtime runner already whitelists tempfile.gettempdir().
                fd, code_file = tempfile.mkstemp(
                    prefix=".hb_run_", suffix=".py"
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
            cmd = (
                [sys.executable, "-S", "-c", _STRICT_SANDBOX_RUNTIME_RUNNER, code_file, str(self.owner.root)]
                if code_file is not None else [sys.executable, "-S", "-c", code]
            )
            try:
                rc, stdout_raw, stderr_raw = run_subprocess_bounded(
                    cmd, cwd=str(self.owner.root), env=env, timeout=timeout,
                )
            except subprocess.TimeoutExpired:
                return (
                    f"ERROR: Python execution timed out after {timeout}s "
                    f"(single attempt; NOT auto-retried; max allowed timeout is {settings.max_tool_timeout_seconds}s). "
                    "Optimize the algorithm or narrow the search range, run a 1-2s pilot first to "
                    "measure iterations/sec, persist partial progress to a workspace file and resume "
                    "in later calls, or pass a smaller explicit timeout."
                )
            out = decode_bytes(stdout_raw, "utf-8")
            err = decode_bytes(stderr_raw, "utf-8")
            if settings.strict_sandbox and "strict sandbox runtime blocked event:" in err:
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
            _req_timeout = int(timeout_raw if timeout_raw is not None else 30)
        except Exception:
            _req_timeout = 30
        _cmd_timeout = self._budgeted_timeout(_req_timeout)
        if _cmd_timeout is None:
            return (
                "ERROR: insufficient remaining task budget (<14s) to run commands safely; "
                "submit your best verified answer from existing evidence now."
            )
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
        if settings.strict_sandbox:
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
        if settings.strict_sandbox and not settings.allow_external_paths:
            for match in re.finditer(r"(?<![\\/A-Za-z0-9])([A-Za-z]:[\\/][^\s'\"<>|&;]+)", cmd):
                if not self.owner._path_within_root(match.group(1)):
                    return "ERROR: strict sandbox blocks external absolute paths in commands."
        timeout = _cmd_timeout
        try:
            env = self._python_env()
            try:
                rc, stdout_raw, stderr_raw = run_subprocess_bounded(
                    cmd, shell=True, cwd=str(self.owner.root), env=env, timeout=timeout,
                )
            except subprocess.TimeoutExpired:
                return (
                    f"ERROR: command timed out after {timeout}s "
                    f"(single attempt; NOT auto-retried; max allowed timeout is {settings.max_tool_timeout_seconds}s). "
                    "Split the work into smaller chunks and persist progress to a workspace file "
                    "so the next command resumes; pass an explicit timeout only when needed."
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
