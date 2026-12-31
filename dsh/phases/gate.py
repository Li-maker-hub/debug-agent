"""Phase mixin GatePhaseMixin (T16 pure refactor from dsh.loop)."""
from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple


from ..agent_contract import validate_answer
from ..answer import (
    clean_final_answer,
    coverage_gate_issue,
    is_abstain_answer,
    is_refusal_candidate,
    submission_fallback_answer,
)
from ..config import settings
from ..model import (
    _budget_timeout,
    sanitize_error,
)
from ..plan_verify import (
    build_revision_plan,
    max_reflection_attempts,
    refusal_rescue_enabled,
    reflection_enabled,
    verify_trigger_reason,
)
from ..prompts import REFUSAL_RESCUE_PROMPT

def log(msg: str) -> None:
    """Resolve through dsh.loop so existing patch points keep working."""
    from .. import loop as _loop
    _loop.log(msg)


_FILE_SIZE_ITEM_RE = re.compile(r"\S+\s*\(\s*\d+\s*bytes?\s*\)", re.I)
_CONCRETE_VALUE_RE = re.compile(
    r"(?:flag\{[^}]+\}|[\"'][^\"'\n]{2,80}[\"']|\d+(?:\.\d+)?|[A-Za-z0-9]{5,}|[=:：]\s*\S{2,})",
    re.I,
)
_PLAIN_PATH_LINE_RE = re.compile(r"[\w./\\-]+\.[\w.\-]+")


def _has_actionable_rescue_evidence(memory: Any) -> bool:
    """True only when memory holds non-listing evidence with extractable values.

    Prevents bare `list_files` directory listings from triggering a tool-less
    rescue that then hallucinates a flag/code from filenames.
    """
    items = getattr(memory, "evidence", None) or []
    for item in items:
        if not isinstance(item, dict):
            continue
        tool = str(item.get("tool") or "").strip().lower()
        if tool == "list_files":
            continue
        raw_text = str(item.get("text") or item.get("quote") or "")
        cleaned = _FILE_SIZE_ITEM_RE.sub(" ", raw_text).strip()
        if not cleaned:
            continue
        lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
        if lines and all(_PLAIN_PATH_LINE_RE.fullmatch(ln) for ln in lines):
            continue
        if _CONCRETE_VALUE_RE.search(cleaned):
            return True
    return False


_FILE_META_ANSWER_RE = re.compile(
    r"(?:目录下|当前目录|工作目录|文件夹|downloads/|镜像文件|文件列表|个文件\s*[：:])",
    re.I,
)


def _is_file_inventory_meta_answer(text: str) -> bool:
    """Detect 'there are two .img files in downloads/' non-answers.

    Observed online when a refusal rescue turned a crypto-task abstention into a
    description of leftover workspace files. Never accept it as the answer unless
    the task itself explicitly asks for a file listing.
    """
    return bool(_FILE_META_ANSWER_RE.search(str(text or "")))


class GatePhaseMixin:
    """Phase methods extracted unchanged from AgentLoop."""

    def _recent_llm_avg_s(self, default: float = 5.0) -> float:
        """Mean wall seconds of the last few measured model calls."""
        vals = [
            float(c.get("elapsed_ms") or 0) / 1000.0
            for c in (self.state.llm_calls or [])[-4:]
            if float(c.get("elapsed_ms") or 0) > 0
        ]
        return (sum(vals) / len(vals)) if vals else float(default)

    def _run_refusal_rescue(self) -> None:
        """P0-2: rescue an abstaining candidate when evidence exists.

        Runs after finalize/verify and before the final gate. A single tool-less
        call is allowed to replace a pure abstention with an evidence-backed
        answer. Any failure keeps the original candidate.
        """
        st = self.state
        report: Dict[str, Any] = {
            "triggered": False,
            "accepted": False,
            "rescued_answer": "",
            "reason": "not_refusal",
        }

        def _record() -> None:
            st.gate_report["refusal_rescue"] = dict(report)
            st.trace.add("refusal_rescue", **report)

        if not refusal_rescue_enabled():
            report["reason"] = "disabled"
            _record()
            return
        if not is_refusal_candidate(st.answer):
            report["reason"] = "not_refusal"
            _record()
            return
        if st.memory is None or st.memory.evidence_count() <= 0:
            report["reason"] = "no_evidence"
            _record()
            return
        if not _has_actionable_rescue_evidence(st.memory):
            report["reason"] = "no_actionable_evidence"
            log("refusal rescue skipped: only file listings / non-value evidence in memory")
            _record()
            return

        report["triggered"] = True
        remaining = st.hard_deadline - time.time()
        if remaining < max(8.0, self._recent_llm_avg_s() + 6.0):
            report["reason"] = "skipped_budget"
            log("refusal rescue skipped: insufficient remaining budget")
            _record()
            return
        timeout = min(20.0, max(1.0, remaining - 1.5))
        issues = list((st.verify_report or {}).get("issues") or [])
        plan = build_revision_plan(
            "refusal", ["candidate_abstained_with_evidence"], issues, 1,
        )
        digest = st.memory.digest(max_chars=4500, max_tokens=1800)
        request_messages = [
            {"role": "system", "content": REFUSAL_RESCUE_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Task:\n{st.prompt[:3500]}\n\n"
                    "Revision plan:\n" + "\n".join(plan) + "\n\n"
                    f"Evidence digest:\n{digest}\n\n"
                    f"Original abstaining candidate:\n{str(st.answer or '')[:200]}"
                ),
            },
        ]
        try:
            msg = self._call_llm(
                "refusal_rescue", request_messages,
                tools=None, tool_choice="none",
                max_tokens=2048, timeout=timeout, temperature=0.0,
                retries=0, disable_thinking=True,
                deadline=min(st.hard_deadline - 1.5, time.time() + 20.0),
            )
        except Exception as exc:
            report["reason"] = "model_error"
            log(f"refusal rescue model call failed: {sanitize_error(str(exc), self.key)[:200]}")
            _record()
            return

        raw = str(msg.get("content") or "").strip()
        fence = re.fullmatch(r"```(?:json)?\s*\n?(.*?)\n?```", raw, re.S | re.I)
        if fence:
            raw = fence.group(1).strip()
        try:
            payload = json.loads(raw)
        except Exception:
            payload = None
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("answer"), str)
            or not isinstance(payload.get("evidence_ids"), list)
            or any(not isinstance(x, str) for x in payload.get("evidence_ids") or [])
        ):
            report["reason"] = "invalid_json"
            _record()
            return

        cleaned = clean_final_answer(payload["answer"], st.prompt, st.contract).strip()
        if not cleaned or is_refusal_candidate(cleaned):
            report["reason"] = "still_refusal"
            _record()
            return
        if _is_file_inventory_meta_answer(cleaned) and not re.search(
            r"列出.*文件|有哪些文件|文件列表|list\s+(?:the\s+)?files|which\s+files", st.prompt, re.I
        ):
            report["reason"] = "meta_description_not_answer"
            _record()
            return

        valid_ids = [str(item.get("id") or "") for item in st.memory.evidence_report()]
        valid_set = {x for x in valid_ids if x}
        accepted_ids: List[str] = []
        for token in payload.get("evidence_ids") or []:
            tkn = str(token or "").strip()
            if tkn.isdigit():
                tkn = f"E{tkn}"
            elif tkn.upper().startswith("E") and tkn[1:].isdigit():
                tkn = tkn.upper()
            if tkn in valid_set and tkn not in accepted_ids:
                accepted_ids.append(tkn)
        if not accepted_ids:
            report["reason"] = "no_valid_evidence_ids"
            _record()
            return

        check = validate_answer(
            cleaned,
            st.contract,
            evidence_count=st.memory.evidence_count(),
            tool_round_done=st.tool_round_done,
            needs_tool=st.needs_tool_round,
            allow_uncertain=False,
            prompt_for_contract=st.prompt,
        )
        if not check.get("ok"):
            reasons = [str(x) for x in (check.get("reasons") or [])[:4]]
            report["reason"] = "validation_failed" + (":" + ",".join(reasons) if reasons else "")
            _record()
            return

        st.answer = cleaned
        st.finalizer_payload = {"inline_evidence_ids": accepted_ids[:5]}
        report.update({
            "accepted": True,
            "rescued_answer": cleaned,
            "reason": "accepted",
        })
        log(f"refusal rescue accepted answer: {cleaned[:160]!r}")
        _record()

    def _attempt_gate_retry(self, reasons: List[str], pending_collected: int,
                            retry_timeout: float, final_gate: Dict[str, Any],
                            preserved_concrete: str,
                            revision_plan: Optional[List[str]] = None,
                            attempt: int = 1) -> Tuple[Dict[str, Any], str, Dict[str, Any]]:
        st = self.state
        info: Dict[str, Any] = {
            "stage": "gate",
            "attempt": attempt,
            "reasons": list(reasons),
            "plan": list(revision_plan or []),
            "accepted": False,
        }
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
            plan_prefix = ""
            if revision_plan:
                plan_prefix = (
                    "[REVISION PLAN — gate rejection, attempt " + str(attempt) + "]\n"
                    + "\n".join(f"{i}. {step}" for i, step in enumerate(revision_plan, 1))
                    + "\n"
                )
            retry_content = (
                plan_prefix
                + "[Answer rejected by final gate: " + ", ".join(reasons) + "]\n"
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
                "do not fabricate a value. Keep the required JSON object shape with answer/evidence_ids/"
                "unsupported_fields." + specific_hints
            )
        retry_msgs = list(st.final_messages or []) + [{
            "role": "user",
            "content": retry_content,
        }]
        try:
            st.finalization_stats["gate_retry_calls"] += 1
            if revision_plan:
                st.finalization_stats["reflection_calls"] = int(
                    st.finalization_stats.get("reflection_calls") or 0
                ) + 1
            rm = self._call_llm(
                "gate_retry", retry_msgs,
                tools=None, max_tokens=settings.finalizer_max_tokens, timeout=retry_timeout,
                temperature=0.0, retries=0, disable_thinking=True,
                deadline=st.hard_deadline - 1.5,
            )
            retry_raw = str(rm.get("content") or "").strip()
            retry_answer, retry_payload = self._parse_finalizer_answer(retry_raw)
            retry_answer = retry_answer.strip()
            info["candidate_preview"] = retry_answer[:160]
            if retry_answer:
                label = str(st.task_score.get("label") or "simple")
                warnings = self._candidate_warnings(retry_answer)
                # Do not trigger a verifier call merely because we already did a
                # gate retry (that nested call almost always downgrades to pass on
                # format-only rejections and burns a full model round-trip).
                trigger = verify_trigger_reason(label, warnings, False)
                verify_budget_ok = (
                    st.hard_deadline - time.time()
                    >= max(20.0, self._recent_llm_avg_s() * 2.0 + 8.0)
                )
                if trigger and verify_budget_ok:
                    vrep = self._verify_candidate(retry_answer, trigger, apply_to_state=False)
                    if vrep.get("corrected_used") and vrep.get("corrected_answer"):
                        retry_answer = str(vrep["corrected_answer"])
                        retry_payload = {}
                        info["verify_corrected"] = True
                retry_gate = self._submit_gate(retry_answer, payload=retry_payload)
                previous_concrete = bool(st.answer and not is_abstain_answer(st.answer))
                if retry_gate.get("ok") and is_abstain_answer(retry_answer) and previous_concrete:
                    # Never let a retry overwrite an already computed
                    # concrete value with an abstention.
                    preserved_concrete = st.answer
                    self._record_rejected_candidate(
                        retry_answer, ["abstention_would_replace_concrete"], "gate_retry",
                    )
                    info["rejected_reasons"] = ["abstention_would_replace_concrete"]
                    log("final gate retry rejected: would replace concrete answer with abstention")
                elif is_abstain_answer(retry_answer) and previous_concrete:
                    preserved_concrete = st.answer
                    self._record_rejected_candidate(
                        retry_answer, ["abstention_would_replace_concrete"], "gate_retry",
                    )
                    info["rejected_reasons"] = ["abstention_would_replace_concrete"]
                    log("final gate retry rejected: would replace concrete answer with abstention")
                elif retry_gate.get("ok"):
                    st.answer = str(retry_gate.get("_submitted_candidate") or retry_answer)
                    st.finalizer_payload = retry_payload
                    final_gate = retry_gate
                    st.finalization_stats["gate_retry_accepted"] = True
                    info["accepted"] = True
                    log("final gate retry accepted")
                else:
                    info["rejected_reasons"] = list(retry_gate.get("reasons") or [])
                    self._record_rejected_candidate(
                        retry_answer, retry_gate.get("reasons") or [], "gate_retry",
                    )
                    log(f"final gate retry rejected reasons={retry_gate.get('reasons')}")
        except Exception as exc:
            info["error"] = sanitize_error(str(exc), self.key)[:200]
            log(f"final gate retry failed: {sanitize_error(str(exc), self.key)}")
        return final_gate, preserved_concrete, info


    def _apply_unresolved_fallbacks(self, final_gate: Dict[str, Any], reasons: List[str],
                                    preserved_concrete: str) -> Dict[str, Any]:
        st = self.state
        init_reasons = list(final_gate.get("reasons") or [])
        hard_contract_reasons = {
            "empty", "malformed_or_tool_error", "placeholder_not_answer",
            "refusal_or_no_answer", "process_text_not_final", "too_long_for_contract",
            "numeric_only_violated", "invalid_json", "json_schema_type_mismatch",
            "json_schema_missing_keys", "multi_field_incomplete", "multi_field_duplicate",
            "strict_output_format_violated", "truncated_long_answer", "answer_is_tool_error",
            "finalizer_empty_answer", "finalizer_answer_not_string",
            "finalizer_invalid_json", "finalizer_schema_missing_keys",
        }
        if (
            not final_gate.get("ok")
            and st.answer
            and not is_abstain_answer(st.answer)
            and init_reasons
            and not (set(init_reasons) & hard_contract_reasons)
        ):
            # Non-format/evidence-soft rejections must never replace a concrete
            # candidate with submission_fallback_answer ("无法确定").
            final_gate = dict(final_gate)
            final_gate["ok"] = True
            final_gate["soft_gate_warning"] = init_reasons
            st.finalization_stats["soft_gate_warning_pass"] = True
            log(f"final gate soft-rejection downgraded to warning; keeping concrete answer {st.answer[:80]!r}")
            return final_gate
        if not final_gate.get("ok"):
            current_reasons = list(final_gate.get("reasons") or [])
            cov_issue_now = coverage_gate_issue(st.prompt, st.research_tool_outputs)
            if "coverage_incomplete" in current_reasons and cov_issue_now:
                incomplete_answer = "无法确定（数据不完整）"
                cov_gate = self._submit_gate(incomplete_answer, fallback_abstain=True)
                if cov_gate.get("ok"):
                    st.answer = incomplete_answer
                    st.finalizer_payload = {}
                    final_gate = cov_gate
                    final_gate["used_fallback"] = True
                    st.finalization_stats["coverage_downgrade"] = True
                    log(f"coverage_downgrade answer={incomplete_answer!r} issue={cov_issue_now!r}")
                else:
                    self._record_rejected_candidate(
                        incomplete_answer, cov_gate.get("reasons") or [], "coverage_fallback",
                    )
                    log(f"coverage_downgrade gate rejected reasons={cov_gate.get('reasons')}")
        if not final_gate.get("ok"):
            alt = clean_final_answer(st.last_content or "", st.prompt, st.contract).strip()
            if alt and alt != st.answer and not (
                is_abstain_answer(alt) and st.answer and not is_abstain_answer(st.answer)
            ):
                alt_gate = self._submit_gate(alt)
                if alt_gate.get("ok"):
                    st.answer = str(alt_gate.get("_submitted_candidate") or alt)
                    st.finalizer_payload = {}
                    final_gate = alt_gate
                    log("final gate fallback used last content")
                else:
                    self._record_rejected_candidate(
                        alt, alt_gate.get("reasons") or [], "last_content_fallback",
                    )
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
            st.finalizer_payload = {}
            final_gate = fallback_gate
            final_gate["used_fallback"] = True
            if not fallback_gate.get("ok"):
                final_gate["submission_blocked"] = True
                self._record_rejected_candidate(
                    fallback, fallback_gate.get("reasons") or [], "fallback",
                )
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
            "structured_finalizer": bool(final_gate.get("structured_finalizer")),
            "evidence_ids": list(final_gate.get("evidence_ids") or []),
            "answer_evidence_ids": list(final_gate.get("answer_evidence_ids") or []),
            "evidence_coverage": float(final_gate.get("evidence_coverage") or 0.0),
            "citation_source": str(final_gate.get("citation_source") or "none"),
            "unsupported_fields": list(final_gate.get("unsupported_fields") or []),
            "arrow_numeric_normalized": bool(
                final_gate.get("arrow_numeric_normalized")
                or st.finalization_stats.get("arrow_numeric_normalized")
            ),
            "arrow_format_required": bool(final_gate.get("arrow_format_required")),
            "candidate_conflicts": list(st.gate_report.get("candidate_conflicts") or []),
            "rejected_candidates": list(st.gate_report.get("rejected_candidates") or []),
            "verify": dict(st.verify_report or {}),
            "refusal_rescue": dict(st.gate_report.get("refusal_rescue") or {}),
            "reflection_attempts": list(st.reflection_attempts or []),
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
        final_gate = self._submit_gate(st.answer, payload=st.finalizer_payload)
        if final_gate.get("warnings"):
            log(f"final gate soft warnings={final_gate.get('warnings')}")
        if not final_gate.get("ok"):
            reasons = list(final_gate.get("reasons") or [])
            self._record_rejected_candidate(st.answer, reasons, "finalizer")
            retryable = {
                "refusal_or_no_answer", "placeholder_not_answer",
                "process_text_not_final", "multi_field_incomplete",
                "multi_field_duplicate",
                "numeric_only_violated", "invalid_json",
                "json_schema_type_mismatch", "json_schema_missing_keys",
                "too_long_for_contract",
                "strict_output_format_violated", "truncated_long_answer",
                "finalizer_invalid_json", "finalizer_schema_missing_keys",
                "finalizer_answer_not_string", "finalizer_evidence_ids_type",
                "finalizer_unsupported_fields_type", "finalizer_unknown_evidence_id",
                "finalizer_empty_answer",
                "answer_is_tool_error",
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
                alt_gate = self._submit_gate(
                    st.answer, fallback_abstain=True, payload=st.finalizer_payload,
                )
                if alt_gate.get("ok"):
                    final_gate = alt_gate
                    log("honest uncertainty accepted without gate retry (no unprocessed image evidence)")
            retry_timeout = _budget_timeout(st.hard_deadline, margin=2.0, min_timeout=15.0, max_timeout=60.0)
            if any(r in retryable for r in reasons) and st.final_messages is not None and retry_timeout <= 0.0:
                log("final gate retry skipped: insufficient remaining budget")
            if (
                not final_gate.get("ok")
                and any(r in retryable for r in reasons)
                and st.final_messages is not None
                and retry_timeout > 0.0
            ):
                use_reflection = reflection_enabled()
                max_attempts = max_reflection_attempts() if use_reflection else 1
                for attempt in range(1, max_attempts + 1):
                    # Never run a retry on a gate that has already accepted an answer.
                    if final_gate.get("ok"):
                        break
                    if use_reflection and len(st.reflection_attempts) >= max_reflection_attempts():
                        break
                    remaining_wall = st.hard_deadline - time.time()
                    avg_llm = self._recent_llm_avg_s()
                    needed_wall = max(25.0, avg_llm * 2.0 + 10.0) if attempt == 1 else max(35.0, avg_llm * 3.0 + 15.0)
                    if remaining_wall < needed_wall:
                        log(
                            f"final gate retry skipped: remaining {remaining_wall:.1f}s < "
                            f"{needed_wall:.1f}s needed for safe attempt {attempt}"
                        )
                        break
                    cur_timeout = _budget_timeout(
                        st.hard_deadline, margin=2.0, min_timeout=15.0, max_timeout=60.0,
                    )
                    if cur_timeout <= 0.0:
                        log("final gate retry skipped: insufficient remaining budget")
                        break
                    cur_reasons = list(final_gate.get("reasons") or [])
                    if not cur_reasons:
                        break
                    plan = (
                        build_revision_plan("gate", cur_reasons, attempt=attempt)
                        if use_reflection else None
                    )
                    final_gate, preserved_concrete, info = self._attempt_gate_retry(
                        cur_reasons, pending_collected, cur_timeout, final_gate,
                        preserved_concrete, revision_plan=plan, attempt=attempt,
                    )
                    if use_reflection:
                        st.reflection_attempts.append(info)
                        st.trace.add(
                            "reflection",
                            stage="gate",
                            attempt=attempt,
                            reasons=cur_reasons,
                            accepted=bool(info.get("accepted")),
                        )
                    if info.get("accepted") or final_gate.get("ok"):
                        break
            final_gate = self._apply_unresolved_fallbacks(final_gate, reasons, preserved_concrete)
        self._finish_gate(final_gate)
