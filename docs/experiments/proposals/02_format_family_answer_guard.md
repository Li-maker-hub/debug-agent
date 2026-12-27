# Proposal 02: crypto_cipher playbook update

- generated_at: 20261227_121500
- source miner: `evals/diagnostics/failure_miner_20261227_121420.json`
- target skill: `skills/crypto_cipher/playbook.md` + synced five fields of `skills/crypto_cipher/skill.json`
- target sections: `## steps` (append 1 generic step), `## anti_patterns` (append 1 generic anti-pattern)

## Evidence (from failure_miner)

- aggregate: runs=5, tasks=282, passed=267, failed=15
- failure counts: {"retrieval_miss": 2, "evidence_conflict": 0, "format_error": 0, "gate_false_reject": 1, "timeout": 0, "wrong_answer": 11, "contract_misjudge": 0, "model_refusal": 1}
- top features: `failure:wrong_answer`=7, `tool:run_command:parse_or_execution_error`=3, `refusal`=2, `mode:sandbox_blocked`=2, `failure:retrieval_miss`=2, `stage:gate`=1, `stage:gate_fallback`=1, `mode:fallback_or_refusal`=1, `failure:gate_false_reject`=1, `tool:run_python:sandbox_blocked`=1
- selection rationale: wrong_answer format family: whitespace=2, format=2, format_family=4/7 classified wrong answers

Per-run evidence:
- hard_v1_224425: n=42, failed=4, success=90.48%, failures=gate_false_reject=1, wrong_answer=3
- hard2_cal1_002052: n=42, failed=4, success=90.48%, failures=wrong_answer=4
- hard2_cal2_002701: n=42, failed=5, success=88.10%, failures=retrieval_miss=1, wrong_answer=3, model_refusal=1
- heldout_latest: n=120, failed=2, success=98.33%, failures=retrieval_miss=1, wrong_answer=1
- ood_latest: n=36, failed=0, success=100.00%, failures=none

## Proposed change (which section, what text)

Append to `## steps`:
> Before submitting the final answer, emit only the requested answer string: strip Python bytes/quote wrappers and explanatory prose, keep exactly the spacing/case/format wording required by the task (including single spaces between words), and verify the final string with a small assertion against the requested shape.

Append to `## anti_patterns`:
> - Do not return a Python repr, an explanatory sentence, extra wrapper text, or missing/spaced-out words instead of the exact final answer string requested.

## Expected impact

- Addresses recurring wrong_answer format family: whitespace=2, format=2, format_family=4/7 classified wrong answers across the evaluated runs without referencing any specific task, entity or answer.
- No new dependency and no change to prompts outside the skill playbook/synced fields.
- Validation chain required before adoption: `skill_lint`; `evals/run_eval.py` replay 11/11; heldout + OOD A/B
  under the updated decision rule: rollback if `--repeat 2` mean drop >0.5pt, OR single-run drop >1 task
  (>0.83pt at n=120) with OOD not improving/dropping; a single-run 1-task difference requires one
  `--repeat` rerun before adjudication.
- Adoption gate (updated 2026-12-27): adopt only when results do not regress AND either (a) a measurable
  gain is observed on heldout/OOD or another tracked metric, or (b) a risk rationale is written down and
  the decision is tagged `[observe]` for next-round recheck. Zero-gain adopts are marked `[observe]`
  and added to the "Next-round review checklist".

## Decision record (2026-12-27)

- Decision: **adopt [observe]** — heldout 118/120 → 118/120, OOD 36/36 → 36/36 (0pt gain; no regression).
- Evidence of no-regression: replay 11/11; skill_lint 0 errors; heldout/OOD deltas 0pt.
- Risk rationale: generic format/whitespace guidance only touches the crypto_cipher playbook and synced
  skill.json fields; no prompt/runtime changes, no task-specific content.
- `[observe]`: re-run heldout/OOD in the next balance-available round and keep/rollback per the rollback
  threshold (repeat-2 mean drop >0.5pt, or single-run >1-task drop with OOD not improving).

## Draft playbook

See `02_format_family_answer_guard_playbook.md` (validated by `scripts/skill_lint.py`).
