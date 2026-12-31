"""Task budget planning and generic tool-failure hint helpers.

P1-4: ``DecisionRecorder`` no longer records pseudo-probability traces
(``noul`` / ``choice`` / ``confidence``).  Its only remaining responsibility
is ``score_task()``, whose deterministic complexity score drives the real
runtime budgets (round caps and playbook slots) stored in the run summary.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .agent_contract import classify_tool_result
from .config import settings


def _tool_result_failed(text: str) -> bool:
    """Single-source wrapper around classify_tool_result (no duplicate rules)."""
    return not bool(classify_tool_result(text).get("ok"))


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
    if step + 1 >= effective_max_rounds and effective_max_rounds < settings.absolute_max_rounds:
        new_round_cap = min(settings.absolute_max_rounds, effective_max_rounds + settings.round_cap_extension)
        notes.append(
            f"extended research rounds to {new_round_cap} (+{settings.round_cap_extension}) "
            "after last 2 steps had fresh evidence"
        )
        effective_max_rounds = new_round_cap
    if web_only_streak >= effective_max_web_rounds and effective_max_web_rounds < settings.absolute_max_rounds:
        new_web_cap = min(settings.absolute_max_rounds, effective_max_web_rounds + settings.round_cap_extension)
        notes.append(
            f"extended web-only rounds to {new_web_cap} (+{settings.round_cap_extension}) "
            "after last 2 steps had fresh evidence"
        )
        effective_max_web_rounds = new_web_cap
    return effective_max_rounds, effective_max_web_rounds, notes


class DecisionRecorder:
    """Task complexity scorer whose score only drives executable budgets.

    ``log_path`` is accepted for constructor-call compatibility with older
    callers but is never written: there is no log-only decision trace file.
    """

    def __init__(self, prompt: str, log_path: Optional[Path] = None) -> None:
        self.prompt = prompt
        self.log_path = log_path

    def score_task(self) -> Dict[str, Any]:
        p = self.prompt or ""
        score = settings.complexity_base
        score += min(
            settings.complexity_length_bonus_max,
            len(p) / settings.complexity_length_divisor_chars,
        )
        if re.search(
            r"https?://|\n\s*[-*\d]+[.)]|表格|表单|列表|报表|计算|推导|验证|步骤|代码|密文|多步",
            p,
        ):
            score += settings.complexity_keyword_bonus
        if len(re.findall(r"[\u4e00-\u9fff]", p)) > 120 or len(p) > 1200:
            score += settings.complexity_long_text_bonus
        score = max(0.0, min(1.0, score))
        label = (
            "hard"
            if score >= settings.complexity_hard_at
            else ("medium" if score >= settings.complexity_medium_at else "simple")
        )
        # Task score drives concrete runtime budgets instead of being a log-only
        # number: harder/longer tasks get more rounds and more playbook slots.
        if label == "hard":
            budgets = {
                "max_rounds": settings.max_rounds,
                "max_web_rounds": settings.max_web_rounds,
                "max_playbooks": settings.hard_max_playbooks,
            }
        elif label == "medium":
            budgets = {
                "max_rounds": max(1, min(settings.max_rounds, settings.medium_max_rounds)),
                "max_web_rounds": max(1, min(settings.max_web_rounds, settings.medium_max_web_rounds)),
                "max_playbooks": settings.medium_max_playbooks,
            }
        else:
            budgets = {
                "max_rounds": max(1, min(settings.max_rounds, settings.simple_max_rounds)),
                "max_web_rounds": max(1, min(settings.max_web_rounds, settings.simple_max_web_rounds)),
                "max_playbooks": settings.simple_max_playbooks,
            }
        # Short English retrieval / document questions are often scored as
        # "simple" purely by prompt length yet need multi-hop search + index
        # page + PDF/link fetching. Give them a moderate round floor while
        # keeping soft/hard deadline brakes in charge of wall time.
        if label == "simple" and re.search(
            r"(?i)(pdf|https?://|网页|网站|官网|附件|文档|报告|档案|文献|搜索|检索|查询|查找|是谁|哪位|哪一年|"
            r"\bwho\b|\bwhich\b|\bwhere\b|\bwhen\b|\barchive\b|\breport\b|\bwebsite\b|\bbulletin\b)",
            p,
        ):
            budgets["max_rounds"] = max(budgets["max_rounds"], min(settings.max_rounds, 12))
            budgets["max_web_rounds"] = max(budgets["max_web_rounds"], min(settings.max_web_rounds, 10))
        return {"score": round(score, 3), "label": label, "budgets": budgets}