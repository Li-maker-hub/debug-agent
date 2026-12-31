"""Run state dataclass for the agent loop (T16 pure refactor)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


from .config import settings
from .tools import ToolExecutor
from .trace import TraceWriter

def _new_finalization_stats() -> Dict[str, Any]:
    return {
        "finalizer_calls": 0,
        "finalizer_length_retry_calls": 0,
        "finalizer_override": False,
        "empty_finalizer_responses": 0,
        "compact_finalizer_calls": 0,
        "gate_retry_calls": 0,
        "gate_retry_accepted": False,
        "reflection_calls": 0,
    }

def _new_gate_report() -> Dict[str, Any]:
    return {
        "ok": False,
        "reasons": [],
        "warnings": [],
        "evidence_overlap": 0.0,
        "honest_uncertain": False,
        "uncertainty_state": "pending",
        "relevant_evidence_count": 0,
        "submission_blocked": False,
        "candidate_conflicts": [],
        "rejected_candidates": [],
        "refusal_rescue": {},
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
    base_model: str = ""
    model_routing: Dict[str, Any] = field(default_factory=dict)
    task_score: Dict[str, Any] = field(default_factory=dict)
    budgets: Dict[str, Any] = field(default_factory=dict)
    plan: Optional[Dict[str, Any]] = None
    plan_source: str = "disabled"
    plan_block: str = ""
    verify_report: Dict[str, Any] = field(default_factory=dict)
    reflection_attempts: List[Dict[str, Any]] = field(default_factory=list)
    samples_report: Dict[str, Any] = field(default_factory=dict)
    sample_index: int = 1
    sample_total: int = 1
    consecutive_failed_tool_batches: int = 0
    effective_max_rounds: int = settings.max_rounds
    effective_max_web_rounds: int = settings.max_web_rounds
    contract: Any = None
    memory: Any = None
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
    tool_required_redirects: int = 0
    recent_evidence_flags: List[bool] = field(default_factory=list)
    cap_wrapup_used: bool = False
    research_tool_outputs: List[Dict[str, Any]] = field(default_factory=list)
    recent_tool_failures: List[str] = field(default_factory=list)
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
    finalizer_payload: Dict[str, Any] = field(default_factory=dict)
    contract_source: str = "fallback"
    contract_resolved: bool = False
    contract_skipped: str = ""
    pending_first_msg: Optional[Dict[str, Any]] = None
    pending_first_meta: Dict[str, Any] = field(default_factory=dict)
    pending_first_error: Optional[Exception] = None
    pending_first_consumed: bool = False
