"""Research loop, tool-call dispatch, compression and finalization state machine."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .agent_contract import derive_output_contract, task_requires_tool
from .memory import WorkingMemory

from .answer import (
    _answers_conflict,
    _final_gate_rewrite_answer,
    _finalizer_empty_note,
    clean_final_answer,
    coverage_gate_issue,
    detect_truncated_long_answer,
    extract_direct_chain_path_candidate,
    extract_prompt_total_count,
    extract_research_computed_candidate,
    is_abstain_answer,
    parse_web_fetch_coverage,
    strict_output_format_issue,
    submission_fallback_answer,
)
from .config import (
    ABSOLUTE_MAX_ROUNDS,
    DECISION_LOG_NAME,
    FINALIZER_LENGTH_RETRY_MAX_TOKENS,
    FINALIZER_MAX_TOKENS,
    HARD_DEADLINE_SECONDS,
    MAX_ROUNDS,
    MAX_TOOL_RESULT_CHARS,
    MAX_WEB_ROUNDS,
    SOFT_DEADLINE_SECONDS,
    STARTED,
    TRACE_NAME,
    _probe_local_tool_status,
    log,
)
from .decision import (
    JevDecisionLayer,
    _apply_web_route_budget,
    _extend_round_caps_after_evidence,
)
from .model import (
    _budget_timeout,
    call_model,
    discover_model,
    record_llm_call,
    sanitize_error,
)
from .prompts import FINALIZE_PROMPT, FINALIZER_SYSTEM_PROMPT, SYSTEM_PROMPT
from .sandbox import run_with_hard_timeout
from .skills import SKILL_REGISTRY, _has_visual_attachment, skills_prompt_block
from .tools import TOOLS, ToolExecutor, ToolResult
from .trace import TraceWriter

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
                res_obj = ToolResult(
                    name=name, content=f"TOOL ERROR: {exc}", ok=False,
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
        with ThreadPoolExecutor(max_workers=min(4, len(tcalls))) as ex:
            futs = [ex.submit(run_one, i, tc) for i, tc in enumerate(tcalls)]
            for f in futs:
                try:
                    f.result()
                except Exception as exc:
                    log(f"parallel tool failure: {type(exc).__name__}: {exc}")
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
            executor.observe_tool_result(res_obj.content[:MAX_TOOL_RESULT_CHARS * 2])
        except Exception:
            pass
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
    head = re.sub(r"\s+", " ", t[:180]).strip()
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


def _new_finalization_stats() -> Dict[str, Any]:
    return {
        "finalizer_calls": 0,
        "finalizer_length_retry_calls": 0,
        "finalizer_override": False,
        "empty_finalizer_responses": 0,
        "compact_finalizer_calls": 0,
        "gate_retry_calls": 0,
        "gate_retry_accepted": False,
    }


def _new_gate_report() -> Dict[str, Any]:
    return {
        "ok": False,
        "reasons": [],
        "warnings": [],
        "probability": 0.0,
        "evidence_overlap": 0.0,
        "honest_uncertain": False,
        "uncertainty_state": "pending",
        "relevant_evidence_count": 0,
        "submission_blocked": False,
    }


@dataclass
class RunState:
    """All mutable state for one research+finalization run."""

    base_url: str
    key: str
    prompt: str
    root: Path
    trace_path: Path
    trace: TraceWriter
    executor: ToolExecutor
    model: str = ""
    decision_path: Path = field(default_factory=lambda: Path("."))
    decision: Any = None
    task_score: Dict[str, Any] = field(default_factory=dict)
    budgets: Dict[str, Any] = field(default_factory=dict)
    effective_max_rounds: int = MAX_ROUNDS
    effective_max_web_rounds: int = MAX_WEB_ROUNDS
    chosen_playbooks: List[str] = field(default_factory=list)
    route_result: Dict[str, Any] = field(default_factory=dict)
    contract: Any = None
    memory: Any = None
    require_tool_round: bool = False
    needs_tool_round: bool = False
    tool_round_done: bool = False
    today: str = ""
    skill_block: str = ""
    tools_for_task: List[Dict[str, Any]] = field(default_factory=list)
    base_system_prompt: str = ""
    messages: List[Dict[str, Any]] = field(default_factory=list)
    last_content: str = ""
    empty_retry_used: bool = False
    web_only_streak: int = 0
    no_progress_streak: int = 0
    coverage_redirects: int = 0
    recent_evidence_flags: List[bool] = field(default_factory=list)
    cap_wrapup_used: bool = False
    research_tool_outputs: List[Dict[str, Any]] = field(default_factory=list)
    llm_calls: List[Dict[str, Any]] = field(default_factory=list)
    finalization_stats: Dict[str, Any] = field(default_factory=_new_finalization_stats)
    model_failures: int = 0
    last_model_error: str = ""
    gate_report: Dict[str, Any] = field(default_factory=_new_gate_report)
    soft_deadline: float = 0.0
    hard_deadline: float = 0.0
    answer: str = ""
    final_messages: Optional[List[Dict[str, Any]]] = None
    direct_reasons: List[str] = field(default_factory=list)
    chain_candidate: str = ""
    finalization_reasons: List[str] = field(default_factory=list)


class AgentLoop:
    """Research loop + finalizer coordinator using explicit RunState."""

    def __init__(self, base_url: str, key: str, prompt: str) -> None:
        root = Path.cwd().resolve()
        trace_path = (root / TRACE_NAME).resolve()
        trace = TraceWriter(trace_path)
        executor = ToolExecutor(root)
        self.base_url = base_url
        self.key = key
        self.state = RunState(
            base_url=base_url,
            key=key,
            prompt=prompt,
            root=root,
            trace_path=trace_path,
            trace=trace,
            executor=executor,
        )

    # ------------------------------------------------------------------
    # Preparation
    # ------------------------------------------------------------------
    def prepare(self) -> None:
        st = self.state
        st.model = discover_model(self.base_url, self.key)
        log(f"model={st.model} cwd={st.root} prompt_len={len(st.prompt)}")

        st.decision_path = (st.root / DECISION_LOG_NAME).resolve()
        st.decision = JevDecisionLayer(st.prompt, st.decision_path)
        st.task_score = st.decision.score_task()
        st.budgets = st.task_score.get("budgets") or {}
        st.effective_max_rounds = max(1, int(st.budgets.get("max_rounds") or MAX_ROUNDS))
        st.effective_max_web_rounds = max(1, int(st.budgets.get("max_web_rounds") or MAX_WEB_ROUNDS))
        st.chosen_playbooks, st.route_result = st.decision.choose_playbooks(
            max_skills=max(1, int(st.budgets.get("max_playbooks") or 2))
        )
        # web_research / multi_site routes get a 16-round research budget
        # (medium baseline is 14); update the same budgets dict so jev_route logs it.
        _apply_web_route_budget(st.budgets, st.chosen_playbooks)
        st.effective_max_rounds = max(1, int(st.budgets.get("max_rounds") or st.effective_max_rounds))
        st.effective_max_web_rounds = max(1, int(st.budgets.get("max_web_rounds") or st.effective_max_web_rounds))
        st.contract = derive_output_contract(st.prompt)
        st.memory = WorkingMemory(st.prompt, st.contract)
        st.require_tool_round = any(
            bool((SKILL_REGISTRY["playbooks"].get(p) or {}).get("require_tool_round"))
            for p in st.chosen_playbooks
        )
        st.needs_tool_round = bool(
            st.require_tool_round or task_requires_tool(st.prompt) or _has_visual_attachment(st.prompt)
        )
        st.tool_round_done = False
        st.today = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d")
        st.skill_block = skills_prompt_block(st.prompt, st.chosen_playbooks)
        st.tools_for_task = TOOLS
        st.base_system_prompt = SYSTEM_PROMPT.replace("{tool_probe}", _probe_local_tool_status())
        if st.skill_block:
            st.base_system_prompt += "\n\n" + st.skill_block
        st.base_system_prompt += f"\nCurrent date: {st.today} (UTC+8)."
        system_prompt = st.base_system_prompt + "\n\n" + st.memory.digest(max_tokens=1300)
        log(f"output_contract={json.dumps(st.contract.to_dict(), ensure_ascii=False)}")
        log(f"skills_loaded={list(SKILL_REGISTRY['playbooks'].keys())} providers={list(SKILL_REGISTRY['providers'].keys())}")
        log(
            "jev_route=" + json.dumps({
                "selected": st.chosen_playbooks,
                "routing_score": st.route_result.get("routing_score"),
                "routing_method": st.route_result.get("routing_method"),
                "complexity": st.task_score.get("label"),
                "budgets": st.budgets,
                "needs_tool_round": st.needs_tool_round,
            }, ensure_ascii=False)
        )
        st.messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": st.prompt},
        ]
        st.trace.add("user", content=st.prompt[:8000])
        log(f"prompt_loaded chars={len(st.prompt)}")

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
        record_llm_call(
            st.llm_calls, phase, request_messages, msg,
            int((time.time() - t0) * 1000),
            int(kwargs.get("max_tokens") or 0),
        )
        return msg

    # ------------------------------------------------------------------
    # Top-level run
    # ------------------------------------------------------------------
    def run(self) -> Tuple[str, List[Dict[str, str]], Path, Dict[str, Any]]:
        st = self.state
        st.soft_deadline = STARTED + SOFT_DEADLINE_SECONDS
        st.hard_deadline = STARTED + HARD_DEADLINE_SECONDS
        try:
            for step in range(ABSOLUTE_MAX_ROUNDS + 1):
                if not self._run_step(step):
                    break
            self._finalize()
        finally:
            st.trace.close()
        self._copy_debug_artifacts()
        outputs = self._collect_outputs()
        return st.answer, outputs, st.trace_path, st.gate_report

    # ------------------------------------------------------------------
    # Research loop
    # ------------------------------------------------------------------
    def _check_round_cap(self, step: int) -> bool:
        st = self.state
        if step < st.effective_max_rounds:
            return True
        if (
            not st.cap_wrapup_used
            and time.time() < st.soft_deadline - 8.0
            and st.hard_deadline - time.time() > 45.0
        ):
            st.cap_wrapup_used = True
            log(
                f"round cap reached before step {step} (effective_max_rounds={st.effective_max_rounds}); "
                "allowing 1 wrap-up step before finalizer"
            )
            st.messages.append({
                "role": "user",
                "content": (
                    "[Round cap reached] You have exactly ONE wrap-up research step before the "
                    "final synthesizer. Use it to finish the most important missing verification "
                    "or give your final answer now; do not start a new broad exploration. After "
                    "this step tools close and the final answer is synthesized."
                ),
            })
            return True
        log(f"round cap reached before step {step} (effective_max_rounds={st.effective_max_rounds})")
        return False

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
        ):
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
            and step < ABSOLUTE_MAX_ROUNDS - 1
            and time.time() < st.soft_deadline - 20.0
            and st.hard_deadline - time.time() > 50.0
        ):
            st.coverage_redirects += 1
            if st.effective_max_rounds <= step + 1:
                st.effective_max_rounds = min(ABSOLUTE_MAX_ROUNDS, step + 3)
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
            st.decision._record(
                "choice",
                question="Is coverage sufficient to finalize?",
                action="continue_fetching",
                confidence=0.9,
                reason=coverage_problem,
            )
            log(f"blocked direct answer: incomplete coverage ({coverage_problem})")
            return "continue"
        return "break"

    def _run_step(self, step: int) -> bool:
        st = self.state
        if not self._check_round_cap(step):
            return False
        now = time.time()
        elapsed = now - STARTED
        if now > st.soft_deadline or st.hard_deadline - now < 42:
            log(f"soft deadline reached before step {step} (elapsed={elapsed:.1f}s)")
            return False
        remaining = max(20.0, min(90.0, (st.soft_deadline + 12.0) - now))
        # Always let the model choose the right tool for the current task
        # state; the decision layer supplies playbooks and hints rather than
        # hard-disabling tools for a presumed task type.
        try:
            msg = self._call_llm(
                "research", st.messages,
                tools=st.tools_for_task, tool_choice="auto",
                max_tokens=8192, timeout=remaining, temperature=0.1,
                retries=1 if elapsed < 80 else 0,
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
    ) -> Tuple[List[Tuple[Dict[str, Any], str, Dict[str, Any], ToolResult, str, int]], Dict[str, Any], bool]:
        st = self.state
        batch_success = False
        added_evidence = 0
        tool_entries: List[Tuple[Dict[str, Any], str, Dict[str, Any], ToolResult, str, int]] = []
        for tc, result_obj, elapsed_ms in done:
            fn = tc.get("function") or {}
            name = result_obj.name or str(fn.get("name") or "")
            args = parse_tool_arguments(fn.get("arguments"))
            result_trimmed = result_obj.content[:MAX_TOOL_RESULT_CHARS * 2]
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
        if batch_success:
            st.tool_round_done = True
        fresh_progress = bool(batch_success and added_evidence > 0)
        if fresh_progress:
            st.no_progress_streak = 0
        else:
            st.no_progress_streak += 1
        decision_result = st.decision.after_tools([
            (name, result_obj, elapsed_ms)
            for _, name, _, result_obj, _, elapsed_ms in tool_entries
        ])
        if decision_result.get("hint"):
            st.memory.add_note(str(decision_result["hint"])[:160])
        return tool_entries, decision_result, fresh_progress

    def _augment_decision_hints(
        self,
        tool_entries: List[Tuple[Dict[str, Any], str, Dict[str, Any], ToolResult, str, int]],
        decision_result: Dict[str, Any],
    ) -> None:
        st = self.state
        local_names = {"run_python", "run_command", "read_file", "write_file", "list_files", "glob", "grep"}
        if tool_entries and (
            decision_result.get("action") == "switch_strategy"
            or any(name in local_names for _, name, _, _, _, _ in tool_entries)
        ):
            excerpt = "\n".join(
                f"{name}: {result_trimmed[:350]}"
                for _, name, _, _, result_trimmed, _ in tool_entries
            )[:1000]
            added = st.decision.reroute_playbooks(excerpt)
            if added:
                pb_text = "\n".join(
                    f"### Skill: {n}\n{str(SKILL_REGISTRY['playbooks'].get(n, {}).get('text', ''))[:900]}"
                    for n in added
                )
                reroute_hint = (
                    "[Decision layer reroute] The tool phase suggests additional playbook(s): "
                    + ", ".join(added) + "\n" + pb_text
                )
                decision_result["hint"] = (
                    str(decision_result.get("hint") or "") + "\n" + reroute_hint
                ).strip()[:1800]
                log(f"rerouted playbooks added={added} loaded={st.decision.loaded_skills}")
        web_tool_names = {"web_search", "web_fetch", "web_links"}
        if tool_entries and all(name in web_tool_names for _, name, _, _, _, _ in tool_entries):
            st.web_only_streak += 1
        else:
            st.web_only_streak = 0
        if st.web_only_streak >= max(4, st.effective_max_web_rounds - 2):
            streak_hint = (
                f"[Decision layer] This is web-only research round {st.web_only_streak}. "
                "Do not repeat broad searches on the same question. Check every requested field: "
                "if all are supported, answer now. If a concrete candidate URL that likely contains "
                "the missing fact is already known, fetch that URL directly instead of running more "
                "broad searches; otherwise do at most one targeted search/fetch, then finalize from "
                "the best evidence."
            )
            decision_result["hint"] = (
                str(decision_result.get("hint") or "") + "\n" + streak_hint
            ).strip()
            st.decision._record(
                "choice",
                question="Should web research continue?",
                action="stop_searching",
                confidence=0.7,
                streak=st.web_only_streak,
            )

    def _append_tool_messages(
        self, step: int,
        tool_entries: List[Tuple[Dict[str, Any], str, Dict[str, Any], ToolResult, str, int]],
        decision_result: Dict[str, Any],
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
            if idx == len(tool_entries) - 1 and decision_result.get("hint"):
                content_for_model = str(decision_result["hint"]) + "\n" + content_for_model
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
                if step + 1 >= st.effective_max_rounds and st.effective_max_rounds < ABSOLUTE_MAX_ROUNDS:
                    st.effective_max_rounds = min(ABSOLUTE_MAX_ROUNDS, step + 3)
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
        if step + 1 >= st.effective_max_rounds and st.effective_max_rounds < ABSOLUTE_MAX_ROUNDS:
            st.effective_max_rounds = min(ABSOLUTE_MAX_ROUNDS, step + 3)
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

    def _extend_round_caps(self, step: int, fresh_progress: bool) -> None:
        st = self.state
        now3 = time.time()
        time_for_extra = (now3 < st.soft_deadline - 35 and st.hard_deadline - now3 > 55)
        st.recent_evidence_flags.append(bool(fresh_progress))
        if len(st.recent_evidence_flags) > 2:
            st.recent_evidence_flags = st.recent_evidence_flags[-2:]
        effective_max_rounds, effective_max_web_rounds, cap_notes = (
            _extend_round_caps_after_evidence(
                step,
                st.effective_max_rounds,
                st.effective_max_web_rounds,
                st.web_only_streak,
                st.recent_evidence_flags,
                time_for_extra,
                st.cap_wrapup_used,
            )
        )
        st.effective_max_rounds = effective_max_rounds
        st.effective_max_web_rounds = effective_max_web_rounds
        for note in cap_notes:
            log(note)

    def _run_tool_round(self, step: int, tcalls: List[Dict[str, Any]]) -> bool:
        st = self.state
        done = execute_tool_calls(st.executor, tcalls, deadline=st.hard_deadline - 4.0)
        tool_entries, decision_result, fresh_progress = self._apply_tool_results(done)
        self._augment_decision_hints(tool_entries, decision_result)
        self._append_tool_messages(step, tool_entries, decision_result)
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

# ------------------------------------------------------------------
    # Finalization helpers
    # ------------------------------------------------------------------
    def _direct_research_candidate(self) -> str:
        st = self.state
        direct_candidate = ""
        for m in reversed(st.messages):
            if m.get("role") != "assistant":
                continue
            if not m.get("tool_calls"):
                cand = clean_final_answer(str(m.get("content") or ""), st.prompt, st.contract)
                max_direct = 6000 if st.contract.mode in ("structured", "code") else 500
                if cand and len(cand) <= max_direct and (
                    st.contract.mode in ("structured", "code") or "\n" not in cand
                ):
                    direct_candidate = cand
            break
        return direct_candidate

    def _submit_gate(self, candidate: str, fallback_abstain: bool = False) -> Dict[str, Any]:
        st = self.state
        gate_res = st.decision.gate_answer(
            candidate, st.contract,
            evidence_count=st.memory.evidence_count(),
            tool_round_done=st.tool_round_done,
            needs_tool=st.needs_tool_round,
            allow_uncertain=True,
            evidence_text=st.memory.evidence_text(),
            fallback_abstain=fallback_abstain,
            failure_statuses=st.memory.failure_statuses(),
            relevant_evidence_count=st.memory.relevant_evidence_count(candidate),
        )
        warnings = list(gate_res.get("warnings") or [])
        extra_reasons: List[str] = []
        notes: List[str] = []
        strict_issue = strict_output_format_issue(candidate, st.prompt)
        if strict_issue:
            extra_reasons.append("strict_output_format_violated")
            notes.append(strict_issue)
        trunc_issue = detect_truncated_long_answer(
            candidate, st.prompt, st.contract, st.research_tool_outputs,
            warnings, Path.cwd().resolve(),
        )
        if trunc_issue:
            extra_reasons.append("truncated_long_answer")
            notes.append(trunc_issue)
        cov_issue = coverage_gate_issue(st.prompt, st.research_tool_outputs)
        if cov_issue and not fallback_abstain and candidate and not is_abstain_answer(candidate):
            extra_reasons.append("coverage_incomplete")
            notes.append(cov_issue)
        if extra_reasons:
            gate_res["ok"] = False
            gate_res["reasons"] = list(dict.fromkeys(
                list(gate_res.get("reasons") or []) + extra_reasons
            ))
            gate_res["warnings"] = warnings
            gate_res["gate_notes"] = notes
            log(f"extra gate checks failed reasons={extra_reasons} notes={notes}")
        return gate_res

    def _try_direct_candidate(self, direct_candidate: str) -> None:
        st = self.state
        st.direct_reasons = []
        if not direct_candidate:
            return
        st.memory.add_candidate(direct_candidate[:100], "candidate", "research direct answer")
        direct_gate = self._submit_gate(direct_candidate)
        if direct_gate.get("ok"):
            st.answer = direct_candidate
            st.memory.add_candidate(direct_candidate[:100], "accepted", "direct answer passed gate")
            log(f"direct answer reused chars={len(st.answer)}")
            if direct_gate.get("warnings"):
                log(f"direct answer soft warnings={direct_gate.get('warnings')}")
            return
        st.direct_reasons = list(direct_gate.get("reasons") or [])
        st.memory.add_excluded(direct_candidate[:120])
        st.memory.add_candidate(direct_candidate[:100], "rejected", ",".join(st.direct_reasons)[:80])
        log(f"direct answer rejected reasons={st.direct_reasons}")

    def _call_first_finalizer(self, final_messages: List[Dict[str, Any]],
                              final_timeout: float) -> Tuple[str, Dict[str, Any]]:
        st = self.state
        raw_answer = ""
        first_finalizer_msg: Dict[str, Any] = {}
        try:
            st.finalization_stats["finalizer_calls"] += 1
            first_finalizer_msg = self._call_llm(
                "finalizer", final_messages,
                tools=None, max_tokens=FINALIZER_MAX_TOKENS,
                timeout=final_timeout, temperature=0.0, retries=0,
                deadline=st.hard_deadline - 1.5,
            )
            raw_answer = str(first_finalizer_msg.get("content") or "").strip()
            st.answer = clean_final_answer(raw_answer, st.prompt, st.contract)
            log(f"finalizer chars={len(raw_answer)} cleaned={len(st.answer)} timeout={final_timeout:.1f}s")
            if not raw_answer:
                st.finalization_stats["empty_finalizer_responses"] += 1
                log(f"finalizer empty response: {_finalizer_empty_note(first_finalizer_msg)}")
        except Exception as exc:
            log(f"finalizer failed: {sanitize_error(str(exc), self.key)}")
        return raw_answer, first_finalizer_msg

    def _retry_length_finalizer(self) -> str:
        st = self.state
        length_retry_timeout = _budget_timeout(
            st.hard_deadline, margin=2.0, min_timeout=15.0, max_timeout=60.0,
        )
        if length_retry_timeout <= 0.0:
            log("finalizer length retry skipped: insufficient remaining budget")
            return ""
        st.finalization_stats["finalizer_length_retry_calls"] += 1
        length_retry_messages = list(st.final_messages or []) + [{
            "role": "user",
            "content": (
                "[Length retry] The previous finalizer response produced no answer text "
                "because finish_reason=length. Retry once with a larger output budget "
                f"(max_tokens={FINALIZER_LENGTH_RETRY_MAX_TOKENS}): keep internal reasoning "
                "brief and output the final answer text directly now."
            ),
        }]
        try:
            fm_len = self._call_llm(
                "finalizer_length_retry", length_retry_messages,
                tools=None, max_tokens=FINALIZER_LENGTH_RETRY_MAX_TOKENS,
                timeout=length_retry_timeout, temperature=0.0, retries=0,
                deadline=st.hard_deadline - 1.3,
            )
            raw_answer = str(fm_len.get("content") or "").strip()
            if raw_answer:
                st.answer = clean_final_answer(raw_answer, st.prompt, st.contract)
                st.final_messages = length_retry_messages
                log(
                    f"finalizer length retry chars={len(raw_answer)} "
                    f"cleaned={len(st.answer)} timeout={length_retry_timeout:.1f}s"
                )
            else:
                st.finalization_stats["empty_finalizer_responses"] += 1
                log(f"finalizer length retry empty response: {_finalizer_empty_note(fm_len)}")
            return raw_answer
        except Exception as exc:
            log(f"finalizer length retry failed: {sanitize_error(str(exc), self.key)}")
            return ""

    def _call_compact_finalizer(self, finalizer_base: str, final_prompt: str) -> str:
        st = self.state
        compact_timeout = _budget_timeout(st.hard_deadline, margin=2.0, min_timeout=15.0, max_timeout=60.0)
        if compact_timeout <= 0.0:
            log("compact finalizer skipped: insufficient remaining budget")
            return ""
        # Compact finalizer fallback: keep the contract + working memory and
        # the original question, dropping long tool history. The larger budget
        # leaves room for reasoning + content on thinking models.
        compact_messages = [
            {
                "role": "system",
                "content": finalizer_base + "\n\n" + st.memory.digest(max_chars=5000, max_tokens=2200),
            },
            {
                "role": "user",
                "content": "Original question:\n" + st.prompt + "\n\n" + final_prompt
                + (
                    "\n\nYour previous final attempt returned empty answer text. "
                    "Output the final answer plainly now; do not plan or explain."
                ),
            },
        ]
        try:
            st.finalization_stats["compact_finalizer_calls"] += 1
            fm2 = self._call_llm(
                "compact_finalizer", compact_messages,
                tools=None, max_tokens=FINALIZER_MAX_TOKENS, timeout=compact_timeout,
                temperature=0.0, retries=0, deadline=st.hard_deadline - 1.2,
            )
            raw_answer = str(fm2.get("content") or "").strip()
            if raw_answer:
                st.answer = clean_final_answer(raw_answer, st.prompt, st.contract)
                st.final_messages = compact_messages
                log(f"compact finalizer chars={len(raw_answer)} cleaned={len(st.answer)} timeout={compact_timeout:.1f}s")
            else:
                st.finalization_stats["empty_finalizer_responses"] += 1
                log(f"compact finalizer empty response: {_finalizer_empty_note(fm2)}")
            return raw_answer
        except Exception as exc:
            log(f"compact finalizer failed: {sanitize_error(str(exc), self.key)}")
            return ""

    def _run_finalizers(self, final_timeout: float) -> str:
        st = self.state
        prev_candidate = ""
        for m in reversed(st.messages):
            if m.get("role") != "assistant":
                continue
            raw_cand = clean_final_answer(str(m.get("content") or ""), st.prompt, st.contract)
            if not raw_cand:
                continue
            max_prev = 400 if st.contract.mode in ("structured", "code") else 160
            if len(raw_cand) <= max_prev:
                prev_candidate = raw_cand
            break
        final_prompt = FINALIZE_PROMPT
        if prev_candidate:
            final_prompt += (
                "\n\nPrior research-phase answer candidate: " + prev_candidate[:1200] +
                "\nIf this candidate is supported by the evidence and satisfies the output contract, "
                "keep its exact wording and concrete qualifiers (including colons/punctuation). "
                "Only fix a listed rejection reason; never replace it with a vaguer shorter answer."
            )
        if st.direct_reasons:
            final_prompt += (
                "\nThe direct answer was rejected by the gate for: " + ", ".join(st.direct_reasons)
                + ". Fix ONLY those reasons while preserving the candidate's exact content and wording."
            )
        final_messages = list(st.messages)
        finalizer_base = FINALIZER_SYSTEM_PROMPT + f"\nCurrent date: {st.today} (UTC+8)."
        # Ensure the last system message carries the latest working memory
        # with a compact finalizer-only system prompt (no playbook catalog).
        final_messages[0] = {
            "role": "system",
            "content": finalizer_base + "\n\n" + st.memory.digest(max_chars=8000, max_tokens=3200),
        }
        final_messages.append({"role": "user", "content": final_prompt})
        st.final_messages = final_messages
        raw_answer, first_finalizer_msg = self._call_first_finalizer(final_messages, final_timeout)
        if not raw_answer and str(first_finalizer_msg.get("finish_reason") or "") == "length":
            raw_answer = self._retry_length_finalizer()
        computed_candidate = ""
        if not raw_answer:
            computed_candidate = extract_research_computed_candidate(
                st.research_tool_outputs, st.prompt, st.contract,
            )
            if computed_candidate:
                log(f"finalizer tool-backed candidate={computed_candidate[:160]!r}")
        if not raw_answer:
            raw_answer = self._call_compact_finalizer(finalizer_base, final_prompt)
        if computed_candidate:
            computed_candidate = _final_gate_rewrite_answer(computed_candidate, st.prompt)
        if computed_candidate:
            if not st.answer:
                cand_gate = self._submit_gate(computed_candidate)
                if cand_gate.get("ok"):
                    st.answer = computed_candidate
                    st.finalization_stats["finalizer_override"] = True
                    log("finalizer_override used tool-backed candidate after empty finalizer")
                else:
                    log(f"finalizer tool-backed candidate rejected: {cand_gate.get('reasons')}")
            elif _answers_conflict(computed_candidate, st.answer):
                # A concrete tool-result value outranks a conflicting
                # compact-finalizer/abstention text.
                cand_gate = self._submit_gate(computed_candidate)
                if cand_gate.get("ok"):
                    log(
                        f"finalizer_override compact={st.answer[:160]!r} "
                        f"candidate={computed_candidate[:160]!r}"
                    )
                    st.answer = computed_candidate
                    st.finalization_stats["finalizer_override"] = True
        return computed_candidate

    def _apply_final_answer_fallbacks(self, computed_candidate: str) -> None:
        st = self.state
        if not st.answer and not computed_candidate:
            computed_candidate = extract_research_computed_candidate(
                st.research_tool_outputs, st.prompt, st.contract,
            )
            if computed_candidate:
                computed_candidate = _final_gate_rewrite_answer(computed_candidate, st.prompt)
            if computed_candidate:
                cand_gate = self._submit_gate(computed_candidate)
                if cand_gate.get("ok"):
                    st.answer = computed_candidate
                    st.finalization_stats["finalizer_override"] = True
                    log("finalizer_override used tool-backed candidate without finalizer")
        if not st.answer:
            st.answer = clean_final_answer(st.last_content or "", st.prompt, st.contract)
        if not st.answer:
            st.answer = submission_fallback_answer(st.prompt, st.contract, [])
        if st.chain_candidate and (
            not st.answer
            or is_abstain_answer(st.answer)
            or _answers_conflict(st.chain_candidate, st.answer)
        ):
            if st.answer and st.answer != st.chain_candidate:
                log(
                    f"chain_candidate_override final={st.answer[:120]!r} "
                    f"chain={st.chain_candidate[:120]!r}"
                )
                st.finalization_stats["chain_candidate_override"] = True
            st.answer = st.chain_candidate
        st.answer = _final_gate_rewrite_answer(st.answer, st.prompt)

    def _finalize(self) -> None:
        st = self.state
        # Final synthesis: reuse a research-phase answer only when the contract
        # gate accepts it; otherwise ask a clean contract-driven finalizer.
        st.messages[0]["content"] = st.base_system_prompt + "\n\n" + st.memory.digest(max_chars=7000, max_tokens=2800)
        st.answer = ""
        st.final_messages = None
        direct_candidate = self._direct_research_candidate()
        st.chain_candidate = extract_direct_chain_path_candidate(st.research_tool_outputs, st.prompt)
        if st.chain_candidate and (
            not direct_candidate
            or is_abstain_answer(direct_candidate)
            or _answers_conflict(st.chain_candidate, direct_candidate)
        ):
            if direct_candidate and direct_candidate != st.chain_candidate:
                log(
                    f"chain_candidate_override direct={direct_candidate[:120]!r} "
                    f"chain={st.chain_candidate[:120]!r}"
                )
                st.finalization_stats["chain_candidate_override"] = True
            direct_candidate = st.chain_candidate
        if direct_candidate:
            direct_candidate = _final_gate_rewrite_answer(direct_candidate, st.prompt)
        self._try_direct_candidate(direct_candidate)
        final_timeout = _budget_timeout(st.hard_deadline, margin=3.0, min_timeout=15.0, max_timeout=60.0)
        computed_candidate = ""
        if not st.answer and final_timeout <= 0.0:
            log(f"finalizer skipped: insufficient remaining budget ({st.hard_deadline - time.time():.1f}s left)")
        if not st.answer and final_timeout > 0.0:
            computed_candidate = self._run_finalizers(final_timeout)
        self._apply_final_answer_fallbacks(computed_candidate)
        self._run_final_gate()

    def _collect_pending_images(self, image_urls: List[str], limit: int = 2) -> int:
        """Download + OCR images that were found in pages but never processed."""
        st = self.state
        processed = 0
        for idx, img_url in enumerate(image_urls[:limit]):
            if st.hard_deadline - time.time() < 22.0:
                break
            fetch_args = {"url": img_url}
            fetch_call = {
                "id": f"auto_img_fetch_{idx}",
                "type": "function",
                "function": {
                    "name": "web_fetch",
                    "arguments": json.dumps(fetch_args, ensure_ascii=False),
                },
            }
            fetch_res: Optional[ToolResult] = None
            try:
                done = execute_tool_calls(st.executor, [fetch_call], deadline=st.hard_deadline - 12.0)
                if not done:
                    continue
                _, fetch_res, _ = done[0]
            except Exception as exc:
                log(f"auto pending image fetch failed: {sanitize_error(str(exc), self.key)}")
                continue
            if fetch_res is None:
                continue
            st.memory.add_tool_result("web_fetch", fetch_args, fetch_res)
            st.trace.add(
                "tool", name="web_fetch", arguments=fetch_args,
                result=(fetch_res.content or "")[:2000],
                end_time=int(time.time() * 1000),
            )
            if not fetch_res.ok:
                continue
            saved_match = re.search(
                r"Saved:\s*(\S+?\.(?:jpg|jpeg|png|webp|gif|bmp|img))",
                fetch_res.content or "", re.I,
            )
            if not saved_match:
                continue
            saved_path = saved_match.group(1)
            py_code = f"import ocr\nprint(ocr.ocr_image({saved_path!r}))"
            py_args = {"code": py_code}
            py_call = {
                "id": f"auto_img_ocr_{idx}",
                "type": "function",
                "function": {
                    "name": "run_python",
                    "arguments": json.dumps(py_args, ensure_ascii=False),
                },
            }
            try:
                py_done = execute_tool_calls(st.executor, [py_call], deadline=st.hard_deadline - 4.0)
                if not py_done:
                    continue
                _, py_res, _ = py_done[0]
            except Exception as exc:
                log(f"auto pending image OCR failed: {sanitize_error(str(exc), self.key)}")
                continue
            st.memory.add_tool_result("run_python", py_args, py_res)
            st.trace.add(
                "tool", name="run_python", arguments=py_args,
                result=(py_res.content or "")[:4000],
                end_time=int(time.time() * 1000),
            )
            processed += 1
        return processed

    def _refresh_final_messages(self, pending_collected: int) -> None:
        st = self.state
        if not pending_collected:
            return
        log(f"collected {pending_collected} pending image(s) for final retry")
        final_sys = (
            FINALIZER_SYSTEM_PROMPT + f"\nCurrent date: {st.today} (UTC+8).\n\n"
            + st.memory.digest(max_chars=8000, max_tokens=3200)
        )
        refreshed = [dict(m) for m in (st.final_messages or [])]
        if refreshed:
            refreshed[0] = {"role": "system", "content": final_sys}
        else:
            refreshed = [
                {"role": "system", "content": final_sys},
                {"role": "user", "content": FINALIZE_PROMPT},
            ]
        st.final_messages = refreshed

    def _attempt_gate_retry(self, reasons: List[str], pending_collected: int,
                            retry_timeout: float, final_gate: Dict[str, Any],
                            preserved_concrete: str) -> Tuple[Dict[str, Any], str]:
        st = self.state
        if pending_collected:
            retry_content = (
                "[New evidence collected: the previously unprocessed image was downloaded and "
                "OCR-analyzed; it is now in the working memory above. Use it to answer every "
                "requested field. If the evidence is still insufficient, state 无法确定 briefly; "
                "do not fabricate a value.] "
            )
        else:
            previous_answer = str(st.answer or "").strip()[:1800]
            specific_hints = ""
            if "strict_output_format_violated" in reasons:
                specific_hints += (
                    " The prompt demands ONLY the bare value: output the value itself on one line "
                    "with no label, no bullet list, no code fence, no newline and no explanation."
                )
            if "truncated_long_answer" in reasons:
                specific_hints += (
                    " Your answer is much shorter than the complete result in the latest tool "
                    "output/workspace file. Print/read the full value (verify print(len(s)) or "
                    "read the whole file) and output the complete content instead of a sliced prefix."
                )
            retry_content = (
                "[Answer rejected by final gate: " + ", ".join(reasons) + "]\n"
                + (f"Previous answer:\n{previous_answer}\n" if previous_answer else "")
                + "Fix ONLY the specific rejection reason above while preserving the original "
                "answer's concrete content, qualifiers and wording; never replace it with a vaguer "
                "or shorter word. Do not narrate a plan. Give the single best-supported answer "
                "from the working memory/evidence that satisfies the output contract and every "
                "requested field; no label/prefix or explanation when minimal output is requested. "
                "Preserve the concrete qualifiers and scope from your previous answer instead of "
                "shortening a detailed category answer into a vague single word. Never replace "
                "a concrete value already computed from tool outputs (in Previous answer) with "
                "无法确定 or Unable to determine; keep that value and fix only the listed reason. "
                "Evidence written in Traditional or Simplified Chinese is equivalent when matching wording. "
                "Only if the evidence contains no support for any value at all may you state 无法确定 briefly; "
                "do not fabricate a value." + specific_hints
            )
        retry_msgs = list(st.final_messages or []) + [{
            "role": "user",
            "content": retry_content,
        }]
        try:
            st.finalization_stats["gate_retry_calls"] += 1
            rm = self._call_llm(
                "gate_retry", retry_msgs,
                tools=None, max_tokens=FINALIZER_MAX_TOKENS, timeout=retry_timeout,
                temperature=0.0, retries=0, deadline=st.hard_deadline - 1.5,
            )
            retry_answer = clean_final_answer(str(rm.get("content") or "").strip(), st.prompt, st.contract)
            retry_answer = _final_gate_rewrite_answer(retry_answer, st.prompt)
            if retry_answer:
                retry_gate = self._submit_gate(retry_answer)
                previous_concrete = bool(st.answer and not is_abstain_answer(st.answer))
                if retry_gate.get("ok") and is_abstain_answer(retry_answer) and previous_concrete:
                    # Never let a retry overwrite an already computed
                    # concrete value with an abstention.
                    preserved_concrete = st.answer
                    log("final gate retry rejected: would replace concrete answer with abstention")
                elif retry_gate.get("ok"):
                    st.answer = retry_answer
                    final_gate = retry_gate
                    st.finalization_stats["gate_retry_accepted"] = True
                    log("final gate retry accepted")
                else:
                    log(f"final gate retry rejected reasons={retry_gate.get('reasons')}")
        except Exception as exc:
            log(f"final gate retry failed: {sanitize_error(str(exc), self.key)}")
        return final_gate, preserved_concrete

    def _apply_unresolved_fallbacks(self, final_gate: Dict[str, Any], reasons: List[str],
                                    preserved_concrete: str) -> Dict[str, Any]:
        st = self.state
        if not final_gate.get("ok"):
            current_reasons = list(final_gate.get("reasons") or [])
            cov_issue_now = coverage_gate_issue(st.prompt, st.research_tool_outputs)
            if "coverage_incomplete" in current_reasons and cov_issue_now:
                incomplete_answer = "无法确定（数据不完整）"
                cov_gate = self._submit_gate(incomplete_answer, fallback_abstain=True)
                if cov_gate.get("ok"):
                    st.answer = incomplete_answer
                    final_gate = cov_gate
                    final_gate["used_fallback"] = True
                    st.finalization_stats["coverage_downgrade"] = True
                    log(f"coverage_downgrade answer={incomplete_answer!r} issue={cov_issue_now!r}")
                else:
                    log(f"coverage_downgrade gate rejected reasons={cov_gate.get('reasons')}")
        if not final_gate.get("ok"):
            alt = clean_final_answer(st.last_content or "", st.prompt, st.contract)
            alt = _final_gate_rewrite_answer(alt, st.prompt)
            if alt and alt != st.answer and not (
                is_abstain_answer(alt) and st.answer and not is_abstain_answer(st.answer)
            ):
                alt_gate = self._submit_gate(alt)
                if alt_gate.get("ok"):
                    st.answer = alt
                    final_gate = alt_gate
                    log("final gate fallback used last content")
        if not final_gate.get("ok") and preserved_concrete:
            log(
                f"final fallback kept concrete answer instead of abstention: "
                f"{preserved_concrete[:160]!r}"
            )
            st.answer = preserved_concrete
            final_gate = dict(final_gate)
            final_gate["ok"] = False
            final_gate["submission_blocked"] = True
            final_gate["used_fallback"] = False
            final_gate["preserved_concrete"] = True
        elif not final_gate.get("ok"):
            fallback = submission_fallback_answer(st.prompt, st.contract, reasons)
            fallback_gate = self._submit_gate(fallback, fallback_abstain=True)
            log(
                f"submission gate unresolved reasons={reasons}; fallback={fallback[:120]!r} "
                f"fallback_ok={fallback_gate.get('ok')}"
            )
            st.answer = fallback
            final_gate = fallback_gate
            final_gate["used_fallback"] = True
            if not fallback_gate.get("ok"):
                final_gate["submission_blocked"] = True
                log(f"submission_blocked reasons={fallback_gate.get('reasons')}")
        return final_gate

    def _finish_gate(self, final_gate: Dict[str, Any]) -> None:
        st = self.state
        model_unavailable = bool(len(st.llm_calls) == 0 and st.model_failures > 0)
        if model_unavailable:
            # Distinguish "model service unavailable/timeout" from an honest
            # "cannot determine": no model response succeeded at all.
            prior_reasons = list(final_gate.get("reasons") or [])
            if "model_unavailable" not in prior_reasons:
                prior_reasons.append("model_unavailable")
            st.answer = "模型服务超时，无法完成推理（model_unavailable）"
            final_gate = {
                "ok": False,
                "reasons": prior_reasons,
                "warnings": list(final_gate.get("warnings") or []),
                "probability": final_gate.get("probability"),
                "evidence_overlap": final_gate.get("evidence_overlap"),
                "honest_uncertain": False,
                "uncertainty_state": "model_unavailable",
                "relevant_evidence_count": int(final_gate.get("relevant_evidence_count") or 0),
                "used_fallback": True,
                "submission_blocked": True,
            }
            log(
                f"model_unavailable: all {st.model_failures} model call(s) failed; "
                f"last_error={st.last_model_error[:240]}"
            )
        gate_report = {
            "ok": bool(final_gate.get("ok")),
            "reasons": list(final_gate.get("reasons") or []),
            "warnings": list(final_gate.get("warnings") or []),
            "probability": final_gate.get("probability"),
            "evidence_overlap": final_gate.get("evidence_overlap"),
            "honest_uncertain": bool(final_gate.get("honest_uncertain")),
            "uncertainty_state": final_gate.get("uncertainty_state") or "unknown",
            "relevant_evidence_count": int(final_gate.get("relevant_evidence_count") or 0),
            "used_fallback": bool(final_gate.get("used_fallback")),
            "submission_blocked": bool(final_gate.get("submission_blocked")),
            "model_unavailable": bool(model_unavailable),
            "model_failure_count": int(st.model_failures),
            "last_model_error": st.last_model_error[:300],
            "finalizer_override": bool(st.finalization_stats.get("finalizer_override")),
        }
        st.gate_report = gate_report
        st.memory.add_candidate(
            st.answer[:100], "selected" if gate_report["ok"] else "unverified",
            gate_report["uncertainty_state"],
        )
        log(
            f"final_gate ok={gate_report['ok']} reasons={gate_report['reasons']} "
            f"warnings={gate_report['warnings']} "
            f"overlap={gate_report['evidence_overlap']} state={gate_report['uncertainty_state']} "
            f"relevant={gate_report['relevant_evidence_count']}/{st.memory.evidence_count()} "
            f"blocked={gate_report['submission_blocked']}"
        )
        st.trace.add("assistant", content=st.answer[:16000])
        log(f"answer={st.answer[:400]!r}")

    def _run_final_gate(self) -> None:
        st = self.state
        final_gate = self._submit_gate(st.answer)
        if final_gate.get("warnings"):
            log(f"final gate soft warnings={final_gate.get('warnings')}")
        if not final_gate.get("ok"):
            reasons = list(final_gate.get("reasons") or [])
            retryable = {
                "refusal_or_no_answer", "placeholder_not_answer",
                "process_text_not_final", "multi_field_incomplete",
                "multi_field_duplicate",
                "numeric_only_violated", "invalid_json",
                "json_schema_type_mismatch", "json_schema_missing_keys",
                "too_long_for_contract",
                "strict_output_format_violated", "truncated_long_answer",
            }
            pending_collected = 0
            preserved_concrete = ""
            pending_images = st.memory.pending_image_urls() if reasons else []
            if pending_images and st.hard_deadline - time.time() > 24.0:
                pending_collected = self._collect_pending_images(pending_images)
                self._refresh_final_messages(pending_collected)
            honest_states = {"refusal_or_no_answer", "placeholder_not_answer"}
            if (
                reasons
                and set(reasons).issubset(honest_states)
                and not pending_collected
                and not st.memory.pending_image_urls()
                and st.hard_deadline - time.time() > 6.0
            ):
                alt_gate = self._submit_gate(st.answer, fallback_abstain=True)
                if alt_gate.get("ok"):
                    final_gate = alt_gate
                    log("honest uncertainty accepted without gate retry (no unprocessed image evidence)")
            retry_timeout = _budget_timeout(st.hard_deadline, margin=2.0, min_timeout=15.0, max_timeout=60.0)
            if any(r in retryable for r in reasons) and st.final_messages is not None and retry_timeout <= 0.0:
                log("final gate retry skipped: insufficient remaining budget")
            if (
                any(r in retryable for r in reasons)
                and st.final_messages is not None
                and retry_timeout > 0.0
            ):
                final_gate, preserved_concrete = self._attempt_gate_retry(
                    reasons, pending_collected, retry_timeout, final_gate, preserved_concrete,
                )
            final_gate = self._apply_unresolved_fallbacks(final_gate, reasons, preserved_concrete)
        self._finish_gate(final_gate)

    # ------------------------------------------------------------------
    # Debug copy / outputs
    # ------------------------------------------------------------------
    def _copy_debug_artifacts(self) -> None:
        st = self.state
        debug_dir = os.environ.get("HB_AGENT_DEBUG_DIR")
        if not debug_dir:
            return
        try:
            dbg = Path(debug_dir)
            dbg.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%H%M%S") + "_" + hashlib.sha1((st.prompt + str(time.time())).encode("utf-8", "replace")).hexdigest()[:6]
            (dbg / f"trace_{stamp}.jsonl").write_text(st.trace_path.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
            if st.decision_path.is_file():
                (dbg / f"decision_{stamp}.jsonl").write_text(st.decision_path.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
            (dbg / f"summary_{stamp}.json").write_text(json.dumps({
                "prompt": st.prompt, "answer": st.answer, "contract": st.contract.to_dict(),
                "task_score": st.task_score, "evidence_count": st.memory.evidence_count(),
                "relevant_evidence_count": st.gate_report.get("relevant_evidence_count"),
                "evidence_report": st.memory.evidence_report(),
                "field_coverage": st.memory.field_evidence_coverage(),
                "candidates": st.memory.candidates, "notes": st.memory.notes,
                "tool_failures": st.memory.tool_failures[-8:],
                "llm_calls": st.llm_calls,
                "llm_summary": {
                    "calls": len(st.llm_calls),
                    "model_call_failures": st.model_failures,
                    "model_unavailable": bool(st.gate_report.get("model_unavailable")),
                    "by_phase": {
                        phase: sum(1 for c in st.llm_calls if c.get("phase") == phase)
                        for phase in dict.fromkeys(str(c.get("phase")) for c in st.llm_calls)
                    },
                    "empty_content_calls": sum(1 for c in st.llm_calls if c.get("empty_content")),
                    "elapsed_ms": sum(int(c.get("elapsed_ms") or 0) for c in st.llm_calls),
                    "prompt_tokens_est": sum(int(c.get("prompt_tokens_est") or 0) for c in st.llm_calls),
                    "provider_prompt_tokens": sum(int(c.get("prompt_tokens") or 0) for c in st.llm_calls),
                    "provider_completion_tokens": sum(int(c.get("completion_tokens") or 0) for c in st.llm_calls),
                },
                "finalization": st.finalization_stats,
                "finalizer_override": bool(st.finalization_stats.get("finalizer_override")),
                "gate": st.gate_report, "trace": str(st.trace_path), "decision_trace": str(st.decision_path),
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            log(f"debug copy failed: {type(exc).__name__}: {exc}")

    def _collect_outputs(self) -> List[Dict[str, str]]:
        st = self.state
        outputs: List[Dict[str, str]] = []
        for rel in st.executor.written_files[:12]:
            target = (st.root / rel).resolve()
            try:
                if target.is_file():
                    text = target.read_text(encoding="utf-8", errors="replace")
                    content = text[:8000] + ("\n...[truncated]" if len(text) > 8000 else "")
                    outputs.append({"path": rel, "content": content or "empty file"})
            except Exception:
                continue
        return outputs


def run_agent(base_url: str, key: str, prompt: str) -> Tuple[str, List[Dict[str, str]], Path, Dict[str, Any]]:
    loop = AgentLoop(base_url, key, prompt)
    loop.prepare()
    return loop.run()
