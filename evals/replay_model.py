"""Stdlib-only OpenAI-compatible replay server for offline agent evals.

The server returns a scripted queue of assistant messages for
``POST /chat/completions`` and a fixed model list for ``GET /models``.
When the queue is exhausted it repeats the last scripted response (or returns
empty content if no responses were configured).
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse


class ReplayState:
    """Thread-safe cursor over one case's scripted assistant responses."""

    def __init__(self, responses: Optional[List[Dict[str, Any]]] = None) -> None:
        self.responses: List[Dict[str, Any]] = [r for r in (responses or [])]
        self.index = 0
        self.lock = threading.Lock()
        self.models_requests = 0
        self.chat_requests = 0
        self.contract_calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0

    def next_response(self) -> Dict[str, Any]:
        with self.lock:
            self.chat_requests += 1
            if self.index < len(self.responses):
                item = self.responses[self.index]
                self.index += 1
                self._add_usage(item)
                return item
            if self.responses:
                item = self.responses[-1]
                self._add_usage(item)
                return item
            return {"content": ""}

    def _add_usage(self, item: Any) -> None:
        if not isinstance(item, dict):
            return
        usage = item.get("usage")
        if not isinstance(usage, dict):
            return
        def _num(key: str) -> int:
            try:
                return int(usage.get(key) or 0)
            except Exception:
                return 0
        p = _num("prompt_tokens")
        c = _num("completion_tokens")
        self.prompt_tokens += p
        self.completion_tokens += c
        self.total_tokens += _num("total_tokens") or (p + c)

    def note_models_request(self) -> None:
        with self.lock:
            self.models_requests += 1

    def note_contract_request(self, payload: Dict[str, Any]) -> None:
        """Count requests sent with the CONTRACT_PROMPT system message."""
        messages = payload.get("messages") if isinstance(payload, dict) else None
        if not isinstance(messages, list) or not messages:
            return
        first = messages[0] if isinstance(messages[0], dict) else {}
        content = str(first.get("content") or "") if first.get("role") == "system" else ""
        if "Classify the output format required" in content or (
            '"mode": "concise|structured|code|json"' in content and "numeric_only" in content
        ):
            with self.lock:
                self.contract_calls += 1


def _build_completion(request_payload: Dict[str, Any], scripted: Dict[str, Any]) -> Dict[str, Any]:
    item = scripted if isinstance(scripted, dict) else {"content": str(scripted or "")}
    content = item.get("content", "")
    if content is None:
        content = ""
    message: Dict[str, Any] = {"role": "assistant", "content": content}
    if "reasoning_content" in item:
        message["reasoning_content"] = item.get("reasoning_content") or ""

    raw_tool_calls = item.get("tool_calls") or []
    tool_calls: List[Dict[str, Any]] = []
    for idx, raw in enumerate(raw_tool_calls):
        if not isinstance(raw, dict):
            continue
        fn = raw.get("function") or {}
        args = fn.get("arguments", "{}")
        if isinstance(args, (dict, list)):
            args = json.dumps(args, ensure_ascii=False)
        elif not isinstance(args, str):
            args = "{}"
        tool_calls.append({
            "id": str(raw.get("id") or f"call_{idx}"),
            "type": str(raw.get("type") or "function"),
            "function": {
                "name": str(fn.get("name") or ""),
                "arguments": args,
            },
        })
    if tool_calls:
        message["tool_calls"] = tool_calls

    finish_reason = item.get("finish_reason") or ("tool_calls" if tool_calls else "stop")
    usage = item.get("usage")
    if not isinstance(usage, dict):
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    return {
        "id": f"chatcmpl-replay-{int(time.time() * 1000)}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": str(request_payload.get("model") or "mock-model"),
        "choices": [{
            "index": 0,
            "message": message,
            "finish_reason": finish_reason,
        }],
        "usage": usage,
    }


class _ReplayHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path.rstrip("/")
        if path == "/models" or path.endswith("/models"):
            self.server.replay_state.note_models_request()
            self._send_json(200, {"data": [{"id": "mock-model"}]})
            return
        self._send_json(404, {"error": {"message": f"not found: {self.path}"}})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path.rstrip("/")
        if not (path == "/chat/completions" or path.endswith("/chat/completions")):
            self._send_json(404, {"error": {"message": f"not found: {self.path}"}})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            payload = json.loads(raw.decode("utf-8", errors="replace") or "{}")
            if not isinstance(payload, dict):
                raise ValueError("request body must be a JSON object")
        except Exception as exc:
            self._send_json(400, {"error": {"message": f"bad request: {type(exc).__name__}: {exc}"}})
            return
        self.server.replay_state.note_contract_request(payload)
        scripted = self.server.replay_state.next_response()
        self._send_json(200, _build_completion(payload, scripted))


class ReplayModelServer:
    """Background HTTP server exposing the fake OpenAI endpoints on localhost."""

    def __init__(self, responses: Optional[List[Dict[str, Any]]] = None) -> None:
        self.state = ReplayState(responses)
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> "ReplayModelServer":
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _ReplayHandler)
        httpd.daemon_threads = True
        httpd.replay_state = self.state  # type: ignore[attr-defined]
        self._httpd = httpd
        self._thread = threading.Thread(
            target=httpd.serve_forever,
            kwargs={"poll_interval": 0.05},
            name="replay-model-server",
            daemon=True,
        )
        self._thread.start()
        return self

    @property
    def port(self) -> int:
        if self._httpd is None:
            raise RuntimeError("replay server is not started")
        return int(self._httpd.server_address[1])

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def chat_requests(self) -> int:
        return int(self.state.chat_requests)

    @property
    def models_requests(self) -> int:
        return int(self.state.models_requests)

    @property
    def contract_calls(self) -> int:
        return int(self.state.contract_calls)

    @property
    def total_tokens(self) -> int:
        return int(self.state.total_tokens)

    @property
    def prompt_tokens(self) -> int:
        return int(self.state.prompt_tokens)

    @property
    def completion_tokens(self) -> int:
        return int(self.state.completion_tokens)

    def stop(self) -> None:
        httpd = self._httpd
        thread = self._thread
        self._httpd = None
        self._thread = None
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:
                pass
            httpd.server_close()
        if thread is not None:
            thread.join(timeout=2.0)

    def __enter__(self) -> "ReplayModelServer":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a local OpenAI-compatible replay server.")
    parser.add_argument(
        "--case",
        help="Optional case JSON file whose 'responses' queue should be replayed.",
    )
    args = parser.parse_args()
    responses: List[Dict[str, Any]] = []
    if args.case:
        data = json.loads(Path(args.case).read_text(encoding="utf-8"))
        responses = data.get("responses") or []
    server = ReplayModelServer(responses).start()
    print(server.base_url, flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())