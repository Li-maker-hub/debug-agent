"""Monotonic JSONL trace writer for the bench runner.

The runner accepts only conversation records (`user` / `assistant` / `tool`) in
`agent_trace.jsonl`. Internal phase telemetry events (`plan` / `verify` /
`reflection` / `refusal_rescue`) are written to a sibling debug file instead.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict
from .config import log

PROTOCOL_ROLES = ("user", "assistant", "tool")
EVENTS_FILE_NAME = "agent_events.jsonl"


class TraceWriter:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.events_path = path.with_name(EVENTS_FILE_NAME)
        self.seq = 0
        self.event_seq = 0
        self.turn = 1
        self.last_time = 0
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
            record[k] = v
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
