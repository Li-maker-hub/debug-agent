"""Phase mixin VerifyPhaseMixin (T16 pure refactor from dsh.loop)."""
from __future__ import annotations

import time
from typing import Any, Dict

from ..agent_contract import (
    validate_answer,
)

from ..config import settings
from ..model import (
    _budget_timeout,
    sanitize_error,
)
from ..prompts import (
    VERIFIER_PROMPT,
)
from ..plan_verify import (
    apply_verify_guard,
    build_revision_plan,
    max_reflection_attempts,
    parse_verify_response,
    reflection_enabled,
    verifier_revise_guard_enabled,
    verify_trigger_reason,
)

def log(msg: str) -> None:
    """Resolve through dsh.loop so existing patch points keep working."""
    from .. import loop as _loop
    _loop.log(msg)


class VerifyPhaseMixin:
    """Phase methods extracted unchanged from AgentLoop."""

    def _verify_candidate(self, candidate: str, trigger: str, apply_to_state: bool = True) -> Dict[str, Any]:
        """T2: tool-less verify phase; returns report and optionally replaces st.answer."""
        st = self.state
        report: Dict[str, Any] = {
            "triggered": True,
            "trigger": trigger,
            "verdict": "error",
            "issues": [],
            "corrected_used": False,
        }
        now = time.time()
        if st.hard_deadline - now < 8.0:
            report["verdict"] = "skipped_budget"
            st.verify_report = report
            st.trace.add("verify", **report)
            log("verify phase skipped: remaining wall budget < 8s")
            return report
        timeout = min(15.0, max(1.0, st.hard_deadline - now - 1.5))
        digest = st.memory.digest(max_chars=6000, max_tokens=2200)
        request_messages = [
            {"role": "system", "content": VERIFIER_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Task:\n{st.prompt[:6000]}\n\n"
                    f"Evidence digest:\n{digest}\n\n"
                    f"Candidate answer:\n{str(candidate or '')[:4000]}"
                ),
            },
        ]
        parsed = None
        attempts = 0
        report["attempts"] = 0
        for attempt_idx in range(2):
            if attempt_idx == 1:
                remaining = st.hard_deadline - time.time()
                if remaining < 8.0:
                    break
                timeout = min(15.0, max(1.0, remaining - 1.5))
            attempts += 1
            report["attempts"] = attempts
            try:
                msg = self._call_llm(
                    "verify", request_messages,
                    tools=None, tool_choice="none",
                    # Same prompt retry; widen completion budget only on retry
                    # so reasoning-heavy verifications do not return empty raw.
                    max_tokens=1024 if attempt_idx == 0 else 2048,
                    timeout=timeout, temperature=0.0,
                    retries=0, deadline=min(st.hard_deadline - 1.5, time.time() + 15.0),
                )
            except Exception as exc:
                report["verdict"] = "error"
                report["error"] = sanitize_error(str(exc), self.key)[:200]
                st.verify_report = report
                st.trace.add("verify", **report)
                log(f"verify phase failed; keeping candidate: {report['error']}")
                return report
            raw_content = str(msg.get("content") or "")
            parsed = parse_verify_response(raw_content)
            if parsed:
                break
            log(f"verify phase returned invalid JSON (attempt {attempt_idx + 1}); "
                + ("retrying once" if attempt_idx == 0 else "keeping candidate"))
        if not parsed:
            report["verdict"] = "invalid"
            st.verify_report = report
            st.trace.add("verify", **report)
            return report
        report["verdict"] = parsed["verdict"]
        report["raw_verdict"] = parsed["verdict"]
        report["issues"] = list(parsed.get("issues") or [])
        corrected = parsed.get("corrected")
        corrected_used = False
        if parsed["verdict"] == "revise" and corrected:
            check = validate_answer(
                corrected,
                st.contract,
                evidence_count=st.memory.evidence_count(),
                tool_round_done=st.tool_round_done,
                needs_tool=st.needs_tool_round,
                allow_uncertain=False,
                prompt_for_contract=st.prompt,
            )
            if check.get("ok"):
                corrected_text = corrected.strip()
                corrected_used = True
                report["corrected_used"] = True
                report["corrected_answer"] = corrected_text
                if apply_to_state:
                    st.answer = corrected_text
                    st.finalizer_payload = {}
                log(f"verify phase applied corrected answer: {corrected_text[:160]!r}")
            else:
                report["corrected_rejected"] = list(check.get("reasons") or [])
                log(f"verify corrected answer rejected: {report['corrected_rejected']}")
        guard = apply_verify_guard(
            parsed["verdict"],
            report["issues"],
            corrected_used,
        )
        report["verdict"] = guard["verdict"]
        report["issues"] = guard["issues"]
        if guard.get("warnings"):
            report["warnings"] = guard["warnings"]
        if guard.get("downgraded"):
            report["verifier_downgraded"] = True
            log("verify revise downgraded to pass: insufficient evidence/no direct contradiction")
        elif parsed["verdict"] == "revise" and not corrected_used:
            report["reflection_skipped"] = True
            log("verify revise without corrected answer: candidate kept; reflection skipped")
        st.verify_report = report
        st.trace.add("verify", **report)
        return report


    def _run_verify_phase(self) -> None:
        st = self.state
        label = str(st.task_score.get("label") or "simple")
        warnings = self._candidate_warnings(st.answer)
        had_retry = bool(st.finalization_stats.get("gate_retry_calls") or st.reflection_attempts)
        trigger = verify_trigger_reason(label, warnings, had_retry)
        if not trigger:
            st.verify_report = {
                "triggered": False,
                "trigger": "none",
                "verdict": "skipped",
                "issues": [],
                "corrected_used": False,
                "candidate_warnings": warnings,
            }
            return
        self._verify_candidate(st.answer, trigger)
        report = st.verify_report or {}
        if (
            report.get("verdict") == "revise"
            and not report.get("corrected_used")
        ):
            if reflection_enabled() and not verifier_revise_guard_enabled():
                self._reflection_after_verify()
            else:
                warnings = list(report.get("warnings") or [])
                note = "revise_without_corrected: candidate kept; reflection skipped"
                if note not in warnings:
                    warnings.append(note)
                report["warnings"] = warnings
                report["reflection_skipped"] = True
                st.verify_report = report


    def _reflection_after_verify(self) -> None:
        """T5: when verifier asks for revision without a safe correction, re-answer."""
        st = self.state
        if st.final_messages is None:
            return
        issues = list(st.verify_report.get("issues") or [])
        max_total = max_reflection_attempts()
        attempt = 0
        while len(st.reflection_attempts) < max_total:
            remaining = st.hard_deadline - time.time() - 2.0
            if remaining <= 4.0:
                break
            attempt += 1
            plan = build_revision_plan("verify", ["verifier_revise"], issues, attempt)
            retry_content = (
                "[REVISION PLAN — verifier requested changes]\n"
                + "\n".join(f"{i}. {step}" for i, step in enumerate(plan, 1))
                + f"\nPrevious answer:\n{str(st.answer or '').strip()[:1800]}\n"
                + "Follow the revision plan above and return a fresh single final answer as the "
                "required JSON object with answer/evidence_ids/unsupported_fields. Never replace "
                "a concrete value already computed from tool outputs with 无法确定."
            )
            messages = list(st.final_messages or []) + [{"role": "user", "content": retry_content}]
            timeout = _budget_timeout(st.hard_deadline, margin=2.0, min_timeout=10.0, max_timeout=45.0)
            if timeout <= 0.0:
                break
            entry: Dict[str, Any] = {
                "stage": "verify",
                "attempt": attempt,
                "reasons": ["verifier_revise"],
                "plan": plan,
                "accepted": False,
            }
            try:
                st.finalization_stats["reflection_calls"] = int(
                    st.finalization_stats.get("reflection_calls") or 0
                ) + 1
                msg = self._call_llm(
                    "verify_reflection", messages,
                    tools=None, max_tokens=settings.finalizer_max_tokens, timeout=timeout,
                    temperature=0.0, retries=0, deadline=st.hard_deadline - 1.5,
                )
                raw = str(msg.get("content") or "").strip()
                new_answer, new_payload = self._parse_finalizer_answer(raw)
                new_answer = new_answer.strip()
                entry["candidate_preview"] = new_answer[:160]
                if new_answer:
                    check = validate_answer(
                        new_answer,
                        st.contract,
                        evidence_count=st.memory.evidence_count(),
                        tool_round_done=st.tool_round_done,
                        needs_tool=st.needs_tool_round,
                        allow_uncertain=False,
                        prompt_for_contract=st.prompt,
                    )
                    if check.get("ok"):
                        st.answer = new_answer
                        st.finalizer_payload = new_payload
                        entry["accepted"] = True
                        st.reflection_attempts.append(entry)
                        st.trace.add(
                            "reflection",
                            **{k: v for k, v in entry.items() if k != "plan"},
                        )
                        log(f"verify reflection accepted: {new_answer[:160]!r}")
                        break
                    entry["rejected_reasons"] = list(check.get("reasons") or [])
            except Exception as exc:
                entry["error"] = sanitize_error(str(exc), self.key)[:200]
            st.reflection_attempts.append(entry)
            st.trace.add("reflection", **{k: v for k, v in entry.items() if k != "plan"})
        st.trace.add("reflection_history", stage="verify", attempts=len(st.reflection_attempts))
