# Proposal 01: programming_solver playbook update

- generated_at: 20261227_103337
- source miner: `evals/diagnostics/failure_miner_20261227_103337.json`
- target skill: `skills/programming_solver/playbook.md` + synced five fields of `skills/programming_solver/skill.json`
- target sections: `## steps` (append 1 generic step), `## anti_patterns` (append 1 generic anti-pattern)

## Evidence (from failure_miner)

- aggregate: runs=5, tasks=282, passed=267, failed=15
- failure counts: {"retrieval_miss": 1, "evidence_conflict": 0, "format_error": 0, "gate_false_reject": 2, "timeout": 0, "wrong_answer": 11, "contract_misjudge": 0, "model_refusal": 1}
- top features: `failure:wrong_answer`=7, `tool:run_command:parse_or_execution_error`=4, `refusal`=3, `stage:gate`=2, `stage:gate_fallback`=2, `mode:fallback_or_refusal`=2, `failure:gate_false_reject`=2, `mode:sandbox_blocked`=2, `tool:run_python:sandbox_blocked`=1, `failure:retrieval_miss`=1
- selection rationale: sandbox/tool failure signals: sandbox_blocked=2, tool failures=8

Per-run evidence:
- hard_v1_224425: n=42, failed=4, success=90.48%, failures=gate_false_reject=1, wrong_answer=3
- hard2_cal1: n=42, failed=4, success=90.48%, failures=wrong_answer=4
- hard2_cal2: n=42, failed=5, success=88.10%, failures=retrieval_miss=1, wrong_answer=3, model_refusal=1
- heldout_latest: n=120, failed=2, success=98.33%, failures=gate_false_reject=1, wrong_answer=1
- ood_latest: n=36, failed=0, success=100.00%, failures=none

## Proposed change (which section, what text)

Append to `## steps`:
> When a sandboxed command or tool call fails, do not copy the error text as the answer; instead switch to a minimal standard-library Python script under the workspace, keep paths relative, avoid disallowed shell/network operations, and rerun to confirm the saved output before answering.

Append to `## anti_patterns`:
> - Do not paste sandbox/permission/tool error messages as the final answer, and do not retry the same blocked command unchanged; simplify to a safe standalone computation instead.

## Expected impact

- Addresses recurring sandbox/tool failure signals: sandbox_blocked=2, tool failures=8 across the evaluated runs without referencing any specific task, entity or answer.
- No new dependency and no change to prompts outside the skill playbook/synced fields.
- Validation chain required before adoption: `skill_lint`; `evals/run_eval.py` replay 11/11; heldout + OOD A/B
  (success rate must not drop by more than 0.5pt; otherwise rollback).

## Draft playbook

See `01_sandbox_tool_guard_playbook.md` (validated by `scripts/skill_lint.py`).
