# Evals

Three complementary evaluation assets:

- `cases/` — offline end-to-end replay regression suite (`python evals/run_eval.py`).
  It currently has 11 cases: 3 small handwritten smoke cases plus 8 cases
  converted from real successful runs with frozen model outputs (sanitized:
  no local filesystem paths or API keys; only prompts, task input files,
  scripted model replies, expected answers and a relative provenance label
  are kept).  Token usage in converted trace cases is estimated from text
  length because the original traces did not store provider usage.
- `heldout/` — 120-task frozen held-out set (6 categories x 20) with answers
  in a separate file.  Read `heldout/README.md` before use: freeze first, tune
  blind, score only after the full run.
- `ood/` — 36-task English-first distribution-shift set with shifted sites,
  multi-hop chains, distractors and prompt-injection payloads.  See
  `ood/README.md`.

## Commands

```powershell
# Offline replay regression suite (expected: 11/11 passed)
python evals/run_eval.py

# Primary metrics + health + 8-class failure report for the replay run
python scripts/report_metrics.py --input evals/report.json

# Verify frozen heldout/OOD manifests before running
python scripts/report_metrics.py --verify-manifests

# Real-model run on frozen heldout-v2 (reads only tasks.jsonl; scoring uses --answers)
$env:BASE_URL = "<model base url>"
$env:API_KEY = "<api key>"
$env:HB_MODEL = "<model name>"
python evals/run_heldout.py

# Smoke run / reuse for OOD
python evals/run_heldout.py --only w01,w02
python evals/run_heldout.py --tasks evals/ood/tasks.jsonl --answers evals/ood/answers.jsonl --runs-root evals/ood_runs

# Score held-out/OOD predictions (answers are never passed to the agent)
python scripts/report_metrics.py --input predictions.jsonl --answers evals/heldout/answers.jsonl
```

`evals/run_heldout.py` writes each run under `evals/heldout_runs/<YYYYmmdd_HHMMSS>/`
(`run_meta.json`, `predictions.jsonl`, `raw/<id>/result.json`, `raw/<id>/debug/`,
and `metrics.json`).  It verifies both manifests first, never opens
`answers.jsonl` itself, runs each task in a fresh temporary workspace with
`HB_MODEL`/`HB_AGENT_DEBUG_DIR` and default strict sandbox, defaults to
`--parallel 4` and per-task timeout 200s, and delegates scoring to
`scripts/report_metrics.py`.  `--tasks`/`--answers` switch the frozen set
(e.g. OOD), `--only id1,id2` and `--limit N` support smoke runs.  Run artifacts
are ignored by git and must not be committed.

`scripts/report_metrics.py` treats timeouts and format errors as health
indicators only; primary metrics are task success rate, field-level accuracy,
refusal rate, false-refusal rate, average rounds and token usage.  Failures
are classified into: 检索未召回 / 证据矛盾 / 格式错 / 门禁误杀 / 超时 / 算错 /
契约误判 / 模型拒答.