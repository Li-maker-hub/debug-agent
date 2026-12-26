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

# Score held-out/OOD predictions (answers are never passed to the agent)
python scripts/report_metrics.py --input predictions.jsonl --answers evals/heldout/answers.jsonl
```

`scripts/report_metrics.py` treats timeouts and format errors as health
indicators only; primary metrics are task success rate, field-level accuracy,
refusal rate, false-refusal rate, average rounds and token usage.  Failures
are classified into: 检索未召回 / 证据矛盾 / 格式错 / 门禁误杀 / 超时 / 算错 /
契约误判 / 模型拒答.