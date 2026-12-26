"""Monotonic JSONL trace writer for the bench runner."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict
from .config import log

class TraceWriter:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.seq = 0
        self.turn = 1
        self.last_time = 0
        self._fh = path.open("w", encoding="utf-8", newline="\n")

    def add(self, role: str, **fields: Any) -> None:
        now_ms = int(time.time() * 1000)
        # Keep timestamps monotonic even when parallel tools finish together,
        # and never let end_time precede time (strict runner validation).
        now_ms = max(now_ms, self.last_time)
        self.last_time = now_ms
        record: Dict[str, Any] = {
            "seq": self.seq,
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
        self._fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._fh.flush()
        self.seq += 1

    def close(self) -> None:
        try:
            self._fh.close()
        except Exception as exc:
            log(f"close: 忽略 {type(exc).__name__}: {exc}")
