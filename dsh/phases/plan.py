"""Phase mixin PlanPhaseMixin (T16 pure refactor from dsh.loop)."""
from __future__ import annotations

import json
import time
from typing import List

from ..agent_contract import (
    contract_needs_model,
    parse_model_contract_response,
    validate_answer,
)

from ..decision import (
    _extend_round_caps_after_evidence,
)
from ..model import (
    record_llm_call,
    sanitize_error,
)
from ..prompts import (
    CONTRACT_PROMPT,
    PLANNER_PROMPT,
)
from ..plan_verify import (
    apply_plan_numeric_guardrail,
    format_plan_block,
    parse_plan_response,
    plan_enabled,
)


def log(msg: str) -> None:
    """Resolve through dsh.loop so existing patch points keep working."""
    from .. import loop as _loop
    _loop.log(msg)


def call_model(*args, **kwargs):
    """Resolve through dsh.loop so existing patch points keep working."""
    from .. import loop as _loop
    return _loop.call_model(*args, **kwargs)


class PlanPhaseMixin:
    """Phase methods extracted unchanged from AgentLoop."""

    def _resolve_output_contract(self) -> None:
        """Use the deterministic fallback unless the contract is ambiguous.

        A successful CONTRACT_PROMPT turn adds a full model round-trip, so
        unambiguous tasks skip it and keep ``derive_output_contract``.  Only
        low-confidence fallback contracts (format/JSON/multi-field ambiguity
        signals or conflicting fields) ask the model, with a strict <=10s cap.
        An invalid model reply is reused as the first research reply.
        """
        st = self.state
        if st.contract_resolved:
            return
        st.contract_resolved = True
        needs_model, signals = contract_needs_model(st.prompt, st.contract)
        if not needs_model:
            st.contract_source = "fallback"
            log("output_contract_source=fallback reason=high_confidence")
            return
        now = time.time()
        if st.hard_deadline - now < 60.0:
            st.contract_source = "fallback"
            st.contract_skipped = "budget"
            log(
                "output_contract_source=fallback reason=budget "
                f"contract_skipped=budget remaining={st.hard_deadline - now:.1f}s signals={signals}"
            )
            return
        remaining = max(1.0, min(
            25.0,
            (st.soft_deadline + 12.0) - now,
            st.hard_deadline - now - 2.0,
        ))
        max_tokens = 256
        request_messages = [
            {"role": "system", "content": CONTRACT_PROMPT},
            {"role": "user", "content": st.prompt[:8000]},
        ]
        t0 = time.time()
        try:
            msg = call_model(
                self.base_url, self.key, st.model, list(request_messages),
                tools=st.tools_for_task, tool_choice="none",
                max_tokens=max_tokens, timeout=remaining, temperature=0.0,
                retries=0,
                deadline=min(st.hard_deadline - 2.0, t0 + 25.0),
            )
        except Exception as exc:
            st.contract_source = "fallback"
            log(
                "contract model call failed; using fallback contract: "
                + sanitize_error(f"{type(exc).__name__}: {exc}", st.key)
            )
            return
        elapsed_ms = int((time.time() - t0) * 1000)
        contract, errors = parse_model_contract_response(str(msg.get("content") or ""), st.prompt)
        if contract is not None:
            st.contract = contract
            st.contract_source = "model"
            st.memory.contract = contract
            st.messages[0]["content"] = (
                st.base_system_prompt + "\n\n" + st.memory.digest(max_tokens=1300)
            )
            rec = record_llm_call(st.llm_calls, "contract", request_messages, msg, elapsed_ms, max_tokens)
            rec["model"] = st.model
            log(
                f"output_contract_source=model signals={signals} "
                f"contract={json.dumps(contract.to_dict(), ensure_ascii=False)}"
            )
            return
        st.contract_source = "fallback"
        st.pending_first_msg = msg
        st.pending_first_meta = {
            "request_messages": request_messages,
            "elapsed_ms": elapsed_ms,
            "max_tokens": max_tokens,
        }
        log(
            f"contract model response rejected ({','.join(errors)}); "
            f"signals={signals}; using fallback contract and reusing response as first research reply"
        )


    def _system_with_plan(self, content: str) -> str:
        st = self.state
        block = st.plan_block
        if not block:
            return content
        if content.rstrip().endswith(block):
            return content
        return content.rstrip() + "\n\n" + block


    def _maybe_build_plan(self) -> None:
        """T1: build a compact task plan before research (HB_PLAN)."""
        st = self.state
        label = str(st.task_score.get("label") or "simple")
        if not plan_enabled(label):
            st.plan = None
            st.plan_source = "disabled"
            st.plan_block = ""
            st.trace.add("plan", source="disabled", tier=label)
            return
        now = time.time()
        remaining = st.hard_deadline - now - 1.5
        if remaining <= 2.0:
            st.plan = None
            st.plan_source = "fallback"
            st.trace.add("plan", source="fallback", error="insufficient_budget", tier=label)
            return
        request_messages = [
            {"role": "system", "content": PLANNER_PROMPT},
            {"role": "user", "content": st.prompt[:6000]},
        ]
        timeout = max(1.0, min(25.0, remaining))
        try:
            msg = self._call_llm(
                "plan", request_messages,
                tools=None, tool_choice="none",
                max_tokens=512, timeout=timeout, temperature=0.0,
                retries=0, deadline=min(st.hard_deadline - 1.5, now + 25.0),
            )
        except Exception as exc:
            st.plan = None
            st.plan_source = "fallback"
            st.plan_block = ""
            log(f"planner failed; continuing without plan: {sanitize_error(str(exc), self.key)}")
            st.trace.add("plan", source="fallback", error="model_error", tier=label)
            return
        parsed = parse_plan_response(str(msg.get("content") or ""))
        if parsed:
            parsed, guardrail_dropped = apply_plan_numeric_guardrail(parsed)
        else:
            guardrail_dropped = []
        if not parsed:
            st.plan = None
            st.plan_source = "fallback"
            st.plan_block = ""
            err = "numeric_guardrail" if guardrail_dropped else "invalid_json"
            log(
                "planner rejected after numeric guardrail; continuing without plan"
                if guardrail_dropped else
                "planner returned invalid JSON; continuing without plan"
            )
            st.trace.add("plan", source="fallback", error=err, tier=label,
                         guardrail_dropped=guardrail_dropped[:12])
            return
        st.plan = parsed
        st.plan_source = "model"
        st.plan_block = format_plan_block(parsed)
        if st.messages:
            st.messages[0]["content"] = self._system_with_plan(st.messages[0]["content"])
        trace_payload = {"source": "model", "plan": parsed, "block": st.plan_block, "tier": label}
        if guardrail_dropped:
            trace_payload["guardrail_dropped"] = guardrail_dropped[:12]
            log(
                "planner numeric guardrail dropped "
                f"{len(guardrail_dropped)} item(s) before injection"
            )
        st.trace.add("plan", **trace_payload)
        log(f"task_plan_source=model fields={parsed.get('fields')} block_chars={len(st.plan_block)}")


    def _candidate_warnings(self, candidate: str) -> List[str]:
        st = self.state
        try:
            res = validate_answer(
                candidate,
                st.contract,
                evidence_count=st.memory.evidence_count(),
                tool_round_done=st.tool_round_done,
                needs_tool=st.needs_tool_round,
                allow_uncertain=False,
                prompt_for_contract=st.prompt,
            )
            return list(res.get("warnings") or [])
        except Exception:
            return []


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
