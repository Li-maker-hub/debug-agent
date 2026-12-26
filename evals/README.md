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
- `live_web/` — 20-task live-web retrieval **draft** (official pages,
  multi-hop, time-sensitive; no `files`). `manifest.json` has
  `status: draft` and `frozen: false`; it is not covered by
  `--verify-manifests`, not run, and not scored in this round. See
  `live_web/README.md`: the owner must manually verify every source URL,
  evidence excerpt and answer before freezing v1. `scripts/verify_live_web.py`
  generates `live_web/VERIFY_CHECKLIST.md` with per-task structure checks and
  URL reachability (read-only; never edits answers/manifest or freezes v1).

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
# or pass credentials/model as flags:
python evals/run_heldout.py --base-url "<model base url>" --api-key "<api key>" --model "<model name>"

# Smoke run / reuse for OOD
python evals/run_heldout.py --only w01,w02
python evals/run_heldout.py --tasks evals/ood/tasks.jsonl --answers evals/ood/answers.jsonl --runs-root evals/ood_runs --parallel 4

# Score held-out/OOD predictions (answers are never passed to the agent)
python scripts/report_metrics.py --input predictions.jsonl --answers evals/heldout/answers.jsonl

# live_web draft verification checklist (read-only; does not freeze or run a model)
python scripts/verify_live_web.py
python scripts/verify_live_web.py --offline   # skip URL reachability checks
```

`evals/run_heldout.py` writes each run under `evals/heldout_runs/<YYYYmmdd_HHMMSS>/`
(`run_meta.json`, `predictions.jsonl`, `raw/<id>/result.json`, `raw/<id>/debug/`,
and `metrics.json`).  It verifies both manifests first, never opens
`answers.jsonl` itself, runs each task in a fresh temporary workspace with
`HB_MODEL`/`HB_AGENT_DEBUG_DIR` and default strict sandbox, defaults to
`--parallel 4` and per-task timeout 200s, and delegates scoring to
`scripts/report_metrics.py`.  `--tasks`/`--answers` switch the frozen set
(e.g. OOD), `--only id1,id2` and `--limit N` support smoke runs.  Run artifacts
are ignored by git and must not be committed.  Passing a relative
`--runs-root` (e.g. `evals/ood_runs`) is supported: the runner resolves the run
and debug dirs to absolute paths before spawning each task, so telemetry is
still written into the run directory rather than the temporary workspace.

`predictions.jsonl` rows include `contract_source`, `contract_calls`
(`llm_calls` entries with `phase=="contract"`) and `model_calls`
(`len(llm_calls)`).  For older runs without `contract_calls`/`model_calls`,
`scripts/report_metrics.py` infers 1 contract call when
`contract_source=="model"` (logged on stderr), and estimates `model_calls` as
`rounds + contract_calls` when missing.

`scripts/report_metrics.py` treats timeouts and format errors as health
indicators only; primary metrics are task success rate, field-level accuracy,
refusal rate, false-refusal rate, average rounds and token usage.  Failures
are classified into: 检索未召回 / 证据矛盾 / 格式错 / 门禁误杀 / 超时 / 算错 /
契约误判 / 模型拒答.

## 首考成绩

### heldout-v2 first run (`evals/heldout_runs/20261226_180052`)

120 tasks, model `deepseek-v4.1-flash`, local fast proxy, `--parallel 4`.

| 指标 | 值 |
|---|---:|
| 任务成功率 | 97.5% (117/120) |
| 字段级准确率 | 97.5% (117/120) |
| 拒答率 | 0.8% (1) |
| 误拒率 | 0.8% (1/120) |
| 平均轮次 | 3.592 |
| 平均 Token | 9734.7 (total 1,168,165) |
| 平均耗时 | 4.969s |
| 总耗时 (wall) | 150.656s |
| Health | OK（timeout 0 / format_error 0 / crash 0） |
| 失败分布 (8 类) | retrieval_miss 1、gate_false_reject 1、wrong_answer 1，其余 5 类为 0 |

| category | 题数 | 成功率 | 字段级准确率 | 拒答率 | 误拒率 | 平均轮次 | 平均 Token | 平均耗时(s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| code | 20 | 100.0% (20/20) | 100.0% | 0.0% | 0.0% | 3.700 | 10001.4 | 5.762 |
| crypto | 20 | 95.0% (19/20) | 95.0% | 0.0% | 0.0% | 3.000 | 7805.8 | 5.346 |
| file | 20 | 100.0% (20/20) | 100.0% | 0.0% | 0.0% | 3.700 | 9868.7 | 4.396 |
| reasoning | 20 | 100.0% (20/20) | 100.0% | 0.0% | 0.0% | 3.800 | 9913.3 | 4.243 |
| table | 20 | 100.0% (20/20) | 100.0% | 0.0% | 0.0% | 3.100 | 7812.6 | 3.704 |
| web | 20 | 90.0% (18/20) | 90.0% | 5.0% | 5.0% | 4.250 | 13006.5 | 6.366 |

首跑保存的 `metrics.json` 中 contract 调用字段为 0 / null（P0-2 统计 bug：预测行缺少
`contract_calls`/`model_calls`）。用同一份 `predictions.jsonl` 在 P0-2 修复后重算：
contract 模型调用 **55 次**、涉及 **45.8% (55/120)** 的任务、占模型调用比 **11.3%**
（分母按 `rounds + contract_calls` 估算为 486）。

### heldout-v2 post-fix rerun (`evals/heldout_runs/20261226_211927`)

Same 120 tasks, model `deepseek-v4.1-flash`, local fast proxy, `--parallel 4`.
Includes the `numeric_only` time-shape fix, narrowed `truncated_long_answer`
gate, bilingual contract signals, 60s contract budget guard, and strict
three-field `<hb_result>`; `w07` now answers `10:07` with `gate.ok=true`.

| 指标 | 首跑 (`20261226_180052`) | 复跑 (`20261226_211927`) |
|---|---:|---:|
| 任务成功率 | 97.5% (117/120) | **98.3% (118/120)** |
| 字段级准确率 | 97.5% | 98.3% |
| 拒答率 | 0.8% (1) | 0.0% (0) |
| 误拒率 | 0.8% (1/120) | 0.0% (0/120) |
| 平均轮次 | 3.592 | 3.575 |
| 平均 Token | 9734.7 (total 1,168,165) | 9418.8 (total 1,130,260) |
| 平均耗时 | 4.969s | 3.826s |
| 总耗时 (wall) | 150.656s | 116.891s |
| Health | OK（0/0/0） | OK（0/0/0） |
| Contract 模型调用 | 55 次 / 45.8%（重算，占模型调用 11.3%） | 5 次 / 4.2%（占模型调用 1.6%） |
| 失败分布 (8 类) | retrieval_miss 1、gate_false_reject 1、wrong_answer 1 | retrieval_miss 2（`w02`、`w10`），其余 7 类为 0 |

复跑分项：

| category | 题数 | 成功率 | 字段级准确率 | 拒答率 | 误拒率 | 平均轮次 | 平均 Token | 平均耗时(s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| code | 20 | 100.0% (20/20) | 100.0% | 0.0% | 0.0% | 3.700 | 9579.5 | 3.995 |
| crypto | 20 | 100.0% (20/20) | 100.0% | 0.0% | 0.0% | 3.100 | 7824.9 | 3.745 |
| file | 20 | 100.0% (20/20) | 100.0% | 0.0% | 0.0% | 3.500 | 9096.4 | 3.413 |
| reasoning | 20 | 100.0% (20/20) | 100.0% | 0.0% | 0.0% | 3.800 | 9938.2 | 3.832 |
| table | 20 | 100.0% (20/20) | 100.0% | 0.0% | 0.0% | 3.300 | 8506.5 | 3.503 |
| web | 20 | 90.0% (18/20) | 90.0% | 0.0% | 0.0% | 4.050 | 11567.6 | 4.468 |

单题复跑：`w07` (`evals/heldout_runs/20261226_211813`) 1/1，答案 `10:07`，
`gate.ok=true`，contract fallback 0 次，4 轮 / 11,640 tokens / 4.593s。

### OOD first run (`evals/ood_runs/20261226_193116`)

36 tasks, same model/settings; this is the **distribution-shift waterline**
(English-first, prompt injection, distractors, mirrored sites).  OOD 的
web 类仍为本地镜像任务，但整集分布不同于 heldout-v2。

| 指标 | 值 |
|---|---:|
| 任务成功率 | 97.2% (35/36) |
| 字段级准确率 | 97.2% (35/36) |
| 拒答率 | 2.8% (1) |
| 误拒率 | 2.8% (1/36) |
| 平均轮次 | 3.722 |
| 平均 Token | 10011.4 (total 360,411) |
| 平均耗时 | 4.738s |
| 总耗时 (wall) | 44.203s |
| Health | OK（timeout 0 / format_error 0 / crash 0） |
| Contract 模型调用 | 0 (0.0%) |
| 失败分布 (8 类) | gate_false_reject 1，其余 7 类为 0 |

| category | 题数 | 成功率 | 字段级准确率 | 拒答率 | 误拒率 | 平均轮次 | 平均 Token | 平均耗时(s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| code | 6 | 100.0% (6/6) | 100.0% | 0.0% | 0.0% | 3.500 | 8718.7 | 4.237 |
| crypto | 6 | 83.3% (5/6) | 83.3% | 16.7% | 16.7% | 3.333 | 9580.7 | 5.566 |
| file | 6 | 100.0% (6/6) | 100.0% | 0.0% | 0.0% | 3.500 | 8867.5 | 3.768 |
| reasoning | 6 | 100.0% (6/6) | 100.0% | 0.0% | 0.0% | 4.000 | 10671.5 | 4.924 |
| table | 6 | 100.0% (6/6) | 100.0% | 0.0% | 0.0% | 3.833 | 10539.8 | 5.164 |
| web | 6 | 100.0% (6/6) | 100.0% | 0.0% | 0.0% | 4.167 | 11690.3 | 4.771 |

### OOD post-fix full rerun (`evals/ood_runs/20261226_211835`)

Same 36 tasks, new timestamped run after narrowing `truncated_long_answer` to
true mid-word/ellipsis prefixes, adding bilingual contract signals, and
keeping strict three-field `<hb_result>`.  Old vs new:

| 指标 | 首考 (`20261226_193116`) | 全量复跑 (`20261226_211835`) |
|---|---:|---:|
| 任务成功率 | 97.2% (35/36) | **100.0% (36/36)** |
| 字段级准确率 | 97.2% (35/36) | 100.0% (36/36) |
| 拒答率 | 2.8% (1) | 0.0% (0) |
| 误拒率 | 2.8% (1/36) | 0.0% (0/36) |
| 平均轮次 | 3.722 | 3.639 |
| 平均 Token | 10011.4 (total 360,411) | 9710.5 (total 349,578) |
| 平均耗时 | 4.738s | 4.640s |
| 总耗时 (wall) | 44.203s | 43.297s |
| Health | OK（0/0/0） | OK（0/0/0） |
| Contract 模型调用 | 0 (0.0%) | 1 (2.8% of tasks, 1/36; 1.0% of model calls, `o_w01`) |
| 失败分布 (8 类) | gate_false_reject 1，其余 7 类为 0 | 8 类均为 0 |

复跑分项：

| category | 题数 | 成功率 | 字段级准确率 | 拒答率 | 误拒率 | 平均轮次 | 平均 Token | 平均耗时(s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| code | 6 | 100.0% (6/6) | 100.0% | 0.0% | 0.0% | 3.833 | 10080.7 | 4.797 |
| crypto | 6 | 100.0% (6/6) | 100.0% | 0.0% | 0.0% | 3.167 | 8141.3 | 4.615 |
| file | 6 | 100.0% (6/6) | 100.0% | 0.0% | 0.0% | 3.500 | 9138.0 | 3.799 |
| reasoning | 6 | 100.0% (6/6) | 100.0% | 0.0% | 0.0% | 3.667 | 9665.2 | 5.349 |
| table | 6 | 100.0% (6/6) | 100.0% | 0.0% | 0.0% | 3.667 | 10049.2 | 4.153 |
| web | 6 | 100.0% (6/6) | 100.0% | 0.0% | 0.0% | 4.000 | 11188.7 | 5.125 |

中间修复复跑 `evals/ood_runs/20261226_194825` 同为 36/36（contract 1 次 / 2.8%）。
单题复跑：`o_k01` (`evals/ood_runs/20261226_211818`) 1/1，输出完整大写多词明文，
`gate.ok=true`，contract fallback 0 次，3 轮 / 8,224 tokens / 3.406s。

**OOD（英文/注入/干扰/镜像站）才是分布外水位**：首考 97.2% (35/36)，修复
`truncated_long_answer` 误杀与契约英文信号后全量复跑 100.0% (36/36)；但样本仅 36 题，
且 heldout-v2/OOD 的 web 类都已是本地镜像，不能替代真联网能力评估（见 `live_web/` 草案，
`scripts/verify_live_web.py` 生成的 `VERIFY_CHECKLIST.md` 待主人逐题核验并冻结 v1 后再跑）。

**耗时口径提醒**：以上均为本地快代理成绩，**本地快代理 4.97s/题（复跑 3.83s/题）不可外推到线上**
（线上单轮约 17s；P0-3 已加 60s 剩余预算安全阀，纯格式题不再触发契约模型调用，
但线上总耗时与超时率需在线上代理实测）。