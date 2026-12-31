"""Phase mixin ResearchPhaseMixin (T16 pure refactor from dsh.loop)."""
from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..agent_contract import (
    parse_finalizer_output,
)

from ..answer import (
    clean_final_answer,
    coverage_gate_issue,
    extract_evidence_marker,
    extract_prompt_total_count,
    parse_web_fetch_coverage,
)
from ..config import settings
from ..model import (
    _budget_timeout,
    record_llm_call,
    sanitize_error,
)
from ..sandbox import run_with_hard_timeout
from ..tools import ToolExecutor, ToolResult


def log(msg: str) -> None:
    """Resolve through dsh.loop so existing patch points keep working."""
    from .. import loop as _loop
    _loop.log(msg)


def call_model(*args, **kwargs):
    """Resolve through dsh.loop so existing patch points keep working."""
    from .. import loop as _loop
    return _loop.call_model(*args, **kwargs)


def parse_dsml_tool_calls(content: str, suffix: str = "dsml") -> Tuple[List[Dict[str, Any]], str]:
    """Recover tool calls emitted as raw DSML markup in assistant `content`.

    Some model gateways occasionally put tool-call markup in the text channel
    instead of `tool_calls`. Parsing it back is generic recovery (not tied to
    any task type); returns normalized tool_calls and any prose left over.
    """
    text = str(content or "")
    if "invoke name=" not in text:
        return [], text
    calls: List[Dict[str, Any]] = []
    starts = [m.start() for m in re.finditer(r"invoke\s+name\s*=", text)]
    if not starts:
        return [], text
    for idx, start in enumerate(starts):
        end = starts[idx + 1] if idx + 1 < len(starts) else len(text)
        block = text[start:end]
        m = re.search(r'invoke\s+name\s*=\s*"([^"]+)"', block)
        if not m:
            continue
        name = m.group(1).strip()
        args: Dict[str, Any] = {}
        for pm in re.finditer(
            r'parameter\s+name\s*=\s*"([^"]+)"(?:\s+string\s*=\s*"([^"]*)")?[^>]*>(.*?)</[^>]*parameter\s*>',
            block,
            re.S,
        ):
            pname = pm.group(1).strip()
            is_string = (pm.group(2) or "").lower() == "true"
            raw_val = pm.group(3).strip()
            # Strip accidental decorative markers surrounding the value.
            raw_val = re.sub(r"^<[^>]*>|</[^>]*>$", "", raw_val).strip()
            val: Any = raw_val
            if not is_string:
                try:
                    val = json.loads(raw_val)
                except Exception:
                    val = raw_val
            args[pname] = val
        if not name:
            continue
        calls.append({
            "id": f"call_{suffix}_{len(calls)}",
            "type": "function",
            "function": {
                "name": name,
                "arguments": json.dumps(args, ensure_ascii=False),
            },
        })
    prose = text[:starts[0]].strip() if starts else text
    # Drop leftover DSML container tags from any prose before the first invoke.
    prose = re.sub(r"<[^>]*(?:DSML|calls|invoke)[^>]*>", "", prose, flags=re.I).strip(" \t\r\n<｜|")
    # Some markup uses fullwidth delimiters without an ASCII '<...>' wrapper.
    if prose and not re.sub(r"[\s<｜|>/]*(?:DSML|calls)[\s<｜|>/]*", "", prose, flags=re.I).strip():
        prose = ""
    return calls, prose

def parse_tool_arguments(raw: Any) -> Dict[str, Any]:
    val: Any = raw
    if isinstance(raw, str):
        try:
            val = json.loads(raw or "{}")
        except Exception:
            return {}
    if not isinstance(val, dict):
        return {}
    # Some gateways wrap long tool arguments as {"raw": "<json-string>"}.
    # Unwrap one or more levels so `code` is found instead of returning
    # "ERROR: code required."
    for _ in range(3):
        if len(val) == 1 and "raw" in val and isinstance(val["raw"], str):
            try:
                inner = json.loads(val["raw"])
            except Exception:
                return {}
            if isinstance(inner, dict):
                val = inner
                continue
        break
    return val

def execute_tool_calls(
    executor: ToolExecutor,
    tcalls: List[Dict[str, Any]],
    deadline: Optional[float] = None,
) -> List[Tuple[Dict[str, Any], ToolResult, int]]:
    """Execute tool calls (parallel when safe), returning (call, ToolResult, elapsed_ms)."""
    results: List[Optional[Tuple[Dict[str, Any], ToolResult, int]]] = [None] * len(tcalls)

    def run_one(idx: int, tc: Dict[str, Any]) -> None:
        fn = tc.get("function") or {}
        name = str(fn.get("name") or "")
        args = parse_tool_arguments(fn.get("arguments"))
        t0 = time.time()
        if deadline is not None and deadline - t0 <= 1.5:
            res_obj = ToolResult(
                name=name, content="TOOL ERROR: skipped because the task time budget is nearly exhausted.",
                ok=False, status="skipped", error="time budget nearly exhausted",
            )
        else:
            tool_name = str((tc.get("function") or {}).get("name") or "")
            max_budget = 75.0 if tool_name == "crawl" else 45.0
            budget = 45.0 if deadline is None else max(1.5, min(max_budget, deadline - time.time()))
            if deadline is None and tool_name == "crawl":
                budget = 75.0
            try:
                res_obj = run_with_hard_timeout(
                    lambda: executor.execute_result(name, args), budget, f"tool {name}"
                )
            except TimeoutError as exc:
                hint = ""
                if name in ("web_fetch", "crawl", "web_links"):
                    hint = (
                        ". NOTE: check downloads/ via list_files for any already-saved non-empty files "
                        "and parse them locally with run_python (`import pymupdf` for PDFs). If no file "
                        "was saved for a URL, do NOT retry that same slow/timed-out URL again — it is "
                        "unreachable or too slow here; use other search results, snippets, or alternative domains."
                    )
                res_obj = ToolResult(
                    name=name, content=f"TOOL ERROR: {exc}{hint}", ok=False,
                    status="timeout", error=str(exc)[:300],
                )
            except Exception as exc:  # noqa: BLE001
                res_obj = ToolResult(
                    name=name, content=f"TOOL ERROR: {type(exc).__name__}: {str(exc)[:200]}",
                    ok=False, status="tool_error", error=f"{type(exc).__name__}: {str(exc)[:200]}",
                )
        elapsed = int((time.time() - t0) * 1000)
        res_obj.elapsed_ms = elapsed
        results[idx] = (tc, res_obj, elapsed)

    parallel_names = {"web_search", "web_fetch", "web_links", "read_file", "list_files"}
    if len(tcalls) > 1 and all(str((tc.get("function") or {}).get("name") or "") in parallel_names for tc in tcalls):
        # Do NOT use `with ThreadPoolExecutor(...)`: __exit__ calls shutdown(wait=True)
        # and would block past the wall deadline if an inner call ever stalls.
        ex = ThreadPoolExecutor(max_workers=min(4, len(tcalls)))
        try:
            futs = [ex.submit(run_one, i, tc) for i, tc in enumerate(tcalls)]
            wait_budget = max(1.0, (deadline - time.time()) if deadline is not None else 45.0) + 1.0
            from concurrent.futures import wait as _fut_wait
            done_set, _pending = _fut_wait(futs, timeout=wait_budget)
            for f in futs:
                if f not in done_set:
                    continue
                try:
                    f.result()
                except Exception as exc:
                    log(f"parallel tool failure: {type(exc).__name__}: {exc}")
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
    else:
        for i, tc in enumerate(tcalls):
            run_one(i, tc)

    out: List[Tuple[Dict[str, Any], ToolResult, int]] = []
    for i, tc in enumerate(tcalls):
        item = results[i]
        if item is None:
            fn = tc.get("function") or {}
            item = (tc, ToolResult(
                name=str(fn.get("name") or ""), content=f"TOOL ERROR: {fn.get('name')} failed",
                ok=False, status="tool_error", error="parallel execution failed", elapsed_ms=0,
            ), 0)
        out.append(item)
    for _, res_obj, _ in out:
        try:
            # Only observe the portion actually shown to the model.
            executor.observe_tool_result(res_obj.content[:settings.max_tool_result_chars * 2])
        except Exception as exc:
            log(f"execute_tool_calls: 忽略 {type(exc).__name__}: {exc}")
    return out

def _compress_tool_output(text: str, limit: int = 1800) -> str:
    """Shorten an old tool message while keeping evidence-bearing lines."""
    t = str(text or "")
    if len(t) <= limit:
        return t
    lines = t.splitlines()
    picked: List[str] = []
    size = 0
    # Keep query/URL/snippet/table rows first; those carry the actual evidence.
    priority = [
        ln for ln in lines
        if re.search(r"^(?:Query:|URL:|Title:|Snippet:|\[\d+\]|\d+\s*[|,])", ln.strip(), re.I)
    ]
    for ln in priority or lines:
        if size + len(ln) + 1 > limit - 60:
            break
        picked.append(ln)
        size += len(ln) + 1
    if not picked:
        picked = [t[: limit - 60]]
    return "\n".join(picked) + "\n...[older tool output compressed; key evidence kept in working memory]"

def _archive_tool_content(text: str) -> str:
    """Short metadata placeholder for an older tool output already in memory."""
    t = str(text or "")
    if len(t) <= 260:
        return t
    meta: List[str] = []
    for ln in t.splitlines():
        s = ln.strip()
        if s.startswith(("URL:", "Query:", "Title:", "Saved:", "HTTP:")) and len(s) <= 260:
            meta.append(s)
        if len(meta) >= 3:
            break
    head = re.sub(r"\s+", " ", t[:settings.tool_archive_preview_chars]).strip()
    detail = " | ".join(meta + ([head] if head else []))
    return ("[earlier tool output archived in WORKING MEMORY] " + detail)[:300].rstrip() + " ..."

def collapse_old_tool_messages(messages: List[Dict[str, Any]], keep_last: int = 1) -> int:
    """Collapse older tool outputs after their key facts are in working memory.

    The system prompt always carries the fresh working-memory digest; keeping
    every historical tool payload verbatim makes each later model call pay for
    the same long text again.  The latest tool batch stays intact so the model
    can inspect raw details before acting.
    """
    tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    if len(tool_indices) <= max(1, keep_last):
        return 0
    collapsed = 0
    for idx in tool_indices[: -max(1, keep_last)]:
        old = str(messages[idx].get("content") or "")
        if old.startswith("[earlier tool output archived"):
            continue
        new = _archive_tool_content(old)
        if new != old:
            messages[idx]["content"] = new
            collapsed += 1
    return collapsed

def trim_messages(messages: List[Dict[str, Any]], max_total_chars: int = 60000) -> None:
    """Keep context bounded without discarding evidence-bearing metadata."""
    def total() -> int:
        return sum(len(json.dumps(m, ensure_ascii=False)) for m in messages)

    if total() <= max_total_chars:
        return
    # Leave the most recent tool exchange intact; compress earlier outputs.
    for idx in range(1, max(1, len(messages) - 7)):
        msg = messages[idx]
        content = msg.get("content") or ""
        if msg.get("role") == "tool" and len(content) > 1800:
            msg["content"] = _compress_tool_output(content)
            if total() <= max_total_chars:
                return
    # If still too large, compress older assistant/tool text gradually.
    for idx in range(1, max(1, len(messages) - 4)):
        msg = messages[idx]
        if msg.get("role") == "tool" and len(msg.get("content") or "") > 1000:
            msg["content"] = _compress_tool_output(msg["content"], limit=1000)
            if total() <= max_total_chars:
                return

class ResearchPhaseMixin:
    """Phase methods extracted unchanged from AgentLoop."""

    def _call_llm(self, phase: str, request_messages: Sequence[Dict[str, Any]],
                  **kwargs: Any) -> Dict[str, Any]:
        st = self.state
        t0 = time.time()
        try:
            msg = call_model(self.base_url, self.key, st.model, list(request_messages), **kwargs)
        except Exception as exc:
            st.model_failures += 1
            st.last_model_error = sanitize_error(f"{type(exc).__name__}: {exc}", self.key)
            raise
        rec = record_llm_call(
            st.llm_calls, phase, request_messages, msg,
            int((time.time() - t0) * 1000),
            int(kwargs.get("max_tokens") or 0),
        )
        rec["model"] = st.model
        return msg


    def _research_fallback(self, step: int, exc: Exception) -> Optional[Dict[str, Any]]:
        st = self.state
        log(f"model step {step} failed: {sanitize_error(str(exc), self.key)}")
        rem2 = _budget_timeout(st.hard_deadline, margin=2.0, min_timeout=15.0, max_timeout=60.0)
        if rem2 <= 0.0:
            log("fallback model step skipped: insufficient remaining budget")
            return None
        try:
            return self._call_llm(
                "research_fallback", st.messages, tools=None,
                max_tokens=4096, timeout=rem2, temperature=0.1, retries=0,
                deadline=st.hard_deadline - 1.5,
            )
        except Exception as exc2:
            log(f"fallback model step failed: {sanitize_error(str(exc2), self.key)}")
            return None


    def _recover_dsml(self, step: int, content: str,
                      tcalls: List[Dict[str, Any]]) -> Tuple[str, List[Dict[str, Any]]]:
        if "invoke name=" in content and ("DSML" in content or "calls>" in content):
            recovered, prose = parse_dsml_tool_calls(content, suffix=f"step{step}")
            if recovered:
                log(f"recovered {len(recovered)} DSML tool call(s): {[str((t.get('function') or {}).get('name')) for t in recovered]}")
                return prose, recovered
            log("discarding unrecoverable raw DSML tool-call markup from assistant content")
            return "", tcalls
        return content, tcalls


    def _handle_direct_answer(self, step: int) -> str:
        """Return 'continue' to loop or 'break' to enter finalization."""
        st = self.state
        # Any task that needs external/file/tool verification must have at
        # least one successful tool round before a direct answer can stand.
        if (
            st.needs_tool_round and not st.tool_round_done and step < st.effective_max_rounds - 1
            and time.time() < st.soft_deadline - 15
            and st.tool_required_redirects < 2
        ):
            # Cap tool-use nudges at 2 (same as coverage_redirects): if the model
            # still refuses to call tools, proceed to finalization instead of
            # repeating the identical nudge 8 times and burning ~150s online.
            st.tool_required_redirects += 1
            st.messages.append({
                "role": "user",
                "content": (
                    "[Verification required] This task needs at least one successful tool-based "
                    "verification before answering (web search/fetch for external facts, or "
                    "run_python/run_command/file tools for files, code or ciphers). Call the "
                    "appropriate tool(s) now, inspect the result, then give the final answer. "
                    "Do not answer from memory alone or narrate a plan."
                ),
            })
            log("blocked direct answer: task requires a successful tool verification round")
            return "continue"
        coverage_problem = coverage_gate_issue(st.prompt, st.research_tool_outputs)
        if (
            coverage_problem
            and st.coverage_redirects < 2
            and step < settings.absolute_max_rounds - 1
            and time.time() < st.soft_deadline - 20.0
            and st.hard_deadline - time.time() > 50.0
        ):
            st.coverage_redirects += 1
            if st.effective_max_rounds <= step + 1:
                st.effective_max_rounds = min(settings.absolute_max_rounds, step + 3)
            st.messages.append({
                "role": "user",
                "content": (
                    f"[Coverage check failed: {coverage_problem}] The collected data is incomplete, "
                    "so a definite numeric/final answer is NOT allowed yet. Do not answer in this round. "
                    "Use run_python to extract the exact missing hrefs/links from the saved index or "
                    "source HTML (never hand-write guessed subdomains), then batch web_fetch only URLs "
                    "printed in tool output (up to 8 per call) or continue crawl with url_pattern/max_pages; "
                    "inspect downloads/crawl_*/index.json if crawl was used. Recompute and print "
                    "parsed_count=<parsed> before answering. If the data truly cannot be completed, "
                    "state 无法确定（数据不完整）."
                ),
            })
            log(f"blocked direct answer: incomplete coverage ({coverage_problem})")
            return "continue"
        return "break"


    def _run_step(self, step: int) -> bool:
        st = self.state
        if not self._check_round_cap(step):
            return False
        now = time.time()
        elapsed = now - settings.started
        if now > st.soft_deadline or st.hard_deadline - now < 42:
            log(f"soft deadline reached before step {step} (elapsed={elapsed:.1f}s)")
            return False
        remaining = max(20.0, min(90.0, (st.soft_deadline + 12.0) - now))
        # Always let the model choose the right tool for the current task
        # state; the decision layer supplies playbooks and hints rather than
        # hard-disabling tools for a presumed task type.
        if (
            step == 0
            and not st.pending_first_consumed
            and (st.pending_first_msg is not None or st.pending_first_error is not None)
        ):
            st.pending_first_consumed = True
            if st.pending_first_error is not None:
                exc = st.pending_first_error
                st.model_failures += 1
                st.last_model_error = sanitize_error(
                    f"{type(exc).__name__}: {exc}", st.key
                )
                msg = self._research_fallback(step, exc)
                if msg is None:
                    return False
            else:
                msg = st.pending_first_msg or {}
                meta = st.pending_first_meta
                record_llm_call(
                    st.llm_calls, "research",
                    meta.get("request_messages") or st.messages,
                    msg,
                    int(meta.get("elapsed_ms") or 0),
                    int(meta.get("max_tokens") or 0),
                )
        else:
            try:
                msg = self._call_llm(
                    "research", st.messages,
                    tools=st.tools_for_task, tool_choice="auto",
                    max_tokens=8192, timeout=max(40.0, float(remaining or 0.0)), temperature=0.1,
                    retries=0,
                    deadline=st.hard_deadline - 2.0,
                )
            except Exception as exc:
                msg = self._research_fallback(step, exc)
                if msg is None:
                    return False

        content = str(msg.get("content") or "")
        # Reasoning models can occasionally leak a malformed tool call as raw
        # DSML markup in `content` (usually when the tool JSON was truncated).
        tcalls = msg.get("tool_calls") or []
        content, tcalls = self._recover_dsml(step, content, tcalls)
        if content:
            st.last_content = content
        if not content and not tcalls:
            if (
                not st.empty_retry_used
                and step < st.effective_max_rounds - 1
                and time.time() < st.soft_deadline - 12
            ):
                st.empty_retry_used = True
                log(f"step={step} empty assistant response; retrying once")
                return True
            log(f"step={step} empty assistant response; stopping")
            return False
        assistant_record: Dict[str, Any] = {"role": "assistant", "content": content}
        if tcalls:
            assistant_record["tool_calls"] = tcalls
        st.messages.append(assistant_record)
        st.trace.add("assistant", content=content[:4000])
        log(f"step={step} tools={[str((t.get('function') or {}).get('name')) for t in tcalls]} content_len={len(content)}")

        if not tcalls:
            return self._handle_direct_answer(step) == "continue"

        if st.cap_wrapup_used and step >= st.effective_max_rounds:
            # Wrap-up step is for final synthesis from gathered evidence, not for
            # launching one more slow broad search after the round cap (observed
            # online: a wrap-up web_search wasted 6-45s and polluted memory).
            for tc in tcalls:
                name = str((tc.get("function") or {}).get("name") or "")
                args = parse_tool_arguments((tc.get("function") or {}).get("arguments"))
                skipped_text = "[Tool execution skipped: research round cap reached. Finalize from existing evidence now.]"
                st.messages.append({
                    "role": "tool",
                    "tool_call_id": str(tc.get("id") or ""),
                    "content": skipped_text,
                })
                st.trace.add(
                    "tool", name=name, arguments=args, result=skipped_text,
                    end_time=int(time.time() * 1000),
                )
            log("wrap-up step requested tools; skipped tool execution and finalizing now")
            return False

        now2 = time.time()
        if now2 > st.soft_deadline or st.hard_deadline - now2 < 34:
            # Not enough time to execute tools and still synthesize safely.
            for tc in tcalls:
                fn = tc.get("function") or {}
                name = str(fn.get("name") or "")
                args = parse_tool_arguments(fn.get("arguments"))
                st.messages.append({
                    "role": "tool",
                    "tool_call_id": str(tc.get("id") or ""),
                    "content": "[Tool execution skipped: time budget nearly exhausted. Finalize the answer now.]",
                })
                st.trace.add(
                    "tool", name=name, arguments=args, result="[skipped: time budget]",
                    end_time=int(time.time() * 1000),
                )
            log("skipped tool execution due to deadline")
            return False
        return self._run_tool_round(step, tcalls)


    def _apply_tool_results(
        self, done: List[Tuple[Dict[str, Any], ToolResult, int]],
    ) -> Tuple[List[Tuple[Dict[str, Any], str, Dict[str, Any], ToolResult, str, int]], str, bool]:
        st = self.state
        batch_success = False
        added_evidence = 0
        tool_entries: List[Tuple[Dict[str, Any], str, Dict[str, Any], ToolResult, str, int]] = []
        for tc, result_obj, elapsed_ms in done:
            fn = tc.get("function") or {}
            name = result_obj.name or str(fn.get("name") or "")
            args = parse_tool_arguments(fn.get("arguments"))
            result_trimmed = result_obj.content[:settings.max_tool_result_chars * 2]
            if result_obj.ok:
                batch_success = True
            added_evidence += int(st.memory.add_tool_result(name, args, result_obj) or 0)
            tool_entries.append((tc, name, args, result_obj, result_trimmed, elapsed_ms))
            if result_obj.ok:
                st.research_tool_outputs.append({
                    "name": name,
                    "args": args,
                    "ok": True,
                    "content": str(result_obj.content or "")[:20000],
                })
            else:
                st.recent_tool_failures.append(str(result_obj.content or "")[:8000])
                if len(st.recent_tool_failures) > 12:
                    st.recent_tool_failures = st.recent_tool_failures[-12:]
        if batch_success:
            st.tool_round_done = True
        fresh_progress = bool(batch_success and added_evidence > 0)
        if fresh_progress:
            st.no_progress_streak = 0
        else:
            st.no_progress_streak += 1
        if tool_entries and all(not result_obj.ok for _, _, _, result_obj, _, _ in tool_entries):
            st.consecutive_failed_tool_batches += 1
        else:
            st.consecutive_failed_tool_batches = 0
        hint = self._tool_failure_hint(tool_entries)
        if hint:
            st.memory.add_note(hint[:160])
        return tool_entries, hint, fresh_progress


    def _tool_failure_hint(
        self,
        tool_entries: List[Tuple[Dict[str, Any], str, Dict[str, Any], ToolResult, str, int]],
    ) -> str:
        """Deterministic failure hint derived from structured ToolResult statuses."""
        st = self.state
        failed = [
            (name, str(result_obj.status or "tool_error"))
            for _, name, _, result_obj, _, _ in tool_entries
            if not result_obj.ok
        ]
        if not failed:
            return ""
        failed_names = list(dict.fromkeys(name for name, _ in failed))
        error_types = list(dict.fromkeys(status for _, status in failed))
        counts: Dict[str, int] = {}
        for item in st.memory.tool_failures[-8:]:
            tool = str(item.get("tool") or "")
            counts[tool] = counts.get(tool, 0) + 1
        should_switch = st.consecutive_failed_tool_batches >= 2 or any(
            counts.get(name, 0) >= 2 for name in failed_names
        )
        error_hint = ""
        if any(s in ("blocked", "rate_limited_or_captcha") for s in error_types):
            error_hint = "A source is blocked/rate-limited; switch domain/provider instead of retrying it."
        elif "timeout" in error_types:
            error_hint = "A request timed out; do not retry the same host or another archive mirror; use a snippet or alternate source."
        elif "no_results" in error_types:
            error_hint = "No results came back; rewrite the query with an exact phrase, synonym, year or site:domain."
        elif any(s in ("parse_or_execution_error", "tool_error") for s in error_types):
            error_hint = "A tool failed to parse/execute; inspect the workspace/input or switch to a different tool."
        elif "network" in error_types:
            error_hint = "Network access failed; try another provider/source or a local tool if available."
        names_text = ", ".join(failed_names)
        if should_switch:
            return (
                f"[Tool feedback] The latest tool attempt(s) {names_text} failed repeatedly "
                f"or returned no usable content. {error_hint} "
                "Switch source/method/tool or simplify the query; avoid repeating the same failed call."
            ).strip()
        return (
            f"[Tool feedback] Some tool calls failed ({names_text}). {error_hint} "
            "Verify remaining evidence or choose a different source/tool."
        ).strip()


    def _augment_tool_hints(
        self,
        tool_entries: List[Tuple[Dict[str, Any], str, Dict[str, Any], ToolResult, str, int]],
        hint: str,
    ) -> str:
        st = self.state
        web_tool_names = {"web_search", "web_fetch", "web_links"}
        if tool_entries and all(name in web_tool_names for _, name, _, _, _, _ in tool_entries):
            st.web_only_streak += 1
        else:
            st.web_only_streak = 0
        if st.web_only_streak >= max(4, st.effective_max_web_rounds - 2):
            streak_hint = (
                f"[Research pacing] This is web-only research round {st.web_only_streak}. "
                "Do not repeat broad searches on the same question. Check every requested field: "
                "if all are supported, answer now. If a concrete candidate URL that likely contains "
                "the missing fact is already known, fetch that URL directly instead of running more "
                "broad searches; otherwise do at most one targeted search/fetch, then finalize from "
                "the best evidence."
            )
            hint = (str(hint or "") + "\n" + streak_hint).strip()
        return hint


    def _append_tool_messages(
        self, step: int,
        tool_entries: List[Tuple[Dict[str, Any], str, Dict[str, Any], ToolResult, str, int]],
        hint: str,
    ) -> None:
        st = self.state
        for idx, (tc, name, args, result_obj, result_trimmed, elapsed_ms) in enumerate(tool_entries):
            call_id = str(tc.get("id") or "")
            content_for_model = result_trimmed
            remaining_s = int(st.hard_deadline - time.time())
            if step >= 3:
                content_for_model = (
                    f"[Time note: about {remaining_s}s remain. Stop searching once key facts are verified; "
                    f"finish with the final answer in the next 1-2 rounds.]\n" + content_for_model
                )
            if idx == len(tool_entries) - 1 and hint:
                content_for_model = str(hint) + "\n" + content_for_model
            st.messages.append({
                "role": "tool",
                "tool_call_id": call_id,
                "content": content_for_model,
            })
            st.trace.add(
                "tool",
                name=name,
                arguments=args,
                result=result_trimmed[:6000],
                end_time=int(time.time() * 1000),
            )
            arg_preview = json.dumps(args, ensure_ascii=False)[:220]
            log(f"tool {name} done in {elapsed_ms}ms status={result_obj.status} ok={result_obj.ok} result_len={len(result_trimmed)} args={arg_preview} head={result_trimmed[:120]!r}")


    def _inject_coverage_feedback(self, step: int) -> None:
        st = self.state
        # Proactive coverage feedback: when object pages are missing, tell
        # the model the exact gap now instead of waiting for it to try a
        # final answer at the round cap.
        coverage_now = coverage_gate_issue(st.prompt, st.research_tool_outputs)
        if coverage_now and time.time() < st.soft_deadline - 25.0 and st.hard_deadline - time.time() > 45.0:
            cov_meta = parse_web_fetch_coverage(st.research_tool_outputs, prompt=st.prompt)
            if int(cov_meta.get("counted_statuses") or 0) > 0 or step >= 2:
                if step + 1 >= st.effective_max_rounds and st.effective_max_rounds < settings.absolute_max_rounds:
                    st.effective_max_rounds = min(settings.absolute_max_rounds, step + 3)
                    log(f"extended research rounds to {st.effective_max_rounds} for coverage gap")
                nudge = (
                    f"[Coverage status: {coverage_now}] Required pages are still missing. "
                    "Do NOT finalize, do NOT OCR images, and do NOT re-parse the same index while "
                    "required pages are missing. Use run_python to compare the prompt's required link "
                    "list with your saved files/statuses (print the missing URLs), then call web_fetch "
                    "for just those missing URLs, copying them verbatim from an earlier tool output. "
                    "Only compute and answer after every required page is saved."
                )
                st.messages.append({"role": "user", "content": nudge})
                log(f"coverage nudge injected: {coverage_now}")
            return
        prompt_total_now = extract_prompt_total_count(st.prompt)
        per_object_now = bool(re.search(
            r"(?:逐个|逐一)\s*(?:打开|访问|抓取|获取|读取|下载)", str(st.prompt or "")
        ))
        if not (per_object_now and prompt_total_now):
            return
        cov_done = parse_web_fetch_coverage(st.research_tool_outputs, prompt=st.prompt)
        if int(cov_done.get("ok") or 0) < prompt_total_now:
            return
        if step + 1 >= st.effective_max_rounds and st.effective_max_rounds < settings.absolute_max_rounds:
            st.effective_max_rounds = min(settings.absolute_max_rounds, step + 3)
            log(f"extended research rounds to {st.effective_max_rounds} after coverage complete")
        st.messages.append({
            "role": "user",
            "content": (
                f"[Coverage complete: {int(cov_done.get('ok') or 0)}/{prompt_total_now} "
                "required pages fetched successfully.] Stop further exploration, image "
                "inspection or index re-parsing. Run ONE compact calculation over the "
                "saved pages that prints the final statistic, then answer in the required "
                "format immediately."
            ),
        })
        log(
            f"coverage complete nudge injected: "
            f"{int(cov_done.get('ok') or 0)}/{prompt_total_now}"
        )


    def _run_tool_round(self, step: int, tcalls: List[Dict[str, Any]]) -> bool:
        st = self.state
        # A single tool batch must not swallow a huge chunk of a 180s budget:
        # cap routine batches at 25s and near-deadline batches to ~30% of what is left.
        remaining_wall = max(1.0, st.hard_deadline - time.time())
        batch_window = min(25.0, max(6.0, remaining_wall * 0.30))
        batch_deadline = min(st.hard_deadline - 8.0, time.time() + batch_window)
        done = execute_tool_calls(st.executor, tcalls, deadline=batch_deadline)
        tool_entries, hint, fresh_progress = self._apply_tool_results(done)
        hint = self._augment_tool_hints(tool_entries, hint)
        self._append_tool_messages(step, tool_entries, hint)
        self._inject_coverage_feedback(step)
        collapse_old_tool_messages(st.messages, keep_last=max(1, len(tool_entries)))
        trim_messages(st.messages, max_total_chars=40000)
        # Pin the compact working memory/contract into the system prompt so
        # later rounds keep evidence even after old tool outputs are trimmed.
        st.messages[0]["content"] = st.base_system_prompt + "\n\n" + st.memory.digest(max_chars=7000, max_tokens=2800)
        self._extend_round_caps(step, fresh_progress)
        if st.no_progress_streak >= 3:
            log(f"no new evidence for {st.no_progress_streak} consecutive rounds; finalizing")
            return False
        if st.web_only_streak >= st.effective_max_web_rounds:
            log(f"web-only round cap reached ({st.web_only_streak}/{st.effective_max_web_rounds}); finalizing")
            return False
        return True


    def _direct_research_candidate(self) -> str:
        st = self.state
        direct_candidate = ""
        for m in reversed(st.messages):
            if m.get("role") != "assistant":
                continue
            if not m.get("tool_calls"):
                raw = str(m.get("content") or "")
                payload = parse_finalizer_output(raw)
                inline_ids = extract_evidence_marker(raw)
                if inline_ids:
                    payload = dict(payload)
                    payload["inline_evidence_ids"] = inline_ids
                answer_text = str(payload.get("answer") or "")
                structured_ok = bool(
                    payload.get("structured")
                    and not payload.get("schema_errors")
                    and answer_text.strip()
                )
                candidate_text = answer_text if structured_ok else raw
                cand = clean_final_answer(candidate_text, st.prompt, st.contract)
                max_direct = 6000 if st.contract.mode in ("structured", "code") else 500
                if cand and len(cand) <= max_direct and (
                    st.contract.mode in ("structured", "code") or "\n" not in cand
                ):
                    direct_candidate = cand
                    if structured_ok or inline_ids:
                        st.finalizer_payload = payload
            break
        return direct_candidate
