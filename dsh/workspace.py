"""Workspace file tools: path containment, read/write and bounded listing."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Dict, List

from .config import settings

class Workspace:
    """Workspace-scoped file operations (delegated to by ToolExecutor)."""

    def __init__(self, owner: Any) -> None:
        self.owner = owner

    @property
    def root(self) -> Path:
        return self.owner.root

    @property
    def downloads(self) -> Path:
        return self.owner.root / "downloads"

    def _path_within_root(self, raw_path: str) -> bool:
        """Return True only when raw_path resolves inside the task workspace."""
        try:
            p = Path(str(raw_path))
            if not p.is_absolute():
                p = self.owner.root / p
            return p.resolve().is_relative_to(self.owner.root.resolve())
        except Exception:
            return False

    def _resolve_path(self, path: str) -> Path:
        p = Path(path)
        # Absolute paths are honored by default (useful when a coding harness
        # passes a repo/attachment path); set HB_STRICT_SANDBOX=1 to restrict
        # paths and side effects to the task workspace.
        if p.is_absolute():
            resolved = p.resolve()
            if (
                settings.strict_sandbox
                and not settings.allow_external_paths
                and resolved != self.owner.root
                and self.owner.root not in resolved.parents
            ):
                raise ValueError("strict sandbox blocks paths outside the task workspace")
            return resolved
        candidate = (self.owner.root / p).resolve()
        if candidate != self.owner.root and self.owner.root not in candidate.parents:
            raise ValueError("path escapes task workspace")
        return candidate

    def read_file(self, args: Dict[str, Any]) -> str:
        path = str(args.get("path") or "").strip()
        if not path:
            return "ERROR: path required."
        try:
            target = self._resolve_path(path)
            if target.name in settings.harness_internal_files:
                return f"ERROR: not a task input: {path}"
            if not target.is_file():
                return f"ERROR: no such file: {path}"
            if target.stat().st_size > 3_000_000:
                return f"ERROR: file too large ({target.stat().st_size} bytes); inspect with run_python."
            text = target.read_text(encoding="utf-8", errors="replace")
            return text[:settings.max_tool_result_chars * 2]
        except Exception as exc:
            return f"ERROR: {type(exc).__name__}: {str(exc)[:200]}"

    def write_file(self, args: Dict[str, Any]) -> str:
        path = str(args.get("path") or "").strip()
        content = args.get("content")
        if not path or content is None:
            return "ERROR: path and content required."
        try:
            target = self._resolve_path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(content), encoding="utf-8")
            try:
                rel = str(target.relative_to(self.owner.root)).replace("\\", "/")
            except ValueError:
                rel = str(target)
            if rel not in self.owner.written_files:
                self.owner.written_files.append(rel)
            return f"Wrote {rel} ({len(str(content))} chars)."
        except Exception as exc:
            return f"ERROR: {type(exc).__name__}: {str(exc)[:200]}"

    def list_files(self, args: Dict[str, Any]) -> str:
        rows: List[str] = []
        base = self.owner.root
        requested = str(args.get("path") or "").strip()
        if requested:
            try:
                base = self._resolve_path(requested)
            except Exception as exc:
                return f"ERROR: {type(exc).__name__}: {str(exc)[:200]}"
            if not base.exists():
                return f"(directory not found: {requested})"
            if not base.is_dir():
                return f"(not a directory: {requested})"
        # os.walk + os.scandir DirEntry metadata avoids Path.stat() (which is
        # pathologically slow on Windows for large workspaces).  Enforce a hard
        # 2s / 5000-file scan budget and show at most 200 rows.
        base_str = str(base)
        deadline = time.monotonic() + settings.list_files_time_budget
        scanned = 0
        truncated = False
        stop = False
        for dirpath, dirnames, _filenames in os.walk(base_str, topdown=True, followlinks=False):
            dirnames.sort()
            if time.monotonic() >= deadline:
                truncated = True
                break
            try:
                with os.scandir(dirpath) as scan:
                    entries = sorted(
                        (e for e in scan if e.is_file() and e.name not in settings.harness_internal_files),
                        key=lambda e: e.name,
                    )
            except OSError:
                continue
            for entry in entries:
                if time.monotonic() >= deadline:
                    truncated = True
                    stop = True
                    break
                scanned += 1
                try:
                    size = entry.stat().st_size
                except OSError:
                    continue
                if len(rows) < settings.list_files_show_limit:
                    try:
                        rel = os.path.relpath(entry.path, base_str).replace("\\", "/")
                    except ValueError:
                        rel = entry.path
                    rows.append(f"{rel} ({size} bytes)")
                else:
                    truncated = True
                if scanned >= settings.list_files_max_scan:
                    truncated = True
                    stop = True
                    break
            if stop:
                break
        if not rows and not truncated:
            return "(no files)"
        lines = rows[:settings.list_files_max_lines]
        if truncated:
            lines.append(
                f"… truncated: showing first {len(rows)} of {scanned} entries; "
                "use run_python os.walk for the full list"
            )
        return "\n".join(lines) or "(no files)"
