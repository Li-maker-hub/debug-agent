"""Workspace file tools: path containment, read/write and bounded listing."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

from .config import settings


def _is_internal_file_name(name: str) -> bool:
    n = str(name or "")
    return (
        n in settings.harness_internal_files
        or n == Path(settings.trace_name).name
        or n.startswith(".hb_run_")
        or n.endswith(".part")
    )


class PatchError(ValueError):
    """Raised when a patch cannot be applied cleanly; nothing is written."""


def _strip_diff_path(raw: str) -> str:
    path = str(raw or "").strip().split("\t")[0].strip()
    if path.startswith('"') and path.endswith('"') and len(path) >= 2:
        path = path[1:-1]
    for prefix in ("a/", "b/", "./"):
        if path.startswith(prefix):
            path = path[len(prefix):]
    return path


def _parse_unified_diff(text: str) -> List[Dict[str, Any]]:
    """Parse a unified diff into [{path, hunks:[{old_start, lines:[(tag,text)]}]}]."""
    lines = text.splitlines()
    files: List[Dict[str, Any]] = []
    current: Dict[str, Any] | None = None
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            old_path = _strip_diff_path(line[4:])
            new_path = _strip_diff_path(lines[i + 1][4:])
            if old_path == "/dev/null":
                raise PatchError("creating new files from /dev/null is not supported; use write_file")
            path = new_path or old_path
            current = {"path": path, "hunks": []}
            files.append(current)
            i += 2
            continue
        m = re.match(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@", line)
        if m and current is not None:
            old_start = int(m.group(1))
            old_count = int(m.group(2)) if m.group(2) is not None else 1
            new_count = int(m.group(4)) if m.group(4) is not None else 1
            hunk_lines: List[Tuple[str, str]] = []
            i += 1
            seen_old = 0
            seen_new = 0
            while i < len(lines):
                hl = lines[i]
                if hl.startswith("@@ ") or (hl.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ ")):
                    break
                if hl.startswith("diff --git") or hl.startswith("index "):
                    break
                if hl.startswith("\\ No newline"):
                    i += 1
                    continue
                tag = hl[:1] if hl[:1] in (" ", "+", "-") else " "
                body = hl[1:] if hl[:1] in (" ", "+", "-") else hl
                if tag in (" ", "-"):
                    seen_old += 1
                if tag in (" ", "+"):
                    seen_new += 1
                hunk_lines.append((tag, body))
                i += 1
                if seen_old >= old_count and seen_new >= new_count:
                    break
            current["hunks"].append({
                "old_start": old_start,
                "old_count": old_count,
                "new_count": new_count,
                "lines": hunk_lines,
            })
            continue
        i += 1
    return files


def _apply_hunks_to_text(original: str, hunks: List[Dict[str, Any]], rel_path: str) -> Tuple[str, List[str], int, int]:
    newline = "\r\n" if "\r\n" in original else "\n"
    had_trailing = original.endswith(("\n", "\r\n"))
    normalized = original.replace("\r\n", "\n")
    lines = normalized.split("\n")
    if had_trailing and lines and lines[-1] == "":
        lines = lines[:-1]
    hits: List[str] = []
    added_total = 0
    removed_total = 0
    delta = 0
    for hunk in hunks:
        old_block = [body for tag, body in hunk["lines"] if tag in (" ", "-")]
        new_block = [body for tag, body in hunk["lines"] if tag in (" ", "+")]
        if not old_block:
            raise PatchError(f"{rel_path}: empty hunk context at line {hunk['old_start']}")
        base = max(0, int(hunk["old_start"]) - 1 + delta)
        idx = -1
        if lines[base:base + len(old_block)] == old_block:
            idx = base
        else:
            # Unified diffs allow line-number drift; accept a unique nearby match.
            candidates = []
            for pos in range(0, len(lines) - len(old_block) + 1):
                if lines[pos:pos + len(old_block)] == old_block:
                    candidates.append(pos)
            if len(candidates) == 1:
                idx = candidates[0]
            elif not candidates:
                raise PatchError(
                    f"{rel_path}: hunk context not found near line {base + 1} (conflict)"
                )
            else:
                raise PatchError(
                    f"{rel_path}: hunk context is ambiguous ({len(candidates)} matches) near line {base + 1}"
                )
        start_line = idx + 1
        end_line = idx + len(old_block)
        lines[idx:idx + len(old_block)] = new_block
        delta += len(new_block) - len(old_block)
        added_total += sum(1 for tag, _ in hunk["lines"] if tag == "+")
        removed_total += sum(1 for tag, _ in hunk["lines"] if tag == "-")
        span = f"{start_line}-{end_line}" if end_line > start_line else f"{start_line}"
        hits.append(f"{rel_path}:{span}->new@{start_line}-{start_line + max(0, len(new_block) - 1)}")
    result = newline.join(lines)
    if had_trailing:
        result += newline
    return result, hits, added_total, removed_total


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
            if _is_internal_file_name(target.name):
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
                        (e for e in scan if e.is_file() and not _is_internal_file_name(e.name)),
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
                    est = entry.stat()
                    size = est.st_size
                except OSError:
                    continue
                if len(rows) < settings.list_files_show_limit:
                    try:
                        rel = os.path.relpath(entry.path, base_str).replace("\\", "/")
                    except ValueError:
                        rel = entry.path
                    label = f"{rel} ({size} bytes)"
                    start_ts = getattr(self.owner, "task_start_time", None)
                    if start_ts is not None and est.st_mtime < (start_ts - 2.0):
                        label += " [leftover from earlier task - do NOT use unless task explicitly references it]"
                    rows.append(label)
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

    # ------------------------------------------------------------------
    # apply_patch: atomic multi-file edit (unified diff or old/new fragment)
    # ------------------------------------------------------------------
    def apply_patch(self, args: Dict[str, Any]) -> str:
        """Apply a unified diff or an old/new replacement, atomically.

        Supported argument shapes:
          * {"patch": "<unified diff>", "dry_run": false}
          * {"path": "file.py", "old": "...", "new": "...", "dry_run": false}
            (aliases: old_text/new_text; replace_all for repeated fragments)
        On any conflict/error no file is modified and an ERROR string is returned.
        """
        if not getattr(settings, "apply_patch_enabled", True):
            return "ERROR: apply_patch disabled by HB_APPLY_PATCH=0"
        dry_run = bool(args.get("dry_run"))
        patch_text = args.get("patch") or args.get("diff") or ""
        writes: Dict[Path, Tuple[str, str, List[str], int, int]] = {}
        try:
            if str(patch_text or "").strip():
                parsed = _parse_unified_diff(str(patch_text))
                if not parsed:
                    return "ERROR: patch contains no unified diff file headers (---/+++)."
                for fitem in parsed:
                    raw_path = str(fitem.get("path") or "").strip()
                    if not raw_path:
                        raise PatchError("patch file header has an empty path")
                    target = self._resolve_path(raw_path)
                    if target in writes:
                        # Apply subsequent hunks against the already-computed text.
                        original = writes[target][0]
                    else:
                        if not target.is_file():
                            raise PatchError(f"no such file: {raw_path}")
                        original = target.read_text(encoding="utf-8", errors="replace")
                    new_text, hits, added, removed = _apply_hunks_to_text(
                        original, fitem.get("hunks") or [], raw_path
                    )
                    prev_hits = writes[target][2] if target in writes else []
                    prev_added = writes[target][3] if target in writes else 0
                    prev_removed = writes[target][4] if target in writes else 0
                    writes[target] = (
                        original,
                        new_text,
                        prev_hits + hits,
                        prev_added + added,
                        prev_removed + removed,
                    )
                    if target in writes and writes[target][0] == new_text:
                        continue
            else:
                raw_path = str(args.get("path") or "").strip()
                if not raw_path:
                    return "ERROR: provide 'patch' (unified diff) or 'path'+'old'+'new'."
                old_text = args.get("old")
                if old_text is None:
                    old_text = args.get("old_text")
                new_text_val = args.get("new")
                if new_text_val is None:
                    new_text_val = args.get("new_text")
                if old_text is None or new_text_val is None:
                    return "ERROR: path requires both 'old' and 'new' strings."
                old_s = str(old_text)
                new_s = str(new_text_val)
                if not old_s:
                    return "ERROR: 'old' must be a non-empty fragment."
                target = self._resolve_path(raw_path)
                if not target.is_file():
                    return f"ERROR: no such file: {raw_path}"
                original = target.read_text(encoding="utf-8", errors="replace")
                count = original.count(old_s)
                if count == 0:
                    raise PatchError(f"{raw_path}: old fragment not found (conflict)")
                replace_all = bool(args.get("replace_all"))
                if count > 1 and not replace_all:
                    raise PatchError(
                        f"{raw_path}: old fragment matches {count} locations; add context or set replace_all=true"
                    )
                start_idx = original.find(old_s)
                start_line = original[:start_idx].count("\n") + 1
                end_line = start_line + old_s.count("\n")
                if replace_all:
                    updated = original.replace(old_s, new_s)
                else:
                    updated = original[:start_idx] + new_s + original[start_idx + len(old_s):]
                hit = f"{raw_path}:{start_line}" if end_line == start_line else f"{raw_path}:{start_line}-{end_line}"
                writes[target] = (original, updated, [hit], new_s.count("\n") + 1, old_s.count("\n") + 1)
            if not writes:
                return "ERROR: patch made no changes."
        except PatchError as exc:
            return f"ERROR: patch failed, no files changed (rolled back): {exc}"
        except Exception as exc:
            return f"ERROR: patch failed, no files changed (rolled back): {type(exc).__name__}: {str(exc)[:200]}"

        summary_parts: List[str] = []
        total_added = total_removed = 0
        for target, (_orig, new_text, hits, added, removed) in writes.items():
            try:
                rel = str(target.relative_to(self.owner.root)).replace("\\", "/")
            except ValueError:
                rel = str(target)
            total_added += added
            total_removed += removed
            summary_parts.append(f"{rel} (+{added}/-{removed}) hits={','.join(hits)}")
        mode = "PATCH DRY-RUN OK" if dry_run else "PATCH APPLIED"
        header = f"{mode} files={len(writes)} +{total_added}/-{total_removed}"
        detail = " | ".join(summary_parts)
        if dry_run:
            return f"{header}\n{detail}\n(dry_run=true; no files written)"
        for target, (_orig, new_text, hits, _added, _removed) in writes.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(new_text, encoding="utf-8")
            try:
                rel = str(target.relative_to(self.owner.root)).replace("\\", "/")
            except ValueError:
                rel = str(target)
            if rel not in self.owner.written_files:
                self.owner.written_files.append(rel)
        return f"{header}\n{detail}"
