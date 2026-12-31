"""Monotonic JSONL trace writer for the bench runner.

The runner accepts only conversation records (`user` / `assistant` / `tool`) in
`agent_trace.jsonl`. Internal phase telemetry events (`plan` / `verify` /
`reflection` / `refusal_rescue`) are written to a sibling debug file instead.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Dict
from .config import log, redact_sensitive, settings

PROTOCOL_ROLES = ("user", "assistant", "tool")
EVENTS_FILE_NAME = "agent_events.jsonl"


_SENSITIVE_FIELD_KEYS = {
    "token", "apikey", "api_key", "access_token", "authorization", "password",
    "secret", "cookie", "setcookie", "set-cookie",
}

_ATTACHMENT_MD_LINK_RE = re.compile(r"([!\[]\s*附件\s*\d+\s*\])\(\s*https?://[^)\s]+\s*\)")
_SIGNED_URL_QUERY_RE = re.compile(
    r"(https?://[^\s\)\]\"'<>?]+)\?([^\s\)\]\"'<>]*)",
    re.I,
)
_SENSITIVE_QUERY_KEYS_RE = re.compile(
    r"(?:^|&)(?:signature|expires|ossaccesskeyid|awsaccesskeyid|security-token|x-amz-signature|x-amz-credential|token|access_token)=",
    re.I,
)


def make_external_trace_path(trace_name: str = "agent_trace.jsonl") -> Path:
    """Place client trace (and sibling agent_events.jsonl) outside task cwd.

    Official runner docs: formal transcripts are collected by the platform model
    gateway; the client trace is only read from the absolute path passed in
    `<hb_result>.trace`. Keeping it outside cwd stops `run_python` `os.walk` from
    letting the model read its own live conversation mid-task.
    """
    safe_name = Path(str(trace_name or "agent_trace.jsonl")).name or "agent_trace.jsonl"
    root = Path(tempfile.gettempdir()) / f"hb_agent_traces_{os.getpid()}"
    root.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="run_", dir=str(root)))
    return (run_dir / safe_name).resolve()


def _redact_urls_in_trace_text(text: str) -> str:
    """Omit signed attachment URLs per official trace guidance while keeping [附件 N]."""
    s = _ATTACHMENT_MD_LINK_RE.sub(r"\1", text)

    def _strip_signed_qs(m: re.Match) -> str:
        base_url, qs = m.group(1), m.group(2)
        if _SENSITIVE_QUERY_KEYS_RE.search(qs or ""):
            return base_url + "?[query-omitted]"
        return m.group(0)

    return _SIGNED_URL_QUERY_RE.sub(_strip_signed_qs, s)


def _redact_trace_value(value: Any) -> Any:
    """Recursively redact credentials in trace fields without changing schema."""
    key = settings.debug_key or ""
    if isinstance(value, str):
        return _redact_urls_in_trace_text(redact_sensitive(value, key))
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            kn = str(k or "").strip().lower().replace("-", "_")
            if kn in _SENSITIVE_FIELD_KEYS or kn.replace("_", "") in _SENSITIVE_FIELD_KEYS:
                out[k] = "[redacted]" if v else v
            else:
                out[k] = _redact_trace_value(v)
        return out
    if isinstance(value, list):
        return [_redact_trace_value(v) for v in value]
    return value


class TraceWriter:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.events_path = path.with_name(EVENTS_FILE_NAME)
        self.seq = 0
        self.event_seq = 0
        self.turn = 1
        self.last_time = 0
        path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = path.open("w", encoding="utf-8", newline="\n")
        self._events_fh = None

    def _build_record(self, seq: int, role: str, fields: Dict[str, Any], now_ms: int) -> Dict[str, Any]:
        record: Dict[str, Any] = {
            "seq": seq,
            "turn": self.turn,
            "time": now_ms,
            "role": role,
        }
        for k, v in fields.items():
            if v is None:
                continue
            if k == "end_time":
                try:
                    v = max(int(v), now_ms)
                except Exception:
                    v = now_ms
            record[k] = _redact_trace_value(v)
        return record

    def add(self, role: str, **fields: Any) -> None:
        now_ms = int(time.time() * 1000)
        # Keep timestamps monotonic even when parallel tools finish together,
        # and never let end_time precede time (strict runner validation).
        now_ms = max(now_ms, self.last_time)
        self.last_time = now_ms
        if role in PROTOCOL_ROLES:
            record = self._build_record(self.seq, role, fields, now_ms)
            self._fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            self._fh.flush()
            self.seq += 1
            return
        if self._events_fh is None:
            self._events_fh = self.events_path.open("w", encoding="utf-8", newline="\n")
        record = self._build_record(self.event_seq, role, fields, now_ms)
        self._events_fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._events_fh.flush()
        self.event_seq += 1

    def close(self) -> None:
        for fh in (self._fh, self._events_fh):
            if fh is None:
                continue
            try:
                fh.close()
            except Exception as exc:
                log(f"close: 忽略 {type(exc).__name__}: {exc}")
