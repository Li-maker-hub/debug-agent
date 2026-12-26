"""Record-only decision helpers and round-budget helpers."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .agent_contract import (
    OutputContract,
    answer_evidence_overlap,
    classify_tool_result,
    evidence_supports_uncertainty,
    validate_answer,
)

from .config import (
    ABSOLUTE_MAX_ROUNDS,
    ACTION_CONFIDENCE_DEFAULT,
    ACTION_CONFIDENCE_SWITCH,
    COMPLEXITY_BASE,
    COMPLEXITY_HARD_AT,
    COMPLEXITY_KEYWORD_BONUS,
    COMPLEXITY_LENGTH_BONUS_MAX,
    COMPLEXITY_LENGTH_DIVISOR_CHARS,
    COMPLEXITY_LONG_TEXT_BONUS,
    COMPLEXITY_MEDIUM_AT,
    HARD_MAX_PLAYBOOKS,
    MAX_ROUNDS,
    MAX_WEB_ROUNDS,
    MEDIUM_MAX_PLAYBOOKS,
    MEDIUM_MAX_ROUNDS,
    MEDIUM_MAX_WEB_ROUNDS,
    ROUND_CAP_EXTENSION,
    SIMPLE_MAX_PLAYBOOKS,
    SIMPLE_MAX_ROUNDS,
    SIMPLE_MAX_WEB_ROUNDS,
    STARTED,
    TOOL_USEFULNESS_BASE,
    TOOL_USEFULNESS_LOW,
    TOOL_USEFULNESS_MIN_CHARS,
    TOOL_USEFULNESS_PER_EVIDENCE,
    WEB_ROUTE_MAX_ROUNDS,
    log,
)
from .tools import ToolResult

def _tool_result_failed(text: str) -> bool:
    """Single-source wrapper around classify_tool_result (no duplicate rules)."""
    return not bool(classify_tool_result(text).get("ok"))

def _apply_web_route_budget(budgets: Dict[str, Any], chosen_playbooks: Sequence[str]) -> None:
    """Give web_research/multi_site routes a 16-round research budget."""
    if any(name in ("web_research", "multi_site") for name in chosen_playbooks):
        budgets["max_rounds"] = max(
            int(budgets.get("max_rounds") or 0), min(MAX_ROUNDS, WEB_ROUTE_MAX_ROUNDS)
        )
        budgets["max_web_rounds"] = max(
            int(budgets.get("max_web_rounds") or 0), min(MAX_WEB_ROUNDS, WEB_ROUTE_MAX_ROUNDS)
        )

def _extend_round_caps_after_evidence(
    step: int,
    effective_max_rounds: int,
    effective_max_web_rounds: int,
    web_only_streak: int,
    recent_evidence_flags: Sequence[bool],
    time_for_extra: bool,
    cap_wrapup_used: bool,
) -> Tuple[int, int, List[str]]:
    """Extend a reached cap by +6 once the last two steps both had fresh evidence."""
    notes: List[str] = []
    if (
        not time_for_extra
        or cap_wrapup_used
        or len(recent_evidence_flags) < 2
        or not all(recent_evidence_flags[-2:])
    ):
        return effective_max_rounds, effective_max_web_rounds, notes
    if step + 1 >= effective_max_rounds and effective_max_rounds < ABSOLUTE_MAX_ROUNDS:
        new_round_cap = min(ABSOLUTE_MAX_ROUNDS, effective_max_rounds + ROUND_CAP_EXTENSION)
        notes.append(
            f"extended research rounds to {new_round_cap} (+{ROUND_CAP_EXTENSION}) "
            "after last 2 steps had fresh evidence"
        )
        effective_max_rounds = new_round_cap
    if web_only_streak >= effective_max_web_rounds and effective_max_web_rounds < ABSOLUTE_MAX_ROUNDS:
        new_web_cap = min(ABSOLUTE_MAX_ROUNDS, effective_max_web_rounds + ROUND_CAP_EXTENSION)
        notes.append(
            f"extended web-only rounds to {new_web_cap} (+{ROUND_CAP_EXTENSION}) "
            "after last 2 steps had fresh evidence"
        )
        effective_max_web_rounds = new_web_cap
    return effective_max_rounds, effective_max_web_rounds, notes

class DecisionRecorder:
    """记录型组件：只把启发式分数写入 decision_trace.jsonl，不改变循环控制流。

    Lightweight and deterministic; it records score/noul/choice snapshots for
    diagnostics and telemetry without calling a model or steering the loop.
    """

    def __init__(self, prompt: str, log_path: Path) -> None:
        self.prompt = prompt
        self.log_path = log_path
        self.step = 0
        self.failure_counts: Dict[str, int] = {}
        self.consecutive_failures = 0
        self.loaded_skills: List[str] = []
        try:
            log_path.write_text("", encoding="utf-8")
        except Exception:
            pass

    def _record(self, kind: str, **payload: Any) -> None:
        rec = {
            "time": round(time.time() - STARTED, 3),
            "step": self.step,
            "kind": kind,
        }
        rec.update(payload)
        try:
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass
        brief = {k: rec[k] for k in ("choice", "routing_score", "confidence", "score", "probability", "action", "selected") if k in rec}
        log(f"jev.{kind} {json.dumps(brief, ensure_ascii=False)[:260]}")

    def score_task(self) -> Dict[str, Any]:
        p = self.prompt or ""
        score = COMPLEXITY_BASE
        score += min(COMPLEXITY_LENGTH_BONUS_MAX, len(p) / COMPLEXITY_LENGTH_DIVISOR_CHARS)
        if re.search(r"https?://|\n\s*[-*\d]+[.)]|表格|表单|列表|报表|计算|推导|验证|步骤|代码|密文|多步", p):
            score += COMPLEXITY_KEYWORD_BONUS
        if len(re.findall(r"[\u4e00-\u9fff]", p)) > 120 or len(p) > 1200:
            score += COMPLEXITY_LONG_TEXT_BONUS
        score = max(0.0, min(1.0, score))
        label = "hard" if score >= COMPLEXITY_HARD_AT else ("medium" if score >= COMPLEXITY_MEDIUM_AT else "simple")
        # Task score drives concrete runtime budgets instead of being a log-only
        # number: harder/longer tasks get more rounds, more playbook slots and
        # a slightly longer research streak before forced synthesis.
        if label == "hard":
            budgets = {"max_rounds": MAX_ROUNDS, "max_web_rounds": MAX_WEB_ROUNDS, "max_playbooks": HARD_MAX_PLAYBOOKS}
        elif label == "medium":
            budgets = {
                "max_rounds": max(1, min(MAX_ROUNDS, MEDIUM_MAX_ROUNDS)),
                "max_web_rounds": max(1, min(MAX_WEB_ROUNDS, MEDIUM_MAX_WEB_ROUNDS)),
                "max_playbooks": MEDIUM_MAX_PLAYBOOKS,
            }
        else:
            budgets = {
                "max_rounds": max(1, min(MAX_ROUNDS, SIMPLE_MAX_ROUNDS)),
                "max_web_rounds": max(1, min(MAX_WEB_ROUNDS, SIMPLE_MAX_WEB_ROUNDS)),
                "max_playbooks": SIMPLE_MAX_PLAYBOOKS,
            }
        self._record("score", question="task_complexity", score=round(score, 3), label=label, budgets=budgets)
        return {"score": score, "label": label, "budgets": budgets}

    def choose_playbooks(self, max_skills: int = 2) -> Tuple[List[str], Dict[str, Any]]:
        """Deprecated: on-demand skill selection with no automatic playbook injection.

        The model reads a compact one-line-per-skill index and expands the
        matching playbook with ``use_skill(name)``.  Lexical auto-routing was
        removed, so this always returns no preselected playbook and a fixed
        ``on_demand_index`` result; ``max_skills`` is kept for signature
        compatibility with existing callers and telemetry.
        """
        selected: List[str] = []
        result: Dict[str, Any] = {
            "choice": "none",
            "routing_score": 0.0,
            "routing_method": "on_demand_index",
            "selected": [],
            "probabilities": {},
            "scores": {},
            "reason": "automatic lexical routing disabled; model loads skills on demand with use_skill(name)",
        }
        self.loaded_skills = selected
        self._record(
            "choice",
            question="Which skill playbook should be injected automatically?",
            selected=selected,
            choice=result.get("choice"),
            routing_score=result.get("routing_score"),
            routing_method=result.get("routing_method"),
            reason=result.get("reason"),
            probabilities=result.get("probabilities"),
            scores=result.get("scores"),
        )
        return selected, result

    def after_tools(self, results: Sequence[Tuple[str, str, int]]) -> Dict[str, Any]:
        self.step += 1
        details = []
        failures = 0
        usefulness = []
        statuses: List[str] = []
        for name, result, elapsed_ms in results:
            if isinstance(result, ToolResult):
                text = str(result.content or "").strip()
                status = {"ok": bool(result.ok), "status": str(result.status or "ok")}
            elif isinstance(result, dict) and "ok" in result:
                text = str(result.get("content") or result.get("text") or "").strip()
                status = {"ok": bool(result.get("ok")), "status": str(result.get("status") or "ok")}
            else:
                text = str(result or "").strip()
                status = classify_tool_result(text)
            failed = not bool(status.get("ok"))
            status_name = str(status.get("status") or "ok")
            if failed:
                failures += 1
                statuses.append(status_name)
                self.failure_counts[name] = self.failure_counts.get(name, 0) + 1
            else:
                self.failure_counts[name] = 0
            if failed:
                useful = 0.0
            else:
                # Value comes from structured result signals (snippets/rows/
                # explicit output), not raw character count.
                evidence_units = len(re.findall(r"(?m)^(?:URL:|Query:|\[?\d+[\].)]|Snippet:|Title:)", text))
                useful = min(1.0, TOOL_USEFULNESS_BASE + TOOL_USEFULNESS_PER_EVIDENCE * evidence_units) if len(text.strip()) >= TOOL_USEFULNESS_MIN_CHARS else TOOL_USEFULNESS_LOW
            usefulness.append(useful)
            details.append({
                "tool": name, "ok": not failed, "status": status_name,
                "usefulness": round(useful, 2), "chars": len(text),
            })
        if failures == len(results) and results:
            self.consecutive_failures += 1
        else:
            self.consecutive_failures = 0
        avg_useful = sum(usefulness) / max(1, len(usefulness))
        failed_names = [d["tool"] for d in details if not d["ok"]]
        error_types = list(dict.fromkeys(statuses))
        # Only trigger the "switch strategy" hint from failures in THIS batch
        # (or repeat failures of the tools that just failed). Older failures
        # must not keep contaminating later successful batches.
        should_switch = bool(failed_names) and (
            self.consecutive_failures >= 2
            or any(self.failure_counts.get(n, 0) >= 2 for n in failed_names)
        )
        noul_prob = max(0.0, 1.0 - failures / max(1, len(results)))
        self._record(
            "noul",
            question="Did this tool batch make usable progress?",
            probability=round(noul_prob, 3),
            details=details,
            error_types=error_types,
        )
        self._record("score", question="How useful is the latest tool output?", score=round(avg_useful, 3), details=details)
        action = "switch_strategy" if should_switch else ("continue" if failures < len(results) or not results else "retry")
        self._record("choice", question="What should the agent do next?", choice=action, confidence=ACTION_CONFIDENCE_SWITCH if should_switch else ACTION_CONFIDENCE_DEFAULT)
        hint = ""
        if failed_names:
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
            if should_switch:
                hint = (
                    "[Decision layer] The latest tool attempt(s) " + ", ".join(dict.fromkeys(failed_names))
                    + " failed repeatedly or returned no usable content. " + error_hint
                    + " Switch source/method/tool or simplify the query; avoid repeating the same failed call."
                ).strip()
            else:
                hint = (
                    "[Decision layer] Some tool calls failed (" + ", ".join(dict.fromkeys(failed_names))
                    + "). " + error_hint + " Verify remaining evidence or choose a different source/tool."
                ).strip()
        return {
            "action": action, "hint": hint, "noul": noul_prob,
            "usefulness": avg_useful, "details": details, "error_types": error_types,
        }

    def gate_answer(
        self,
        answer: str,
        contract: Optional[OutputContract] = None,
        *,
        evidence_count: int = 0,
        tool_round_done: bool = True,
        needs_tool: bool = False,
        allow_uncertain: bool = False,
        evidence_text: str = "",
        fallback_abstain: bool = False,
        failure_statuses: Optional[Sequence[str]] = None,
        relevant_evidence_count: Optional[int] = None,
    ) -> Dict[str, Any]:
        overlap = answer_evidence_overlap(answer, evidence_text) if evidence_text else None
        evidence_abstain = evidence_supports_uncertainty(evidence_text)
        result = validate_answer(
            answer,
            contract,
            evidence_count=evidence_count,
            tool_round_done=tool_round_done,
            needs_tool=needs_tool,
            allow_uncertain=allow_uncertain,
            answer_overlap=overlap,
            evidence_text_for_check=evidence_text,
            evidence_supports_abstain=evidence_abstain,
            fallback_abstain=fallback_abstain,
            failure_statuses=failure_statuses,
            prompt_for_contract=self.prompt,
        )
        result["evidence_overlap"] = overlap if overlap is not None else 0.0
        result["evidence_supports_abstain"] = evidence_abstain
        result["relevant_evidence_count"] = (
            int(relevant_evidence_count) if relevant_evidence_count is not None else int(evidence_count)
        )
        prob = float(result.get("probability") or 0.0)
        self._record(
            "noul",
            question="Is the candidate answer ready to submit under the output contract?",
            probability=round(prob, 3),
            answer=str(answer or "")[:200],
            reasons=result.get("reasons") or [],
            warnings=result.get("warnings") or [],
            evidence_overlap=result["evidence_overlap"],
            uncertainty_state=result.get("uncertainty_state"),
            relevant_evidence_count=result["relevant_evidence_count"],
            fallback_abstain=bool(fallback_abstain),
        )
        self._record("score", question="Answer readiness score", score=round(prob, 3))
        return result
