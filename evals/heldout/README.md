# Held-out frozen evaluation set (heldout-v2)

120 original tasks covering six categories, 20 per category: `web`, `table`,
`code`, `crypto`, `file`, `reasoning`.  This set is independent of the
development cases and is meant to measure generalization without leaking
individual answers into tuning.  In **heldout-v2**, all 20 `web` tasks were
replaced with local mirrored-HTML tasks stored in each task's `files` map
(under `site/...`): answers cannot be answered from memory and require opening
and reading the workspace pages. The other 100 tasks are unchanged from v1.

## Freeze policy (先冻结再调，调完才看分)

1. **Freeze first.** Do not edit `tasks.jsonl`, `answers.jsonl` or
   `manifest.json` after freezing.  If a task is found to be ambiguous, do not
   patch v1 in place: record the issue, keep v1 untouched, and start a new
   version (`heldout-v2`) with a new manifest and hashes.
2. **Tune blind.** During development only read `tasks.jsonl` (prompt + task
   metadata).  Never open or grep `answers.jsonl` while writing prompts,
   playbooks, or code.
3. **Score after the full run.** Run the complete 120-task batch first, then
   grade the finished predictions against `answers.jsonl` with
   `scripts/report_metrics.py`.  Read aggregate metrics; do not cherry-pick
   individual task failures as new prompt rules.
4. **Re-freeze on any change to the set.** Any edit to tasks or answers
   invalidates the hashes below and the version number must be bumped.

## Files and isolation

- `tasks.jsonl` — one JSON object per line, containing only:
  `id`, `category`, `prompt`, `difficulty`, and optional `files` (relative
  workspace paths mapped to file contents; used by `file` tasks and all v2
  `web` local-mirror tasks).  No answers,
  grader fields, or ground truth are present.
- `answers.jsonl` — ground truth kept in a separate file, one line per task
  with `id`, `category`, plus grading spec fields such as `answer`, `grader`
  (`exact` / `numeric` / `regex` / `set`), `accept`, `tolerance`, or
  `fields` for multi-field answers.  Never mount this file into the agent
  workspace or include it in a prompt.
- `manifest.json` — version, freeze date, category counts, SHA-256 hashes,
  and freeze policy.

## Verify the freeze

```powershell
python scripts/report_metrics.py --verify-manifests
```

Expected hashes:

- `tasks.jsonl`: `2b2c6fd8e559362e2b2eed397d06b5364a57ed04078c79ef5e1818f5aaf63b1e`
- `answers.jsonl`: `b835692976664ec9c4686bc51bf2ec6c9628d77921a4d44744c01f60d6724553`

## Scoring

Write predictions as JSONL (`id`, `answer`, optional `rounds`/`tokens`), then:

```powershell
python scripts/report_metrics.py --input predictions.jsonl --answers evals/heldout/answers.jsonl
```

Primary metrics are task success rate, field-level accuracy, refusal rate,
false-refusal rate, average rounds and tokens.  Timeouts/format errors are
reported separately as health counters, and failures are bucketed into the
eight taxonomy classes.