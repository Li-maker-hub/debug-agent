"""Phase mixin FinalizePhaseMixin (T16 pure refactor from dsh.loop)."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..agent_contract import (
    answer_evidence_overlap,
    evidence_supports_uncertainty,
    is_arrow_numeric_like,
    is_numeric_like,
    normalize_arrow_numeric_answer,
    parse_finalizer_output,
    prompt_requires_arrow_output,
    validate_answer,
    validate_finalizer_payload,
    validate_json_schema,
)

from ..answer import (
    _answers_conflict,
    _finalizer_empty_note,
    auto_cite_evidence,
    answer_is_tool_error,
    citations_enabled,
    clean_final_answer,
    coverage_gate_issue,
    detect_truncated_long_answer,
    extract_direct_chain_path_candidate,
    extract_evidence_marker,
    extract_research_computed_candidate,
    is_abstain_answer,
    strict_output_format_issue,
    submission_fallback_answer,
)
from ..config import settings
from ..model import (
    _budget_timeout,
    sanitize_error,
)
from ..prompts import (
    FINALIZE_PROMPT,
    FINALIZER_SYSTEM_PROMPT,
)
from ..tools import ToolResult
from .research import execute_tool_calls

def log(msg: str) -> None:
    """Resolve through dsh.loop so existing patch points keep working."""
    from .. import loop as _loop
    _loop.log(msg)


class FinalizePhaseMixin:
    """Phase methods extracted unchanged from AgentLoop."""

    def _submit_gate(
        self,
        candidate: str,
        fallback_abstain: bool = False,
        payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        st = self.state
        payload = payload or {}
        original_candidate = str(candidate or "")
        arrow_normalized = False
        arrow_format_required = bool(
            st.contract.numeric_only and prompt_requires_arrow_output(st.prompt)
        )
        # P0-B: numeric-only gate previously rejected arrow-style candidates
        # such as "172→156" / "甲->3.5". Normalize generic arrow answers to
        # their right-most numeric value before validation; when the prompt
        # itself explicitly requires an arrow-separated output format, keep
        # the required pair intact instead of stripping half of it.
        if st.contract.numeric_only and candidate and not fallback_abstain:
            normalized_candidate, arrow_normalized = normalize_arrow_numeric_answer(
                str(candidate), st.contract, st.prompt,
            )
            if arrow_normalized:
                candidate = normalized_candidate
                st.answer = candidate
                st.finalization_stats["arrow_numeric_normalized"] = True
                if original_candidate:
                    st.memory.add_candidate(
                        original_candidate[:100], "candidate", "arrow_numeric_original",
                    )
                if isinstance(payload, dict) and payload.get("structured"):
                    payload = dict(payload)
                    payload["answer"] = candidate
        evidence_report_all = st.memory.evidence_report()
        valid_ids = [str(item.get("id") or "") for item in evidence_report_all]
        if payload.get("structured"):
            # Structured finalizer path: validate only deterministic facts --
            # JSON schema/types, non-empty answer, evidence IDs that exist in
            # the working-memory evidence report -- plus explicit output-format
            # requirements.  Lexical overlap / uncertainty wording / conflict
            # signals are recorded as diagnostics and never reject an answer.
            evidence_report = st.memory.evidence_report()
            valid_ids = [str(item.get("id") or "") for item in evidence_report]
            reasons = list(validate_finalizer_payload(payload, valid_ids))
            initial_warnings: List[str] = []
            if any("evidence" in r and "unknown" in r for r in reasons):
                # T10: unknown citation IDs are an informational warning, never
                # a hard rejection or retry trigger.
                reasons = [r for r in reasons if not ("evidence" in r and "unknown" in r)]
                initial_warnings.append("finalizer_unknown_evidence_id")
            if not str(candidate or "").strip():
                reasons.append("empty")
            if st.needs_tool_round and not st.tool_round_done and not fallback_abstain:
                initial_warnings.append("unverified_tool_round")
            contract = st.contract
            if contract.numeric_only and candidate and not is_numeric_like(candidate):
                if not (arrow_format_required and is_arrow_numeric_like(candidate)):
                    reasons.append("numeric_only_violated")
            if contract.json_only and candidate:
                reasons.extend(validate_json_schema(candidate, st.prompt))
            reasons = list(dict.fromkeys(reasons))
            evidence_text = st.memory.evidence_text()
            gate_res = {
                "ok": not reasons,
                "reasons": reasons,
                "warnings": initial_warnings,
                "honest_uncertain": bool(is_abstain_answer(candidate)),
                "uncertainty_state": "insufficient" if is_abstain_answer(candidate) else "verified",
                "structured_finalizer": True,
                "evidence_ids": list(payload.get("evidence_ids") or []),
                "unsupported_fields": list(payload.get("unsupported_fields") or []),
                "evidence_overlap": answer_evidence_overlap(candidate, evidence_text) if evidence_text else 0.0,
                "evidence_supports_abstain": evidence_supports_uncertainty(evidence_text),
                "relevant_evidence_count": st.memory.relevant_evidence_count(candidate),
            }
        else:
            evidence_text = st.memory.evidence_text()
            gate_res = validate_answer(
                candidate, st.contract,
                evidence_count=st.memory.evidence_count(),
                tool_round_done=st.tool_round_done,
                needs_tool=st.needs_tool_round,
                allow_uncertain=True,
                fallback_abstain=fallback_abstain,
                failure_statuses=st.memory.failure_statuses(),
                prompt_for_contract=st.prompt,
            )
            gate_res["evidence_overlap"] = (
                answer_evidence_overlap(candidate, evidence_text) if evidence_text else 0.0
            )
            gate_res["evidence_supports_abstain"] = evidence_supports_uncertainty(evidence_text)
            gate_res["relevant_evidence_count"] = st.memory.relevant_evidence_count(candidate)
            gate_res["structured_finalizer"] = False
            gate_res["evidence_ids"] = []
            gate_res["unsupported_fields"] = []
        # T10: validate answer citations (structured payload evidence_ids or
        # trailing [EVIDENCE: ...] marker). Missing/unknown citations only add
        # warnings; they never reject the answer.
        raw_answer_ids: List[str] = []
        if isinstance(payload, dict):
            if payload.get("structured"):
                raw_answer_ids = list(payload.get("evidence_ids") or [])
            else:
                raw_answer_ids = list(payload.get("inline_evidence_ids") or [])
        normalized_ids: List[str] = []
        for token in raw_answer_ids:
            tkn = str(token or "").strip()
            if not tkn:
                continue
            if tkn.isdigit():
                tkn = f"E{tkn}"
            elif tkn.upper().startswith("E") and tkn[1:].isdigit():
                tkn = tkn.upper()
            if tkn not in normalized_ids:
                normalized_ids.append(tkn)
        valid_set = {str(x) for x in valid_ids}
        valid_cited = [x for x in normalized_ids if x in valid_set]
        unknown_cited = [x for x in normalized_ids if x not in valid_set]
        citation_source = "explicit" if valid_cited else "none"
        # P0-A: direct research answers rarely pass through the finalizer, so
        # citations were 0%.  Fall back to a conservative literal mapping from
        # the answer to evidence quotes/sources; explicit IDs always win.
        if (
            not valid_cited
            and citations_enabled()
            and candidate
            and not fallback_abstain
            and not is_abstain_answer(candidate)
        ):
            try:
                auto_ids = auto_cite_evidence(candidate, st.memory.evidence_store_entries())
            except Exception as exc:  # pragma: no cover - defensive
                log(f"auto citation mapping failed: {type(exc).__name__}: {exc}")
                auto_ids = []
            auto_valid = [x for x in auto_ids if x in valid_set]
            if auto_valid:
                valid_cited = auto_valid
                citation_source = "auto"
        gate_warnings = list(gate_res.get("warnings") or [])
        if unknown_cited and "finalizer_unknown_evidence_id" not in gate_warnings:
            gate_warnings.append("finalizer_unknown_evidence_id")
        if not valid_cited and "uncited_answer" not in gate_warnings:
            gate_warnings.append("uncited_answer")
        gate_res["warnings"] = gate_warnings
        gate_res["answer_evidence_ids"] = valid_cited
        gate_res["citation_source"] = citation_source
        total_evidence = st.memory.evidence_count()
        gate_res["evidence_coverage"] = (
            round(min(1.0, len(valid_cited) / max(1, total_evidence)), 3)
            if total_evidence and valid_cited else 0.0
        )
        if fallback_abstain and (st.contract.numeric_only or st.contract.json_only) and candidate:
            gate_res["ok"] = False
            gate_res["reasons"] = ["fallback_abstain"]
            gate_res["warnings"] = []
        warnings = list(gate_res.get("warnings") or [])
        extra_reasons: List[str] = []
        notes: List[str] = []
        # P0-B: never submit a sandbox/tool error message as the answer.
        if candidate and answer_is_tool_error(candidate, st.recent_tool_failures):
            extra_reasons.append("answer_is_tool_error")
            notes.append("candidate is copied from a failed tool output")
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
        gate_res["_submitted_candidate"] = candidate
        gate_res["arrow_numeric_normalized"] = bool(arrow_normalized)
        gate_res["arrow_format_required"] = bool(arrow_format_required)
        return gate_res


    def _record_rejected_candidate(
        self, candidate: str, reasons: Sequence[str], source: str,
    ) -> None:
        """Keep the original rejected candidate text and reasons for diagnostics."""
        st = self.state
        text = str(candidate or "").strip()
        if not text:
            return
        normalized_reasons = [str(r) for r in dict.fromkeys(reasons or []) if r]
        entry = {
            "candidate": text[:500],
            "reasons": normalized_reasons,
            "source": str(source or "unknown"),
        }
        rejected = st.gate_report.setdefault("rejected_candidates", [])
        if entry not in rejected and len(rejected) < 20:
            rejected.append(entry)


    def _try_direct_candidate(self, direct_candidate: str) -> None:
        st = self.state
        st.direct_reasons = []
        if not direct_candidate:
            return
        st.memory.add_candidate(direct_candidate[:100], "candidate", "research direct answer")
        direct_payload = st.finalizer_payload if (
            isinstance(st.finalizer_payload, dict) and (
                st.finalizer_payload.get("structured")
                or st.finalizer_payload.get("inline_evidence_ids")
            )
        ) else {}
        direct_gate = self._submit_gate(direct_candidate, payload=direct_payload)
        if direct_gate.get("ok"):
            st.answer = str(direct_gate.get("_submitted_candidate") or direct_candidate)
            st.memory.add_candidate(direct_candidate[:100], "candidate", "research direct answer")
            st.memory.add_candidate(st.answer[:100], "accepted", "direct answer passed gate")
            log(f"direct answer reused chars={len(st.answer)}")
            if direct_gate.get("warnings"):
                log(f"direct answer soft warnings={direct_gate.get('warnings')}")
            return
        st.direct_reasons = list(direct_gate.get("reasons") or [])
        st.finalizer_payload = {}
        self._record_rejected_candidate(direct_candidate, st.direct_reasons, "direct_candidate")
        st.memory.add_excluded(direct_candidate[:120])
        st.memory.add_candidate(direct_candidate[:100], "rejected", ",".join(st.direct_reasons)[:80])
        log(f"direct answer rejected reasons={st.direct_reasons}")


    def _parse_finalizer_answer(self, raw: str) -> Tuple[str, Dict[str, Any]]:
        st = self.state
        payload = parse_finalizer_output(raw)
        answer_text = str(payload.get("answer") or "")
        inline_ids = extract_evidence_marker(raw)
        if inline_ids:
            payload = dict(payload)
            payload["inline_evidence_ids"] = inline_ids
        if payload.get("structured") and (
            payload.get("schema_errors") or not answer_text.strip()
        ):
            # Keep the raw envelope as the gate candidate so schema errors are
            # surfaced/rejected instead of silently turning into an empty answer.
            candidate_text = raw
        else:
            candidate_text = answer_text
        cleaned = clean_final_answer(candidate_text, st.prompt, st.contract) if candidate_text else ""
        return cleaned, payload


    def _call_first_finalizer(self, final_messages: List[Dict[str, Any]],
                              final_timeout: float) -> Tuple[str, Dict[str, Any]]:
        st = self.state
        raw_answer = ""
        first_finalizer_msg: Dict[str, Any] = {}
        st.finalizer_payload = {}
        try:
            st.finalization_stats["finalizer_calls"] += 1
            first_finalizer_msg = self._call_llm(
                "finalizer", final_messages,
                tools=None, max_tokens=settings.finalizer_max_tokens,
                timeout=final_timeout, temperature=0.0, retries=0,
                deadline=st.hard_deadline - 1.5,
            )
            raw_answer = str(first_finalizer_msg.get("content") or "").strip()
            st.answer, st.finalizer_payload = self._parse_finalizer_answer(raw_answer)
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
                f"(max_tokens={settings.finalizer_length_retry_max_tokens}): keep internal reasoning "
                "brief and output the final answer text directly now."
            ),
        }]
        try:
            fm_len = self._call_llm(
                "finalizer_length_retry", length_retry_messages,
                tools=None, max_tokens=settings.finalizer_length_retry_max_tokens,
                timeout=length_retry_timeout, temperature=0.0, retries=0,
                deadline=st.hard_deadline - 1.3,
            )
            raw_answer = str(fm_len.get("content") or "").strip()
            if raw_answer:
                st.answer, st.finalizer_payload = self._parse_finalizer_answer(raw_answer)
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
                "content": self._system_with_plan(
                    finalizer_base + "\n\n" + st.memory.digest(max_chars=5000, max_tokens=2200)
                ),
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
                tools=None, max_tokens=settings.finalizer_max_tokens, timeout=compact_timeout,
                temperature=0.0, retries=0, deadline=st.hard_deadline - 1.2,
            )
            raw_answer = str(fm2.get("content") or "").strip()
            if raw_answer:
                st.answer, st.finalizer_payload = self._parse_finalizer_answer(raw_answer)
                st.final_messages = compact_messages
                log(f"compact finalizer chars={len(raw_answer)} cleaned={len(st.answer)} timeout={compact_timeout:.1f}s")
            else:
                st.finalization_stats["empty_finalizer_responses"] += 1
                log(f"compact finalizer empty response: {_finalizer_empty_note(fm2)}")
            return raw_answer
        except Exception as exc:
            log(f"compact finalizer failed: {sanitize_error(str(exc), self.key)}")
            return ""


    def _record_candidate_conflict(
        self,
        first_source: str,
        first_candidate: str,
        second_source: str,
        second_candidate: str,
    ) -> bool:
        """Diagnose disagreement between two concrete candidates without overriding either.

        ``_answers_conflict`` is intentionally confined to this diagnostic /
        finalizer-adjudication path: conflicts are recorded in
        ``gate_report["candidate_conflicts"]`` (both candidates and sources) and
        later shown to the finalizer, instead of silently replacing an answer.
        """
        st = self.state
        if not (first_candidate and second_candidate):
            return False
        if not _answers_conflict(first_candidate, second_candidate):
            return False
        conflict = {
            "sources": [first_source, second_source],
            "candidates": [first_candidate[:500], second_candidate[:500]],
        }
        conflicts = st.gate_report.setdefault("candidate_conflicts", [])
        if conflict not in conflicts:
            conflicts.append(conflict)
        log(
            f"candidate_conflict {first_source}={first_candidate[:120]!r} "
            f"vs {second_source}={second_candidate[:120]!r} (recorded for adjudication)"
        )
        return True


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
        conflicts = list(st.gate_report.get("candidate_conflicts") or [])
        if conflicts:
            lines = []
            for idx, conflict in enumerate(conflicts[:4], 1):
                sources = conflict.get("sources") or ["candidate_a", "candidate_b"]
                candidates = conflict.get("candidates") or ["", ""]
                lines.append(
                    f"{idx}. {sources[0]}: {str(candidates[0])[:300]!r} | "
                    f"{sources[1]}: {str(candidates[1])[:300]!r}"
                )
            final_prompt += (
                "\nCandidate conflicts detected between prior outputs (adjudicate using the "
                "collected evidence and output contract; do not guess or blindly keep one side):\n"
                + "\n".join(lines)
            )
        final_messages = list(st.messages)
        finalizer_base = FINALIZER_SYSTEM_PROMPT + f"\nCurrent date: {st.today} (UTC+8)."
        # Ensure the last system message carries the latest working memory
        # with a compact finalizer-only system prompt (no playbook catalog).
        final_messages[0] = {
            "role": "system",
            "content": self._system_with_plan(
                finalizer_base + "\n\n" + st.memory.digest(max_chars=8000, max_tokens=3200)
            ),
        }
        final_messages.append({"role": "user", "content": final_prompt})
        st.final_messages = final_messages
        raw_answer, first_finalizer_msg = self._call_first_finalizer(final_messages, final_timeout)
        computed_candidate = ""
        if not raw_answer and str(first_finalizer_msg.get("finish_reason") or "") == "length":
            if st.hard_deadline - time.time() >= 25.0:
                raw_answer = self._retry_length_finalizer()
        if not raw_answer:
            computed_candidate = extract_research_computed_candidate(
                st.research_tool_outputs, st.prompt, st.contract,
            )
            if computed_candidate:
                log(f"finalizer tool-backed candidate={computed_candidate[:160]!r}")
        # Issue at most ONE extra compact finalizer call (and only when enough
        # wall time remains), so end-of-budget finalization cannot chain many
        # slow requests that stay pending/unsettled on the model gateway.
        if not raw_answer and st.hard_deadline - time.time() >= 20.0:
            raw_answer = self._call_compact_finalizer(finalizer_base, final_prompt)
        else:
            raw_answer = raw_answer or ""
        if computed_candidate:
            if not st.answer:
                cand_gate = self._submit_gate(computed_candidate)
                if cand_gate.get("ok"):
                    st.answer = str(cand_gate.get("_submitted_candidate") or computed_candidate)
                    st.finalizer_payload = {}
                    st.finalization_stats["finalizer_override"] = True
                    log("finalizer_override used tool-backed candidate after empty finalizer")
                else:
                    self._record_rejected_candidate(
                        computed_candidate, cand_gate.get("reasons") or [], "computed_candidate",
                    )
                    log(f"finalizer tool-backed candidate rejected: {cand_gate.get('reasons')}")
            elif computed_candidate and st.answer and computed_candidate != st.answer:
                # Record a conflict for the gate diagnostics; never silently
                # replace a non-empty finalizer answer with the tool candidate.
                self._record_candidate_conflict(
                    "computed_candidate", computed_candidate,
                    "final_answer", st.answer,
                )
        return computed_candidate


    def _apply_final_answer_fallbacks(self, computed_candidate: str) -> None:
        st = self.state
        if not st.answer and not computed_candidate:
            computed_candidate = extract_research_computed_candidate(
                st.research_tool_outputs, st.prompt, st.contract,
            )
            if computed_candidate:
                cand_gate = self._submit_gate(computed_candidate)
                if cand_gate.get("ok"):
                    st.answer = str(cand_gate.get("_submitted_candidate") or computed_candidate)
                    st.finalizer_payload = {}
                    st.finalization_stats["finalizer_override"] = True
                    log("finalizer_override used tool-backed candidate without finalizer")
                else:
                    self._record_rejected_candidate(
                        computed_candidate, cand_gate.get("reasons") or [], "computed_candidate",
                    )
        if not st.answer:
            st.answer = clean_final_answer(st.last_content or "", st.prompt, st.contract)
            st.finalizer_payload = {}
        if not st.answer:
            st.answer = submission_fallback_answer(st.prompt, st.contract, [])
            st.finalizer_payload = {}
        if st.chain_candidate:
            if not st.answer or is_abstain_answer(st.answer):
                if st.answer and st.answer != st.chain_candidate:
                    log(
                        f"chain_candidate_fallback final={st.answer[:120]!r} "
                        f"chain={st.chain_candidate[:120]!r}"
                    )
                    st.finalization_stats["chain_candidate_override"] = True
                st.answer = st.chain_candidate
                st.finalizer_payload = {}
            elif st.answer != st.chain_candidate:
                # Preserve the concrete answer; record any disagreement as a
                # diagnostic conflict instead of overriding it silently.
                self._record_candidate_conflict(
                    "final_answer", st.answer,
                    "chain_candidate", st.chain_candidate,
                )
        st.answer = st.answer.strip()


    def _finalize(self) -> None:
        st = self.state
        # Final synthesis: reuse a research-phase answer only when the contract
        # gate accepts it; otherwise ask a clean contract-driven finalizer.
        st.messages[0]["content"] = self._system_with_plan(
            st.base_system_prompt + "\n\n" + st.memory.digest(max_chars=7000, max_tokens=2800)
        )
        st.answer = ""
        st.final_messages = None
        direct_candidate = self._direct_research_candidate()
        st.chain_candidate = extract_direct_chain_path_candidate(st.research_tool_outputs, st.prompt)
        if st.chain_candidate:
            if not direct_candidate or is_abstain_answer(direct_candidate):
                if direct_candidate and direct_candidate != st.chain_candidate:
                    log(
                        f"chain_candidate_fallback direct={direct_candidate[:120]!r} "
                        f"chain={st.chain_candidate[:120]!r}"
                    )
                    st.finalization_stats["chain_candidate_override"] = True
                direct_candidate = st.chain_candidate
            elif direct_candidate != st.chain_candidate:
                # Keep the direct candidate and record the disagreement for the
                # finalizer/gate instead of silently replacing it with the chain.
                self._record_candidate_conflict(
                    "direct_candidate", direct_candidate,
                    "chain_candidate", st.chain_candidate,
                )
        self._try_direct_candidate(direct_candidate)
        final_timeout = _budget_timeout(st.hard_deadline, margin=3.0, min_timeout=15.0, max_timeout=60.0)
        computed_candidate = ""
        if not st.answer and final_timeout <= 0.0:
            log(f"finalizer skipped: insufficient remaining budget ({st.hard_deadline - time.time():.1f}s left)")
        if not st.answer and final_timeout > 0.0:
            computed_candidate = self._run_finalizers(final_timeout)
        self._apply_final_answer_fallbacks(computed_candidate)
        self._run_verify_phase()
        self._run_refusal_rescue()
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
        final_sys = self._system_with_plan(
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
