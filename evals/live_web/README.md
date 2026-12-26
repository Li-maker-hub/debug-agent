# live_web — live-web retrieval draft set

This directory contains a **20-task draft** for a future live-web evaluation
set. It is **not frozen, not run, and not scored** in this round.

- `tasks.jsonl` — 20 task prompts (`id`, `category`, `prompt`, `difficulty`,
  `tags`), all corresponding to facts that require live `web_search` /
  `web_fetch` of official pages (multi-hop, time-sensitive, or both). No
  `files` are attached; these tasks cannot be answered from a local mirror.
- `draft_answers.md` — one section per task with the draft answer, source
  URL(s), evidence excerpt, and manual verification steps.
- `manifest.json` — draft manifest (`status: "draft"`, `"frozen": false`);
  it is intentionally excluded from `scripts/report_metrics.py --verify-manifests`.

## Freeze policy for this draft

1. **Draft only.** The owner must manually open every source URL, verify the
   quoted evidence and answer, re-check time-sensitive values on the freeze
   date, and then explicitly freeze a v1 (answers moved to a separate frozen
   `answers.jsonl`, manifest updated to `frozen: true` with SHA-256 hashes).
2. **Not scored this round.** Do not pass this directory to
   `evals/run_heldout.py` for official scores until v1 is frozen. These 20
   tasks are not included in heldout-v2 or OOD results.
3. **Versioning.** Any edit to prompts, answers, or snapshot dates bumps the
   version and invalidates the draft manifest hash.