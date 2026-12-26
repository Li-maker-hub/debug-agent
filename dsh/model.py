"""CLI argument parsing and the OpenAI-compatible model client."""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

from .memory import estimate_tokens

from .config import log, redact_sensitive
from .sandbox import run_with_hard_timeout

def parse_args(argv: Sequence[str]) -> Tuple[str, str, str]:
    base_url = ""
    key = ""
    prompt: Optional[str] = None
    leftover: List[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        low = arg.lower()
        if low in ("--baseurl", "--base-url") and i + 1 < len(argv):
            base_url = argv[i + 1]
            i += 2
        elif low.startswith("--baseurl="):
            base_url = arg.split("=", 1)[1]
            i += 1
        elif low.startswith("--base-url="):
            base_url = arg.split("=", 1)[1]
            i += 1
        elif low == "--key" and i + 1 < len(argv):
            key = argv[i + 1]
            i += 2
        elif low.startswith("--key="):
            key = arg.split("=", 1)[1]
            i += 1
        elif low in ("prompt", "--prompt", "--task", "--input") and i + 1 < len(argv):
            prompt = argv[i + 1]
            i += 2
        elif low.startswith("--prompt="):
            prompt = arg.split("=", 1)[1]
            i += 1
        elif low.startswith("--task="):
            prompt = arg.split("=", 1)[1]
            i += 1
        elif low.startswith("--input="):
            prompt = arg.split("=", 1)[1]
            i += 1
        elif low in ("--prompt", "--task", "--input"):
            # Read the prompt from stdin when no value follows the flag.
            try:
                prompt = sys.stdin.read()
            except Exception:
                prompt = ""
            i += 1
        else:
            leftover.append(arg)
            i += 1
    if prompt is None:
        env_prompt = os.environ.get("HB_PROMPT")
        if env_prompt:
            prompt = env_prompt
        elif leftover and not leftover[0].startswith("-"):
            # Be permissive for harnesses that pass the task as the last plain argument.
            prompt = " ".join(leftover)
        elif not sys.stdin.isatty():
            try:
                prompt = sys.stdin.read()
            except Exception:
                prompt = None
    for arg in leftover:
        log(f"ignoring unknown argument: {arg[:80]!r}")
    if not base_url or not key or prompt is None:
        raise SystemExit("usage: agent --baseurl <url> --key <token> prompt \"<task>\"")
    return base_url.strip(), key, prompt

def sanitize_error(text: str, key: str = "") -> str:
    return redact_sensitive(str(text or ""), key)[:800]


def discover_model(base_url: str, key: str) -> str:
    env_model = (os.environ.get("HB_MODEL") or "").strip()
    if env_model:
        return env_model
    try:
        r = requests.get(
            base_url.rstrip("/") + "/models",
            headers={"Authorization": f"Bearer {key}"},
            timeout=10,
        )
        if r.status_code == 200:
            data = r.json().get("data") or []
            if data and isinstance(data[0], dict) and data[0].get("id"):
                return str(data[0]["id"])
    except Exception as exc:
        log(f"GET /models failed: {type(exc).__name__}: {sanitize_error(str(exc), key)}")
    return "deepseek-chat"

def clean_message_payload(message: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"role": "assistant", "content": message.get("content") or ""}
    if message.get("tool_calls"):
        out["tool_calls"] = message["tool_calls"]
    return out

def _budget_timeout(
    deadline: float,
    margin: float = 2.0,
    min_timeout: float = 15.0,
    max_timeout: float = 60.0,
) -> float:
    """Return a timeout derived from remaining wall-clock budget.

    Returns 0.0 when fewer than min_timeout seconds remain after reserving
    margin, so callers skip a call that would predictably fail instead of
    repeatedly hitting short fixed timeouts.
    """
    remaining = float(deadline) - time.time() - float(margin)
    if remaining < float(min_timeout):
        return 0.0
    return min(float(max_timeout), remaining)


def _normalize_model_response(r: Any) -> Dict[str, Any]:
    """Parse an OpenAI-compatible chat completion into our message dict."""
    data = r.json()
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"empty choices: {str(data)[:300]}")
    choice = choices[0] or {}
    msg = choice.get("message") or {}
    content = msg.get("content")
    if isinstance(content, list):
        # Some OpenAI-compatible servers return content parts.
        parts = []
        for part in content:
            if isinstance(part, dict):
                parts.append(str(part.get("text") or ""))
            else:
                parts.append(str(part))
        content = "".join(parts)
    out: Dict[str, Any] = {
        "role": "assistant",
        "content": content or "",
    }
    if msg.get("reasoning_content"):
        out["reasoning_content"] = msg.get("reasoning_content") or ""
    if choice.get("finish_reason"):
        out["finish_reason"] = choice.get("finish_reason")
    if isinstance(data.get("usage"), dict):
        out["usage"] = data.get("usage") or {}
    tcs = msg.get("tool_calls") or []
    norm_tcs = []
    for idx, tc in enumerate(tcs):
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function") or {}
        args = fn.get("arguments")
        if isinstance(args, (dict, list)):
            args = json.dumps(args, ensure_ascii=False)
        if not isinstance(args, str):
            args = "{}"
        norm_tcs.append(
            {
                "id": str(tc.get("id") or f"call_{idx}"),
                "type": "function",
                "function": {
                    "name": str(fn.get("name") or ""),
                    "arguments": args,
                },
            }
        )
    if norm_tcs:
        out["tool_calls"] = norm_tcs
    return out


def call_model(
    base_url: str,
    key: str,
    model: str,
    messages: List[Dict[str, Any]],
    tools: Optional[List[Dict[str, Any]]] = None,
    tool_choice: Any = None,
    max_tokens: int = 4096,
    timeout: float = 35.0,
    temperature: float = 0.1,
    retries: int = 1,
    deadline: Optional[float] = None,
) -> Dict[str, Any]:
    """One non-streaming chat completion. Returns the assistant message dict."""
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    base_timeout = max(1.0, float(timeout))
    current_timeout = base_timeout
    last_err = ""
    for attempt in range(max(0, retries) + 1):
        attempt_timeout = current_timeout
        if deadline is not None:
            remaining_budget = deadline - time.time()
            if remaining_budget <= 1.0:
                raise RuntimeError(f"model call deadline reached before attempt {attempt + 1}")
            attempt_timeout = min(attempt_timeout, remaining_budget)
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            if tool_choice is not None:
                payload["tool_choice"] = tool_choice
        try:
            post_timeout = (min(3.0, max(1.0, attempt_timeout)), max(1.0, attempt_timeout))
            r = run_with_hard_timeout(
                lambda: requests.post(url, headers=headers, json=payload, timeout=post_timeout),
                attempt_timeout,
                "model request",
            )
            if r.status_code != 200:
                body = r.text[:500] if r.text else ""
                last_err = f"HTTP {r.status_code}: {sanitize_error(body, key)}"
                # Some gateways reject a forced tool_choice; retry with auto.
                if tools and tool_choice is not None and r.status_code in (400, 422):
                    log(f"model call retry without forced tool_choice: {last_err[:200]}")
                    payload.pop("tool_choice", None)
                    retry_timeout = attempt_timeout
                    if deadline is not None:
                        retry_timeout = min(retry_timeout, max(1.0, deadline - time.time()))
                    r2 = run_with_hard_timeout(
                        lambda: requests.post(url, headers=headers, json=payload, timeout=post_timeout),
                        retry_timeout,
                        "model request",
                    )
                    if r2.status_code == 200:
                        r = r2
                    else:
                        last_err = f"HTTP {r2.status_code}: {sanitize_error(r2.text[:500], key)}"
                        raise RuntimeError(last_err)
                else:
                    raise RuntimeError(last_err)
            return _normalize_model_response(r)
        except Exception as exc:
            last_err = sanitize_error(f"{type(exc).__name__}: {exc}", key)
            log(f"model call attempt {attempt + 1} failed (timeout={attempt_timeout:.1f}s): {last_err[:300]}")
            timed_out = isinstance(exc, (TimeoutError, requests.exceptions.Timeout))
            if attempt < retries:
                if timed_out:
                    # A wall-clock timeout consumed the whole attempt budget.
                    # Expand the retry budget instead of repeating the same
                    # short timeout twice in a row.
                    next_timeout = attempt_timeout * 1.5
                    if deadline is not None:
                        remaining_after = deadline - time.time() - 1.0
                        if remaining_after <= 1.0:
                            log("model call retry skipped: deadline budget exhausted after timeout")
                            break
                        next_timeout = min(next_timeout, remaining_after)
                    current_timeout = max(1.0, next_timeout)
                    log(
                        f"model call timeout retry expands budget: "
                        f"{attempt_timeout:.1f}s -> {current_timeout:.1f}s"
                    )
                elif deadline is not None and deadline - time.time() <= 1.0:
                    log("model call retry skipped: deadline budget exhausted")
                    break
                time.sleep(0.8)
    raise RuntimeError(last_err or "model call failed")


def estimate_messages_tokens(messages: Sequence[Dict[str, Any]]) -> int:
    """Approximate prompt size for telemetry when provider usage is absent."""
    total = 0.0
    for m in messages or []:
        total += estimate_tokens(str(m.get("content") or ""))
        tcalls = m.get("tool_calls")
        if tcalls:
            try:
                total += estimate_tokens(json.dumps(tcalls, ensure_ascii=False))
            except Exception:
                pass
    return int(round(total))


def record_llm_call(
    records: List[Dict[str, Any]],
    phase: str,
    messages: Sequence[Dict[str, Any]],
    msg: Dict[str, Any],
    elapsed_ms: int,
    max_tokens: int,
) -> Dict[str, Any]:
    """Append one compact telemetry record for a model call (debug summary)."""
    content = str(msg.get("content") or "")
    reasoning = str(msg.get("reasoning_content") or "")
    usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
    prompt_tokens = usage.get("prompt_tokens") if usage else None
    if prompt_tokens is None and usage:
        prompt_tokens = usage.get("input_tokens")
    completion_tokens = usage.get("completion_tokens") if usage else None
    if completion_tokens is None and usage:
        completion_tokens = usage.get("output_tokens")
    rec: Dict[str, Any] = {
        "phase": str(phase),
        "max_tokens": int(max_tokens),
        "elapsed_ms": int(elapsed_ms),
        "prompt_chars": sum(len(str(m.get("content") or "")) for m in (messages or [])),
        "prompt_tokens_est": estimate_messages_tokens(messages),
        "reasoning_chars": len(reasoning),
        "content_chars": len(content),
        "empty_content": not bool(content.strip()),
        "finish_reason": str(msg.get("finish_reason") or ""),
    }
    if prompt_tokens is not None:
        rec["prompt_tokens"] = int(prompt_tokens)
    if completion_tokens is not None:
        rec["completion_tokens"] = int(completion_tokens)
    records.append(rec)
    if len(records) > 60:
        del records[:-60]
    return rec
