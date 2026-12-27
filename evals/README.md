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

# Smoke run / reuse for OOD / stability repeat runs
python evals/run_heldout.py --only w01,w02
python evals/run_heldout.py --repeat 2
python evals/run_heldout.py --tasks evals/ood/tasks.jsonl --answers evals/ood/answers.jsonl --runs-root evals/ood_runs --parallel 4 --repeat 2

# Aggregate mean/std/min-max across runs (accepts run dirs, metrics.json, or globs)
python scripts/aggregate_runs.py evals/heldout_runs/20261226_214000 evals/heldout_runs/20261226_214156 --out aggregate.json

# Read-only contract fallback audit for one run (writes contract_audit.md/.json under the run dir)
python scripts/contract_audit.py evals/heldout_runs/20261226_214156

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

`--repeat N` runs the whole set N times sequentially, always creating a fresh
timestamped run directory per repeat (with `repeat_index`/`repeat_total` in
`run_meta.json`); existing run directories are never overwritten.  The runner
reads each task's debug summary `gate` to populate `model_unavailable` and
`submission_blocked`, synthesizes the legacy `error` protocol when
`<hb_result>` has no error, and falls back to the old logic with a warning if
a summary is missing; health/API-unavailable alerts therefore stay active.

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

### 稳定性复跑（`--repeat 2`，2026-12-26 收尾轮）

同一代码、本地快代理、`--parallel 4`；每个 repeat 写入新时间戳目录，不覆盖旧 run。
样本标准差使用 `ddof=1`（单次为 0），由 `scripts/aggregate_runs.py` 计算。

- heldout #1：`evals/heldout_runs/20261226_214000` — 116/120（96.7%）
- heldout #2：`evals/heldout_runs/20261226_214156` — 117/120（97.5%）
- OOD #1：`evals/ood_runs/20261226_213828` — 36/36（100.0%）
- OOD #2：`evals/ood_runs/20261226_213906` — 36/36（100.0%）

| 指标 | heldout mean ± std | heldout min–max | OOD mean ± std | OOD min–max |
|---|---:|---:|---:|---:|
| task_success_rate | 97.08% ± 0.59% | 96.67%–97.50% | 100.00% ± 0.00% | 100.00%–100.00% |
| task_successes | 116.50 ± 0.71 | 116–117 | 36.00 ± 0.00 | 36–36 |
| avg_rounds | 3.5205 ± 0.0530 | 3.4830–3.5580 | 3.6945 ± 0.0389 | 3.6670–3.7220 |
| avg_tokens | 9,248.10 ± 193.89 | 9,111.00–9,385.20 | 9,870.35 ± 119.01 | 9,786.20–9,954.50 |
| avg_elapsed_s | 3.825s ± 0.052s | 3.788s–3.862s | 4.279s ± 0.218s | 4.125s–4.434s |
| wall_time_s | 116.516s ± 0.619s | 116.078s–116.953s | 39.695s ± 2.530s | 37.906s–41.484s |
| contract_model_calls | 5.00 ± 0.00 | 5–5 | 1.00 ± 0.00 | 1–1 |
| contract_call_task_ratio | 4.17% ± 0.00% | 4.17%–4.17% | 2.78% ± 0.00% | 2.78%–2.78% |

逐次分项成功率（heldout；OOD 两次 6 类全部 6/6）：

| category | heldout #1 | heldout #2 | heldout mean ± std |
|---|---:|---:|---:|
| code | 20/20 | 20/20 | 100.00% ± 0.00% |
| crypto | 20/20 | 20/20 | 100.00% ± 0.00% |
| file | 20/20 | 19/20 | 97.50% ± 3.54% |
| reasoning | 19/20 | 20/20 | 97.50% ± 3.54% |
| table | 20/20 | 20/20 | 100.00% ± 0.00% |
| web | 17/20 | 18/20 | 87.50% ± 3.54% |

逐次失败题与波动说明：
- heldout #1 (116/120)：`w04` “8 月 18 日”、`w10` “5 月 1 日”、`w15` 341.0（期望 328.5，wrong_answer）、`r08` “取到红球的概率是 2/5”（期望 2/5）；失败分类 retrieval_miss 3、wrong_answer 1。
- heldout #2 (117/120)：`w04`、`w10`、`f05`（fallback_abstain，gate_false_reject）；失败分类 retrieval_miss 2、gate_false_reject 1。
- 与基线 `20261226_211927`（118/120，失败 `w02` “1911 沈岚”、`w10`）相比，两次新跑差 1 题、与基线差 1–2 题；`w02` 在新两次均答对 `1911 沈`，`w10` 三次均因空格格式判错；`w04`/`w15`/`r08`/`f05` 为输出空格、措辞、计算或门禁采样波动，不是代码回归（本轮未改解题逻辑或 grader）。健康检查全部 OK，timeout/format_error/crash 均为 0。

**评测口径（w17 / w02）**：
- `w17` 题面明确要求“只输出数字”；按题面口径 `27.5%` 属格式不合规，但现行 numeric grader 会剥离末尾 `%`（`_as_number`），因此 heldout #1 的 `27.5%` 被当前 `report_metrics.py` 判为正确。numeric 口径未改；T7 只对 exact/accept/set 做通用归一。旧 run 的原始 `metrics.json` 保留，重算写入 `metrics.recheck.json`；严格格式判定以题面约束和 health/格式口径为准。
- `w02` 题面问“首席制图员的姓氏”，答“1911 沈岚”属**输出粒度误差（姓氏题答全名）**，判错合理，不改答案与 `accept`。

**契约 fallback 审计**：`scripts/contract_audit.py` 只读扫描 `raw/*/result.json`，输出 `contract_audit.md` 与 `contract_audit.json` 到 run 目录。heldout #2：115 道 fallback 中 114 道题面含显式格式词（99.13%，均为“只输出”），debug contract 全部为 `mode=concise`（114 道 `explicit_concise=true`、67 道 `numeric_only=true`）；OOD #2：35 道 fallback 中 31 道含 `Output only`（88.57%），全部 `mode=concise`（31 道 `explicit_concise`、19 道 `numeric_only`）。结论：低契约模型调用率（4.17% / 2.78%）是 fallback 确定性 contract 已足够承接短格式/单值题，**未见明显信号漏触发**；未修改 `contract_needs_model`。

**live_web 草案状态**：`evals/live_web/` 仍为 `status: draft`、`frozen: false`，未冻结、未跑模型、不计分。`VERIFY_CHECKLIST.md` 重新生成后 24/26 条来源 URL 返回 HTTP 2xx；IMF 403、BLS ReadTimeout 两条在对应题下以 ⚠️ 标出“待主人人工打开确认/替换来源”，并记录 HTTP 状态 / 最终 URL / 错误类型 detail；待主人逐题核验后再冻结 v1。

### Phase 1：Plan → Execute → Verify（2026-12-26 新 run）

默认配置（不设 Phase 1 新 env，保持基线行为）与全开配置（`HB_PLAN=1 HB_VERIFY=1 HB_REFLECTION=1`）分别实跑，均写入新时间戳目录：

| 集合 / 配置 | run 目录 | 成功率 | 平均轮次 | 平均 Token | 平均耗时 | 总耗时 (wall) | Contract |
|---|---|---:|---:|---:|---:|---:|---:|
| heldout 基线复跑 | `heldout_runs/20261226_211927` | 118/120 (98.3%) | 3.575 | 9,418.8 | 3.826s | 116.891s | 5 / 4.2% |
| heldout Phase 1 默认 | `heldout_runs/20261226_221926` | **119/120 (99.2%)** | 3.533 | 9,296.3 | 3.878s | 117.640s | 5 / 4.17% |
| heldout Phase 1 全开 | `heldout_runs/20261226_222242` | 116/120 (96.7%) | 3.567 | 10,134.2 | 6.363s | 197.828s | 5 / 4.17% |
| OOD 基线复跑 | `ood_runs/20261226_211835` | 36/36 (100.0%) | 3.639 | 9,710.5 | 4.640s | 43.297s | 1 / 2.78% |
| OOD Phase 1 默认 | `ood_runs/20261226_222143` | **36/36 (100.0%)** | 3.667 | 9,848.0 | 4.342s | 41.078s | 1 / 2.78% |
| OOD Phase 1 全开 | `ood_runs/20261226_222717` | **36/36 (100.0%)** | 3.778 | 10,935.1 | 6.631s | 63.641s | 1 / 2.78% |

- heldout 默认唯一失败 `w10`（“5 月 1 日”空格格式，`retrieval_miss`），Health 0/0/0；OOD 默认与全开 8 类失败全 0。
- 全开 heldout 失败：`w02`（“1911 沈岚”全名）、`w15`（341.0≠328.5）、`k08`（明文被去掉空格）、`r08`（带解释的“取到红球的概率是 2/5”）；全开平均 Token +9.0%、平均耗时 +64.0%（多一次 planner 调用），不设为默认。
- 触发统计：默认 heldout plan 0 / verify 4（warnings，全部 pass）/ reflection 0 / samples 未启用，OOD plan 0 / verify 1；全开 heldout plan model 115 + fallback 5 / verify 4 / reflection 0，OOD plan model 34 + fallback 2 / verify 1。两套冻结集当前均被 `score_task` 判为 `simple`，故 verifier 与 hard Best-of-N 的真实评测触发很少，留给 Phase 2 hard-v1 验证。
- 通用加固：planner 曾将 `10*2+20*3+30*5` 误算为 220 并注入 plan，导致 `o_t04` 答 22；`PLANNER_PROMPT` 已通用禁止预计算/写入最终数值，修复后 OOD 默认与全开均 36/36（事故 run：`ood_runs/20261226_221016`，35/36）。

### Phase 2：hard-v1、grader 归一与稳定性补齐（2026-12-26）

命令：

```powershell
python scripts/report_metrics.py --verify-manifest evals/hard
python scripts/label_distribution.py evals/hard --min-medium-hard 0.5
python evals/run_heldout.py --tasks evals/hard/tasks.jsonl --answers evals/hard/answers.jsonl --runs-root evals/hard_runs
python scripts/aggregate_runs.py evals/heldout_runs/20261226_224503 evals/heldout_runs/20261226_224704 --answers evals/heldout/answers.jsonl --out evals/heldout_runs/repeat2_aggregate.json
```

**hard-v1 冻结卷与基线**（42 题 = 6 类 × 7，详见 `hard/README.md`、`hard/draft_answers.md`、`hard/manifest.json`）：

| 指标 | hard-v1 基线 `hard_runs/20261226_224425` |
|---|---:|
| 任务成功率 | **90.5% (38/42)** |
| 字段级准确率 | 90.5% |
| 平均轮次 / Token / 耗时 | 5.929 / 29,641.3 / 19.752s |
| wall / Contract | 247.703s / 41 次（97.6% task ratio） |
| 分项 | web 6/7、table 6/7、code 7/7、reasoning 7/7、crypto 5/7、file 7/7 |
| 失败题 | `h_w05` 拒答、`h_t05` 3.58≠14.25、`h_k04` 反向明文、`h_k07` 少空格 |
| Phase 1 触发 | plan 42（model 39 / fallback 3）、verify 42（pass 41 / invalid 1）、samples 0、routing 0 |

> 目标基线 40–70% **未达成**（实测 90.5%）。按“先冻结再跑、冻结后不改”，不改 `evals/hard/` 原地调题；作为风险记录，后续另起版本或增加更难任务再压低基线。`score_task` label 分布：medium 42/42（100%），hard 0，simple 0（`hard/label_distribution.json`）。

**T7 通用归一与历史重算**：`report_metrics.py` exact/accept/set 比较前做 NFKC、空白折叠、CJK 空格去除、首尾标点去除（`8 月 18 日` == `8月18日`），保留大小写与 numeric 原口径。历史 run 重算写入 `metrics.recheck.json`（不覆盖 `metrics.json`），8 个 run 分数提升：heldout 180052 117→118、211927 118→119、214000 116→118、214156 117→119、220532 3→4、220551 119→120、221427 117→118、221926 119→120；222242 保持 116/120；OOD 历史 run 不变。

**T8 稳定性复跑（新时间戳目录）**：

| 指标 | heldout #1 `20261226_224503` | heldout #2 `20261226_224704` | heldout mean±std | OOD #1 `20261226_224927` | OOD #2 `20261226_225010` | OOD mean±std |
|---|---:|---:|---:|---:|---:|---:|
| 任务成功率 | 100.0% (120/120) | 97.5% (117/120) | **98.75% ± 1.77%** | 97.2% (35/36) | 100.0% (36/36) | **98.61% ± 1.97%** |
| 平均轮次 | 3.592 | 3.542 | 3.5670 ± 0.0354 | 3.806 | 3.694 | 3.7500 ± 0.0792 |
| 平均 Token | 9,503.7 | 9,432.5 | 9,468.10 ± 50.35 | 10,609.4 | 9,955.5 | 10,282.45 ± 462.38 |
| 平均耗时 | 3.913s | 3.985s | 3.949s ± 0.051s | 4.543s | 4.233s | 4.388s ± 0.219s |
| 总耗时 (wall) | 120.906s | 120.282s | 120.594s ± 0.441s | 42.781s | 40.313s | 41.547s ± 1.745s |
| 触发（plan/verify/samples/routing） | 0 / 4 / 0 / 0 | 0 / 5 / 0 / 0 | — | 0 / 2 / 0 / 0 | 0 / 1 / 0 / 0 | — |

不稳定题（两次成功判定不一致，`aggregate_runs.py --answers`）：
- heldout（3 道）：`k10`（`SILENT STARS APPEAR ABOVE THE DESERT` vs `SILENT STARTS ...`）、`f04`（`4` vs `无法确定`）、`w15`（`328.5` vs `341.0`）。聚合：`heldout_runs/repeat2_aggregate.json`。
- OOD（1 道）：`o_f05`（`Unable to determine.` vs `6`）。聚合：`ood_runs/repeat2_aggregate.json`。
- 说明：新 grader 归一后 heldout 两次达到了 100% 与 97.5%，波动来自单题输出/门禁采样（尤其 `k10` 拼写与 `w15` 计算）；样本量仅 2 次，std 仅供参考。

**reviewer 指标补齐**：`report_metrics.py` 输出 `phase1`（plan_sources / verify_verdicts / corrected_used / samples / routing_tiers / routed_models / model_usage_by_model）、`by_difficulty`、`by_category_difficulty`（从 answers 同目录 tasks.jsonl 读取 difficulty，可用 `--tasks` 覆盖）；`aggregate_runs.py` 支持双维度 mean±std 与 `--answers` 不稳定题清单；`run_heldout.py` 的 `score_run` 改为传整个 run 目录，后续新 run 的 `metrics.json` 自带 Phase 1 信号与 difficulty 维度。

### Phase 2 收尾：hard-v1 四组消融（P0-A，2026-12-26）

命令（每组独立新时间戳目录，`HB_SAMPLES=1 HB_MODEL_ROUTING=0`，实际通过本地 gateway wrapper 跑 42 题）：

```powershell
$env:HB_SAMPLES='1'; $env:HB_MODEL_ROUTING='0'
# G1/G2/G3/G4 分别设置 HB_PLAN / HB_VERIFY / HB_REFLECTION
python run_real_eval.py --tasks evals/hard/tasks.jsonl --answers evals/hard/answers.jsonl --runs-root evals/hard_runs
```

| 组 | 配置 | run 目录 | 成功率（总） | web / table / code / reasoning / crypto / file | 平均轮次 | 平均 Token | 总 Token | 平均耗时 | wall | plan 来源 | verify | reflection | gate 失败 |
|---|---|---|---:|---|---:|---:|---:|---:|---:|---|---|---:|---:|
| G1 baseline | `HB_PLAN=0 HB_VERIFY=0 HB_REFLECTION=0` | `hard_runs/20261226_230012` | **39/42 = 92.86%** | 6 / 6 / 7 / 7 / 6 / 7 (每类 /7) | 5.881 | 26,906.2 | 1,130,060 | 15.238s | 214.954s | disabled:42 | skipped 42 | 0 | 1 |
| G2 Plan | `HB_PLAN=1 HB_VERIFY=0 HB_REFLECTION=0` | `hard_runs/20261226_230348` | **40/42 = 95.24%** | 7 / 6 / 7 / 7 / 6 / 7 | 6.429 | 32,449.2 | 1,362,868 | 19.314s | 228.297s | model:42 | skipped 42 | 0 | 0 |
| G3 Verify | `HB_PLAN=0 HB_VERIFY=1 HB_REFLECTION=1` | `hard_runs/20261226_230737` | **37/42 = 88.10%** | 6 / 6 / 7 / 7 / 5 / 6 | 5.929 | 29,044.4 | 1,219,863 | 18.008s | 231.812s | disabled:42 | 42（pass 41 / invalid 1；corrected_used 0） | 2 | 1 |
| G4 全开 | `HB_PLAN=1 HB_VERIFY=1 HB_REFLECTION=1` | `hard_runs/20261226_231130` | **40/42 = 95.24%** | 6 / 6 / 7 / 7 / 7 / 7 | 5.833 | 30,118.3 | 1,264,970 | 20.836s | 257.969s | model:38 / fallback:4 | 42（pass 40 / invalid 2；corrected_used 0） | 2 | 1 |

- **失败题**：G1 `h_k04,h_t05,h_w05`；G2 `h_k07,h_t05`；G3 `h_f03,h_k04,h_k07,h_t05,h_w05`；G4 `h_t05,h_w05`。
- **成本（G4 vs G1）**：总 Token **+11.94%**（+134,910）、平均耗时 **+36.7%**、wall **+20.0%**；G2 单独 Plan 平均 Token +20.6%、平均耗时 +26.7%。
- **结论（如实）**：G4 相对 G1 仅 **+1 题（+2.38pt）**，存在单次采样波动（默认配置 run `20261226_224425` 为 38/42，G1 为 39/42）；当前 hard-v1 上 **Plan/Verify 架构增益未稳定显现**。G2 +1、G3 -2（新增 `h_f03` 失败）、G4 +1；Verifier 在 G3/G4 全部 pass/invalid，`corrected_used=0`。不把该 +1 题当作能力提升宣传。

**P0-B 箭头式数值归一与 h_k07 核查**：
- `dsh/agent_contract.py` 增加 `prompt_requires_arrow_output` / `is_arrow_numeric_like` / `normalize_arrow_numeric_answer`，`dsh/loop.py` 在 `_submit_gate` 对 `numeric_only` 候选先归一（`甲->3.5`→`3.5`、`x=>1,234`→`1,234`，多箭头取最后段），原候选保留、`gate_report.arrow_numeric_normalized=true`。若题面明确要求箭头输出格式（如 `h_w05` 题面写“输出格式为‘原值→更正后数值’…只输出这一项”，冻结答案为 `172→156`），保留箭头数值对并由 `numeric_only` 校验接受（`arrow_format_required=true`），避免机械取右侧得到 `156` 与冻结答案冲突。
- `h_w05 --only` 复跑 run `hard_runs/20261226_231824`：1/1 通过、答案 `172→156`、`gate.ok=true`。
- `h_k07` 题面要求“大写，单词间单个空格”，baseline 输出 `NORTHGATE` 属模型格式错误；不改 grader/answers。

**P0-C Verifier 抓错离线诊断**：
- 新增 `scripts/verifier_probe.py`（温度 0、单次、只调 `VERIFIER_PROMPT`，不跑整卷）与 `tests/test_verifier_probe.py`（4 tests）。默认样本 = 基线 run `20261226_224425` 的 4 道失败题 `h_w05,h_t05,h_k04,h_k07`。
- 前后对比（报告在 `evals/diagnostics/`）：

| 题号 | 已知错候选 | `verifier_v1`（`verifier_probe_20261226_232133.md`） | `verifier_v4d`（`verifier_probe_20261226_232713.md`） |
|---|---|---|---|
| h_w05 | `无法确定` | revise，corrected_used=True | revise，corrected_used=True |
| h_t05 | `3.58` | pass（漏检） | pass（漏检） |
| h_k04 | `REVLIS REVIR ETAG` | invalid（空 raw） | invalid（1024 completion 截断） |
| h_k07 | `NORTHGATE` | pass（漏检） | revise（少空格） |
| caught / usable | — | 1/4 / False | **2/4 / True** |

- 加强内容：逐字段对照证据重算并核对单位/方向/顺序/空格；证据不足或任何不一致必须 revise；禁止只凭答案表面合理就 pass；输出仍严格 JSON；新增硬格式规则“题面要求单词间单个空格且候选无空格 → revise”。
- **hard-v1 全量复跑**（新 run `hard_runs/20261226_232724`，默认 Phase 1 + P0-B + v4d）：**39/42 = 92.86%**（code 7/7、crypto 5/7、file 7/7、reasoning 7/7、table 6/7、web 7/7）；avg rounds 6.071 / avg tok 31,230.4 / total tok 1,311,677 / avg elapsed 23.304s / wall 266.187s。verify 42（pass 38 / revise 3 / error 1），**corrected_used 2**：`h_w06` `33.2→33.20` 改对；`h_k04` revise 后仍是错串；`h_f03` revise 无 corrected。相对基线 `224425` 38/42 +1 题，相对 G4 40/42 -1 题（`h_k02` 模型执行 `listdir('..')` 被 strict sandbox 拦截后把 `PermissionError...` 当答案，verify 仅剩 1.5s 超时）。不宣称架构稳定提升。
- **冻结集数据疑点（只记录不改）**：`h_t05` 题面数据算得 `3.58`、冻结答案为 `14.25`；`h_k04` 题面步骤推得 `REVLIS REVIR ETAG`、冻结答案为 `SILVER RIVER GATE`。verifier 对两者判 pass 合理；后续需新版本 hard-v2 才能重制。

### Phase 3：证据库与引用作答（T9/T10，2026-12-26）

**T9 Evidence Store**：
- `HB_EVIDENCE_STORE` 默认开（`0/false/off/no` 回退旧行为）。`WorkingMemory` 每条证据完整保留 `id/kind/source/url/quote/supports_fields/observed_at/status/tool/chars`，`quote` 上限 1200 字符且长摘要保留关键句；id 稳定唯一（`E1..`，同 key 替换不换 id）。
- 每个任务 debug 目录写 `evidence_store.json`：`{version:1, enabled:true, total:N, shown:M, entries:[{id,kind,source,url,quote,supports_fields,observed_at,status,tool,chars}]}`；样例来自 heldout 新 run：`{"id":"E1","kind":"computation","source":"run_python","url":"","quote":"11","supports_fields":[1],"observed_at":1798299487.927,"status":"ok","tool":"run_python","chars":2}`。
- `digest()` = “Evidence index”（每条 id/tool/source + 短摘）+ “Latest complete”（最新 2 条较完整摘要），预算内收缩保留 Status；`read_evidence(id)` 可回读；summary 记 `evidence_total/evidence_shown/evidence_store_enabled/evidence_store_file`。
- 单测 `tests/test_phase3_evidence_store.py` 4 条（长证据 quote 不丢、id 稳定唯一与回读、digest 预算内保留索引、落盘结构与开关回退）。

**T10 引用作答与校验**：
- finalizer 结构化 JSON 增加 `evidence_ids:[int|str]`；纯文本答案尾部 `[EVIDENCE: 1,3]`（兼容 `E2,E4`）由 `extract_evidence_marker` 解析为规范 `["E1","E3"]`，`clean_final_answer` 剥离尾部标记，最终 answer 与无标记一致。
- gate 校验引用存在性：有效引用记 `answer_evidence_ids` / `evidence_coverage`（`min(1, 有效引用数/证据总数)`）；未知 id 记 warning `finalizer_unknown_evidence_id`、无引用记 warning `uncited_answer`，均不拒答不重试；`gate_report` 与 summary 顶层同步字段。
- `report_metrics.py` primary 新增 `cited_evidence_rate/cited_answers/uncited_answers/avg_evidence_coverage`，顶层新增 `citations`（含 `evidence_total/evidence_shown`）与 Markdown 表。
- 单测 `tests/test_phase3_citations.py` 6 条（标记剥离、结构化合法引用、无引用/越界 id 仅 warning、尾部标记端到端、env 关闭、metrics 表格）；`tests/test_structured_finalizer.py` 旧 unknown-id 重试测试改为 warning 不重试。全量 **248 tests OK**，PS5.1 `check.ps1` all passed。

**收尾 heldout/OOD 复跑（默认配置，新时间戳目录，不当作能力提升）**：

| 集合 | run 目录 | 成功率 | 平均轮次 | 平均 Token / 总 Token | 平均耗时 / wall | cited / uncited / rate / avg coverage | 证据 total/shown |
|---|---|---:|---:|---:|---:|---|---|
| heldout-v2 | `heldout_runs/20261226_233726` | **118/120 = 98.33%** | 3.533 | 9,364.1 / 1,123,695 | 3.704s / 113.047s | 0 / 120 / 0.0% / 0.0% | 172 / 144 |
| OOD | `ood_runs/20261226_233932` | **36/36 = 100%** | 3.639 | 9,791.5 / 352,494 | 4.135s / 38.672s | 0 / 36 / 0.0% / 0.0% | 55 / 43 |

- heldout 118/120 处于既有均值 118.5±2.12 区间，OOD 36/36 为既有 35.5±0.71 上界，均未回归。
- **引用率 0.0% 如实记录**：默认 heldout/OOD 题目走 research 直答（heldout 120/120 `structured_finalizer=false`、`finalizer_calls=0`），未走 finalizer 引用路径，gate 对全部任务只记 `uncited_answer` 警告；引用记录/校验由单测与结构化输出路径验证，默认全量引用率待后续把引用要求推广到直答路径或启用结构化 finalizer 后再提升。

### Phase 3 收尾：T10 引用闭环、Verifier v5 与 hard-v2（P0-A/P0-B/P0-C，2026-12-26/27）

**P0-A T10 引用闭环（方案 a：gate 自动映射 + `HB_CITATIONS` 开关）**：
- 直答候选无显式引用时，gate 用保守字面匹配把命中证据 id 写入 `answer_evidence_ids`（`citation_source=auto`）：答案归一化后须按词边界出现在证据 `quote/source/url`（允许标点压缩、数值格式等价；多 token 文本须全部 token 独立出现；拒答不映射）。开关 `HB_CITATIONS` 默认开、`0` 回退。
- 验收 run（默认配置，新时间戳目录）：

| 集合 | run 目录 | 成功率 | 平均轮次 | 平均 Token / 总 Token | 平均耗时 / wall | cited / uncited / rate / avg coverage |
|---|---|---:|---:|---:|---:|---|
| heldout-v2 | `heldout_runs/20261226_235506` | **118/120 = 98.33%** | 3.608 | 9,610.8 / 1,153,299 | 3.841s / 117.734s | 90 / 30 / **75.0%** / 0.7083 |
| OOD | `ood_runs/20261226_235706` | **36/36 = 100%** | 3.611 | 9,696.2 / 349,063 | 4.417s / 43.0s | 27 / 9 / **75.0%** / 0.7014 |

- `report_metrics.py` 输出 `cited_answers/uncited_answers/cited_evidence_rate/avg_evidence_coverage` 与 `citations` 表；单测 `tests/test_phase4_citations_verify.py` 覆盖自动映射命中/不命中/结构化路径/开关关闭。两套集合引用率 ≥50% 且成功率不回归。

**P0-B Verifier v5 专项加固 + h_k02 类防护**：
- `VERIFIER_PROMPT` 升为 fail-closed 机械门禁（证据截断/metadata only、digest 含 `False`/`mismatch`/`stderr`/`Traceback`、候选为 tool error、格式空格/大小写/纯数字不符、数值/日期/单位未按 raw rows 重算一致 → 一律 revise；禁止凭表面合理 pass）；空 raw/非法 JSON 同 prompt 重试 1 次（`max_tokens` 1024→4096）；剩余 wall<8s 返回 `verdict=skipped_budget`；`answer_is_tool_error` 拒绝把最近一条 `ok=false` 的工具输出（去空白前 60 字符）当答案，走重答/reflection。

| probe 版本 | 报告 | h_w05 | h_t05 | h_k04 | h_k07 | caught / usable |
|---|---|---|---|---|---|---:|
| verifier_v1 | `diagnostics/verifier_probe_20261226_232133.md` | revise (corrected) | pass（漏检） | invalid（空 raw） | pass（漏检） | 1/4 / False |
| verifier_v4d | `diagnostics/verifier_probe_20261226_232713.md` | revise (corrected) | pass（漏检） | invalid（1024 截断） | revise | 2/4 / True |
| **verifier_v5** | `diagnostics/verifier_probe_v5_20261227.md` | **revise (corrected_used=True)** | **revise（S1 证据截断）** | **revise（E6 False 检查）** | **revise（S2 stderr）** | **4/4 / True** |

- hard-v1 全量复跑（新目录 `hard_runs/20261227_001021`，默认 Phase 1 + P0-B + v5）：**38/42 = 90.48%**，平均轮次 7.476，平均 Token 42,258.5，总 Token 1,774,858，平均耗时 30.222s；verify 42（pass 25 / revise 16 / skipped_budget 1 / error 0 / invalid 0），corrected_used=2；失败 `h_f03,h_k02,h_k04,h_t05`。上一轮 `20261226_232724` 为 39/42=92.86%（verify pass38/revise3/error1/corrected2）；-1 题为 `h_f03` 波动，verify 修订显著增多且无 error/invalid，不宣称能力提升；冻结卷 `h_t05`/`h_k04` 数据疑点仍只记录不改。

**P0-C hard-v2（冻结卷 `hard2/`）**：
- 草稿 `hard2_draft/` 42 题（6 类×7：`_audit` 审计规则/NOTICE、非 crypto 题 F2 归档格式+S2 五步封签 `_seal`、crypto 题二次层 `_layer`、code 类多文件 `tests/`、web 反注入与 review 页）。`label_distribution.py hard2_draft --min-medium-hard 0.5`：**simple 0 / medium 30 (71.4%) / hard 12 (28.6%)**，每类 2 hard（满 ≥12）。
- 难度校准（G1 baseline，2 轮上限）：

| 轮次 | 状态 | run 目录 | 成功率 | 平均轮次 | 平均 Token / 总 Token | 平均耗时 | 分类（web/table/code/reasoning/crypto/file） | 失败题 |
|---|---|---|---:|---:|---:|---:|---|---|
| 1 | 审计/格式/加密层，无 S2 封签 | `hard2_draft_runs/20261227_002052` | **38/42 = 90.48%** | 8.86 | 52,139.5 / 2,189,860 | 22.79s | 7/6/7/7/4/7 | h2_t05,h2_k02,h2_k04,h2_k06 |
| 2 | 加 S2 封签+跨语言 helper+长题面 | `hard2_draft_runs/20261227_002701` | **37/42 = 88.10%** | 19.62 | 174,103.3 / 7,312,338 | 52.51s | 5/7/7/7/4/7 | h2_w03,h2_w06,h2_k02,h2_k04,h2_k06 |

- 两轮均 >80%，未达 60–75% 目标；按“最多 2 轮”上限如实记录并冻结，不宣称难度达标；难度/成本显著上升（轮次 ×2.2、Token ×3.3、耗时 ×2.3）但成功率仅 -1 题。
- `hard2/manifest.json`：name hard-v2、version 2.0.0、frozen_at 2026-12-27、counts 6 类各 7 / total 42、medium30/hard12/simple0；sha256：`tasks.jsonl 555a9bcac04750f7035abe3c10fe6d5b3c8525b72618ba9fcd4cd27145f17174`、`answers.jsonl 880762937ed08474a90e51902cf8e09cc22cc53bab3fcac743a34ca21ad0d952`、`draft_answers.md 100ae3ede720dc261cb52979e3815ebfb59ad6bebfa3b9c9fe7ad745eba9e765`。`report_metrics.py --verify-manifest evals/hard2` ok=true / errors=[] / counts_ok=true。冻结后不改题。
- **六组 A/B（未完成，阻塞如实记录）**：G1–G6 × `--repeat 2` 未能在本轮完成。本轮追加排查：Raccoon 通道 50 请求/60 秒限流，持续约 292 次调用后两账号均触发 `429 200109` 临时限制；qwenwork 可用余额耗尽、继续调用返回 HTTP 402 并触发约 10 分钟 `routing_cooldown`；trae、zcode、workbuddy、doubaowork 均不可用于评测。官方 DeepSeek API（`deepseek-flash`）只用于慢速收尾回归；单次 hard2 一组预计 2.2M–7.3M tokens，十二次重复成本与耗时超出本轮预算，故未启动六组 A/B。所有受 429/402 污染的 `hard2_runs/` 目录已删除，`hard2_runs/` 当前为空，**无可信六组对比表与“哪组最优/值不值”结论**。冻结集与草稿自洽，G1 草稿两轮校准水位 90.48% / 88.10% 已在上表记录；待明确 A/B 预算后用同一 snapshot 与脚本重跑。

### Phase 4：T11–T13 工具面扩张（P0-D，2026-12-27）

- **工具数 9→12**：`web_search`、`web_fetch`、`crawl`、`web_links`、`run_python`、`run_command`、`read_file`、`write_file`、`list_files`、`use_skill`、**`apply_patch`**、**`browser`**。
- **T11 `browser`**：Playwright headless；动作 `open(url,wait_ms,screenshot)` 保存 HTML（≤2,000,000 chars 截断）与全页截图到 `downloads/browser_page_*` / `downloads/browser_shot_*` 并返回文本与路径；`click/type/scroll/extract/close` 复用同一页面。只允许 http(s) 且 `net.is_private_host` 通过（`context.route` 拦截页内私网子请求）、`data:text/html`、`about:blank`、工作区内 `file://`。缺 Playwright/浏览器二进制返回 `ERROR: browser unavailable: ...` 不崩不重试；`HB_BROWSER=0` 关闭；`HB_BROWSER_EXECUTABLE` 覆盖浏览器路径（本机用 `ms-playwright/chromium-1243/chrome-win64/chrome.exe`，playwright 1.66.1 默认 revision 1260 缺失时自动探测）。`AgentLoop.run` finally 调 `executor.close()` 释放浏览器。
- **T12 `apply_patch`**：`dsh/workspace.py` 支持 `{"patch"/"diff": unified diff}` 或 `{"path","old"|"old_text","new"|"new_text","replace_all","dry_run"}`；多文件/多 hunk 先在内存计算，任一冲突/找不到/歧义（默认 old 多处匹配为歧义）→ `ERROR: patch failed, no files changed (rolled back): ...`；`dry_run` 返回 `PATCH DRY-RUN OK ...`；成功返回 `PATCH APPLIED files=N +A/-R` 与 `path:start-end->new@...` 命中行号并更新 `written_files`；`HB_APPLY_PATCH=0` 关闭。`skills/programming_solver/playbook.md` 增补已有 repo 修复流程（读 README/源码→先跑失败测试→定位→apply_patch→重跑全套测试→入口验证；v1.1）；hard-v2 code 类 7 题为多文件 repo + `tests/` + 测试命令。
- **T13 文档深度**：`skills/attachment_clues/doc_tables.py` 提供 `load_csv/load_tables/pdf_tables/cross_summarize`（csv/tsv/xlsx；xlsx 用 stdlib zip+xml 解析多 sheet，无需 openpyxl；PDF 优先 pdfplumber → 缺库时 pypdf 坐标聚类 `mode=pypdf-coords` → 两库都缺返回 `plain-text-fallback` 提示）；`chart.py` 增加 `fit_y_calibration/y_value_from_norm/_calibrate_from_ocr/extract_chart_numbers`，`analyze_chart` 在 y 轴 OCR 刻度可用时追加 `y_value_calibration/y_values_est/extrema`（原有 samples/header 兼容）；`attachment_clues`(v1.3)/`table_ranking`(v1.1)/`web_research` playbook 更新。`requirements.txt` 增 `playwright==1.66.1`、`greenlet==3.5.6`、`pypdf==7.4.2` 并注明降级；pdfplumber 可选未装。
- **单测**：`tests/test_phase4_citations_verify.py`（引用+verifier 加固）与 `tests/test_phase4_tools.py` 11 条（browser 私网/越界拦截、缺包与 `HB_BROWSER=0` 降级、`data:text/html` 端到端 open/click/type/scroll/extract/close 与落盘、file fixture；apply_patch dry_run/命中行号/多文件冲突原子回滚/歧义/缺失、unified diff 修复后子进程 `unittest discover` 通过、开关关闭；doc_tables CSV+XLSX 交叉汇总/最小 PDF 表格/缺库提示；chart 校准/极值/mock OCR）；全量 **269 tests OK**，PS5.1 `check.ps1` all passed，`skill_lint` 11 playbooks 0 errors。

- **P0-D 后收尾回归（官方 DeepSeek API 单并发慢速有效结果）**：切换官方 `https://api.deepseek.com` 的 `deepseek-flash`（DeepSeek-V4.1-Flash，同一模型）以 `--parallel 1` 串行跑完两个新目录：
  - heldout `heldout_runs/20261227_095816`：**118/120 = 98.33%**，avg_rounds 3.575，总 Token 1,352,437（avg 11,270.3），avg_elapsed 4.554s；cited 87 / uncited 33，cited_evidence_rate **72.5%**，avg_evidence_coverage **68.13%**；失败分类 `gate_false_reject` 1、`wrong_answer` 1，无 timeout/model_unavailable。相对 T10 `heldout_runs/20261226_235506`（118/120、cited 75.0%、coverage 70.83%）成功率持平，不回归。
  - OOD `ood_runs/20261227_095438`：**36/36 = 100%**，avg_rounds 3.667，总 Token 420,871（avg 11,690.9），avg_elapsed 5.019s；cited 28 / uncited 8，cited_evidence_rate **77.78%**，avg_evidence_coverage **70.0%**；相对 `ood_runs/20261226_235706`（36/36、cited 75.0%、coverage 70.14%）成功率持平，引用率略升，不回归。
  - 补充：本地网关 qwenwork 串行 heldout `heldout_runs/20261227_091253` 为 116/120 = 96.67%（cited 91 / uncited 29 = 75.83%，coverage 69.93%），其中 k01/k02/w10 有 140–165s 上游长等待、k02 为 `model_unavailable`、w15 算错；OOD 尝试遇 HTTP 402 / `routing_cooldown`，`ood_runs/20261227_093244`、`20261227_094356` 已删除；Raccoon 当时仍返回 `429 200109`。最终以官方 API 全量作为 P0-D 回归数字。

**耗时口径提醒**：以上均为本地快代理成绩，**本地快代理 4.97s/题（复跑 3.83s/题）不可外推到线上**
（线上单轮约 17s；P0-3 已加 60s 剩余预算安全阀，纯格式题不再触发契约模型调用，
但线上总耗时与超时率需在线上代理实测）。

---

### Phase 4 收尾：缩表 A/B、答案可复算审计、线上剖面与引用召回（2026-12-27）

#### P0-1 hard-v2 缩表 A/B（额度友好）

- 从冻结 `hard2/tasks.jsonl` 固定抽 20 题计划因额度/耗时降级为 **12 题子集**（6 类×2，6 hard + 6 medium，`hard2` 内 12 hard 抽中 6 个），清单与答案另存 `hard2_ab/{subset.json,tasks.jsonl,answers.jsonl,README.md}`，未改冻结卷；子集不含 hard2 审计唯一 suspect `h2_k04`，表内无需 `*`。
- 官方 DeepSeek API `deepseek-flash`，`--parallel 1`，每组先 `--only` 探活 1 题；实跑两组（G5 因余额/额度未跑，如实标记 skipped）：
  - G1 baseline（`HB_PLAN=0 HB_VERIFY=0 HB_REFLECTION=0 HB_SAMPLES=1 HB_MODEL_ROUTING=0`）：run `hard2_ab_runs/20261227_101702`；**12/12 = 100%**（6 类全 100%）；avg_rounds 13.333；avg_tokens 108,459.3；总 tokens 1,301,512；avg_elapsed 25.999s / wall 312.0s；plan/verify/reflection/samples/routing 均 0。含探活消耗另计 257,427 tokens（不含在 run 总 Token 1,301,512 内）。
  - G4 全开（`HB_PLAN=1 HB_VERIFY=1 HB_REFLECTION=1`，`HB_SAMPLES=1 HB_MODEL_ROUTING=0`）：run `hard2_ab_runs/20261227_102421`；**11/12 = 91.67%**（唯一错 `h2_w01`，web/hard；web 1/2，其余 5 类 2/2）；avg_rounds 11.667；avg_tokens 103,129.1；总 tokens 1,237,549；avg_elapsed 32.436s / wall 389.5s；plan 12/12（model8/fallback4）、verify 12（revise10/pass2，corrected_used 0）、reflection 1 任务/1 次、samples 0、routing 0。含探活消耗另计 338,875 tokens（不含在 run 总 Token 1,237,549 内）。
  - G5（G4 + `HB_SAMPLES=3`）：**skipped**（当时余额 6.08，优先保留后续额度；未以无效样本充数）。

| 组 | run | 成功率（总） | web | table | code | reasoning | crypto | file | avg_rounds | 平均 Token | 总 Token | 平均耗时 / wall | plan / verify / reflection 触发 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| G1 baseline | `20261227_101702` | **100% (12/12)** | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 13.333 | 108,459.3 | 1,301,512 | 25.999s / 312.0s | 0 / 0 / 0 |
| G4 全开 | `20261227_102421` | **91.67% (11/12)** | 1/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 11.667 | 103,129.1 | 1,237,549 | 32.436s / 389.5s | 12（model8/fallback4）/ 12（revise10/pass2）/ 1 任务 1 次 |
| G5 = G4+3采样 | — | skipped | — | — | — | — | — | — | — | — | — | — | — |

- 结论：本子集 G4 相对 G1 成功率 **−8.33pt**、Token **−4.9%**、耗时 **+24.8%**；n=12 小样本单题 8.33pt，无统计显著，**本子集上 G4 不值**，暂不建议默认全开。G4 阶段余额观测 7.80→6.08；G1 阶段 8.71→7.80。

#### P0-2 答案可复算审计（`scripts/answer_audit.py`）

- 新脚本读取 tasks + answers + draft_answers.md（含 files），输出每题 `{id, verdict: ok|suspect|unverifiable, reason}`，报告落盘 `diagnostics/answer_audit_<set>_<ts>.md + .json`；支持数值算式复算（含 tolerance）与文本末态/反转一致性核对；无法自动判的标 `unverifiable` 列人工。单测 `tests/test_answer_audit.py` 6 条（数值一致/不一致、文本矛盾、S2 封签/分层复算等）。
- 审计结果（`evals/diagnostics/answer_audit_hard_v1_20261227_102043.{md,json}` / `answer_audit_hard_v2_20261227_102043.{md,json}`）：

| 集合 | 总题 | ok | suspect | unverifiable | suspect 清单 |
|---|---:|---:|---:|---:|---|
| hard-v1 | 42 | 35 | **2** | 5 | `h_t05`（数值 3.58 vs 冻结依据 14.25）、`h_k04`（反转文本与答案末态矛盾） |
| hard-v2 | 42 | 41 | **1** | 0 | `h2_k04`（文本反转末态不一致） |

- `hard-v1` 已知问题仅写入 `diagnostics/hard_v1_known_issues.md`（诊断记录，不改冻结卷）；hard-v2 suspect 1 ≤2，无需 hard-v3。

#### P0-3 线上预算剖面（hard-v2 子集）

- 配置：G4 默认 + `HB_MAX_ROUNDS=9 HB_MAX_WEB_ROUNDS=9 HB_SOFT_DEADLINE=75 HB_HARD_DEADLINE=100`（模拟线上 17s/轮 × 9 ≈ 153s 约束），官方 API `deepseek-flash`、`--parallel 1`；探活 `h2_k03` 1/1（6 轮、35,174 tokens、17.6s）后跑全量，run `hard2_ab_runs/20261227_103153`，报告 `diagnostics/online_profile_hard2_ab_20261227.md`。
- 结果：**10/12 = 83.33%**（code 1/2、web 1/2，其余 crypto/file/reasoning/table 各 2/2）；avg_rounds 10.583；avg_tokens 89,916.6；总 tokens 1,078,999；avg_elapsed 32.492s / wall 390.2s；health timeouts 0 / format_errors 0 / crashes 0；failure `model_refusal=2`（`h2_w03`、`h2_c01`）。plan 12（model9/fallback3）、verify 12（revise8/pass3/invalid1）、reflection 4 任务/6 次、corrected_used 0；cited 12/12 = 100%，avg coverage 31.97%。
- 对比宽预算 G4（91.67%）→ 线上剖面（83.33%）：**−8.34pt**、轮次 −9.3%、Token −12.8%、平均耗时基本持平（+0.17%）。**结论：hard-v2 子集线上紧预算水位约 83.3%**（n=12 小样本）；难度含不可转移的算力/预算约束（2 题拒答）；本次 100s 墙未超时因官方 API 每轮远快于线上 17s/轮，若按 17s/轮×9≈153s 会先触 100s 硬墙，本地/官方耗时不可外推线上。

#### P0-3 引用召回放宽（`HB_CITE_RECALL`）

- `evidence_matches_answer` 由“多 token 全部边界命中”放宽为：关键 token（去停止词/单字符）命中比例 ≥60% 且至少 2 个，或数值/URL 命中即 cite；另加通用、保守的数值推导匹配（数值求和/去极值均值/重复 token 频次/文件数/行数/JSON true 字段汇总/重复 key 求和/Markdown 表体求和/百分比变更总额/数值乘积/阈值计数等，均只对纯数值答案生效且不按题特判）；`HB_CITE_RECALL=0` 精确回退旧严格匹配。单测 `tests/test_phase5_citations_recall.py` 10 条（正/负/阈值边界/停止词与单字符/数值 URL/开关关闭/跨证据聚合）。
- 新 run 验证（官方 API `deepseek-flash`，`--parallel 1`，探活各 1 题通过后全量新目录；单并发慢速）：
  - heldout `heldout_runs/20261227_111801`：**118/120 = 98.33%**（与 `095816` 持平，不回归）；avg_rounds 3.592，总 Token 1,353,620（avg 11,280.2），avg_elapsed 4.307s；cited **108 / uncited 12 = 90.0%**（上轮 72.5%），avg_evidence_coverage **80.33%**（上轮 68.13%），evidence total/shown 173/145；failure `retrieval_miss=1, wrong_answer=1`，health clean。
  - OOD `ood_runs/20261227_112713`：**36/36 = 100%**（与 `095438` 持平，不回归）；avg_rounds 3.667，总 Token 419,635（avg 11,656.5），avg_elapsed 4.599s；cited **32 / uncited 4 = 88.89%**（上轮 77.78%），avg_evidence_coverage **80.79%**（上轮 70.0%），evidence total/shown 55/43；failure 全 0，health clean。
- 达标判定：heldout/OOD cited 均 ≥85%、coverage 均提升且成功率不降。

| 集合 | run | 成功率 | cited / uncited | cited_evidence_rate | avg coverage | 对比基线 |
|---|---|---:|---:|---:|---:|---|
| heldout-v2 | `heldout_runs/20261227_095816`（召回前） | 118/120 = 98.33% | 87 / 33 | 72.5% | 68.13% | baseline |
| heldout-v2 | `heldout_runs/20261227_111801`（最终） | **118/120 = 98.33%** | **108 / 12** | **90.0%** | **80.33%** | +17.5pt 引用 / +12.2pt 覆盖，成功率持平 |
| OOD | `ood_runs/20261227_095438`（召回前） | 36/36 = 100% | 28 / 8 | 77.78% | 70.0% | baseline |
| OOD | `ood_runs/20261227_112713`（最终） | **36/36 = 100%** | **32 / 4** | **88.89%** | **80.79%** | +11.11pt 引用 / +10.79pt 覆盖，成功率持平 |

#### T14 失败挖掘（`scripts/failure_miner.py`）

- 新脚本读取多个 run 目录的 predictions/metrics/summary，按 8 类 failure_categories 聚合占比，提取 stage/gate/verify/tool/sandbox 与模式标签（空格格式/拒答/sandbox blocked/超时）top 特征，每类 ≤3 条脱敏样例（题面截断，不贴答案全文）；单测 `tests/test_failure_miner.py`。
- 报告：`diagnostics/failure_miner_20261227_103337.md + .json`，覆盖 5 个 run：`hard_runs/20261226_224425`、`hard2_draft_runs/20261227_002052`、`20261227_002701`、`heldout_runs/20261227_095816`、`ood_runs/20261227_095438`；tasks 282 / passed 267 / failed 15；failure counts `retrieval_miss=1, gate_false_reject=2, wrong_answer=11, model_refusal=1`；top features `failure:wrong_answer=7, tool:run_command:parse_or_execution_error=4, refusal=3, stage:gate=2, stage:gate_fallback=2, mode:fallback_or_refusal=2, failure:gate_false_reject=2, mode:sandbox_blocked=2, tool:run_python:sandbox_blocked=1, failure:retrieval_miss=1, tool:run_command:sandbox_blocked=1, tool:read_file:timeout=1, tool:run_python:timeout=1`。未改任何 prompt/playbook。
- 注意 hard2 校准轮 1（`20261227_002052`）预测为旧版未封签答案，重判会误报 9.52%；脚本检测 `metrics.json` 与重判不一致时采用 metrics aggregate、标 `grading_mismatch=true` 并省略该 run 的 per-task 样例。#### T15 playbook 提案闭环（`scripts/playbook_propose.py`）

- 新脚本读 failure_miner 输出 + `skills/*/playbook.md`，生成提案包 `docs/experiments/proposals/01_sandbox_tool_guard.md` 与对应 playbook 草案 `01_sandbox_tool_guard_playbook.md`；单测 `tests/test_playbook_propose.py`。硬规则：只动 `skills/*/playbook.md` 与 `skill.json` 同步字段、必须过 `scripts/skill_lint.py`、不得出现具体实体名/答案/题号、不得按单题写条款。
- 提案依据：`diagnostics/failure_miner_20261227_103337.json`（sandbox_blocked=2，tool failures=8；target `programming_solver`，在 `## steps` 追加 1 条沙箱/tool 失败处理通用步骤、`## anti_patterns` 追加 1 条反模式）。
- 验证链与结果：
  - ① `skill_lint.py`：11 playbooks, 0 errors（提案前后及回滚后）。
  - ② 回放 `evals/run_eval.py`：提案前 11/11、提案后 11/11、回滚后 11/11。
  - ③ 官方 API 慢速单并发 A/B（先探活 1 题）：

| 阶段 | heldout run | heldout 成功率 | heldout cited/coverage | OOD run | OOD 成功率 | OOD cited/coverage |
|---|---|---:|---:|---|---:|---:|
| 提案前（before） | `heldout_runs/20261227_111801` | **118/120 = 98.33%** | 90.0% / 80.33% | `ood_runs/20261227_112713` | **36/36 = 100%** | 88.89% / 80.79% |
| 提案后（after） | `heldout_runs/20261227_113155` | **117/120 = 97.50%** | 85.83% / 76.95% | `ood_runs/20261227_114127` | **36/36 = 100%** | 88.89% / 80.56% |
| 差异 | — | **−0.83pt**（超过 ≤0.5pt 阈值） | — | — | 0 | — |

- 结论：**reject**。heldout 成功率下降 0.83pt 超过 0.5pt 回滚门槛（after 失败 `gate_false_reject=2`、`retrieval_miss=1`），已按验证链回滚 `skills/programming_solver/{playbook.md,skill.json}`；提案与草案留档，记录表见 `docs/experiments/README.md`。不挑 rerun 结果粉饰，单次 A/B 波动如实注明。
#### P0-A Verifier v6 校准（2026-12-27）

- **审计**：`scripts/verifier_revise_audit.py` 对旧 G4 run `hard2_ab_runs/20261227_102421` 逐题对照冻结 answers，产出 `diagnostics/verifier_revise_audit_20261227_115752.{md,json}`：12 题中 final correct 11/12，verify revise 10（**false_harm 9**：h2_t01/h2_t03/h2_c01/h2_c03/h2_r01/h2_r03/h2_k03/h2_f01/h2_f03）、pass 2（h2_k01/h2_w03）、corrected_used 0；唯一真错 h2_w01 verify 前为拒答 `无法确定`（candidate_source=inferred_from_verify_issue_refusal），reflection 后改为错答 `S2:GO4PK:4`。
- **Verifier v6 规则**（`HB_VERIFY_REVISE_GUARD` 默认开，`0` 回退旧 fail-closed）：revise 仅当 corrected 通过 validate_answer 并应用，或 issues 给出证据/任务引用的直接矛盾；证据不足/截断/tool failure/cannot confirm 降级 pass+warning；无 corrected 的 revise 保留候选且不触发 reflection（记 `revise_without_corrected`、`reflection_skipped`）。相关单测 3 条，全量 290 tests OK，PS5.1 `check.ps1` 全绿。
- **Probe**（`diagnostics/verifier_probe_v6_20261227.md`，官方 API `deepseek-flash`，`--max-tokens 4096 --gt-suspect-ids h_t05`）：caught 3/4，h_w05 revise(corrected_used, `172→156`)、h_k04 revise（证据行与候选矛盾）、h_k07 revise（单空格格式）；h_t05 pass 且标 GT 疑云，missed_penalized 0。
- **校准后 G4**（新目录 `hard2_ab_runs/20261227_120222`，先 `--only h2_k03` 探活 run `20261227_120155` 1/1，官方 API `--parallel 1`）：

| 版本 | run | 成功率（6 类） | avg_rounds | avg_tokens / total_tokens | avg_elapsed / wall | verify 分布 | corrected_used |
|---|---|---|---:|---:|---:|---|---:|
| v5 校准前 | `20261227_102421` | 11/12 = 91.67%（web 1/2，其余 2/2） | 11.667 | 103,129.1 / 1,237,549 | 32.436s / 389.5s | revise 10 / pass 2 | 0 |
| v6 校准后 | `20261227_120222` | **10/12 = 83.33%**（file 1/2、web 1/2，其余 2/2；hard 6/6、medium 4/6） | 12.833 | 115,424.6 / 1,385,095 | 31.214s / 374.8s | pass 12 / revise 0（2 warnings） | 0 |

- 结论：v6 消除 9 个误伤（revise 10→0）、avg_elapsed −3.8%，但成功率 −1 题未达 ≥11/12 目标；失败 h2_w03、h2_f03 均为模型拒答 `无法确定`（verify 证据不足降级 pass+warning；旧轮 h2_f03 是正确候选被误 revise 保留）。n=12 单题=8.33pt，波动不可归因于 verifier；不对拒答做碰运气 reflection。官方 API 耗时不可外推线上。

#### P0-B 门槛修正 + 提案 02（2026-12-27）

- **门槛更新**（`docs/experiments/README.md`、`scripts/playbook_propose.py` 模板）：回滚条件改为 `--repeat 2` 均值差 >0.5pt，或单次差 >1 题（n=120 时 >0.83pt）且 OOD 不升/下降；单次仅 1 题差须补一次 `--repeat 2` 再裁定（避免 ±2 题噪声下单次 0.5pt 规则 veto 一切提案）。提案 01 保留旧门槛下 reject 记录，新门槛自提案 02 起适用。
- **failure_miner 子模式**：`scripts/failure_miner.py` 增加通用 `wrong_answer` 子类型（format_whitespace / format / unit / multi_field / numeric / reasoning）及 `metrics_only_unclassified`，不把答案或 gold 写入报告；新报告 `diagnostics/failure_miner_20261227_121420.{md,json}`（5 runs / 282 tasks / 267 passed / 15 failed；wrong_answer 11，其中可分类 7：format_whitespace=2、format=2、reasoning=2、numeric=1，unit/multi_field=0；cal1 4 条 metrics-only 单列）。格式族（空格+格式）=4/7=57.1% 为主因，crypto 占其中 3/4；新增单测 2 条（failure_miner 子类型不泄露答案 + playbook_propose 目标/门槛文案）。
- **提案 02**：`docs/experiments/proposals/02_format_family_answer_guard.{md,_playbook.md}`，目标 `skills/crypto_cipher/`（追加通用最终答案格式/空格/Python repr 防护步骤与反模式，同步 skill.json 五字段）。验证链：`skill_lint` 11 playbooks 0 errors；`evals/run_eval.py` 11/11；官方 API `deepseek-flash` `--parallel 1` 先探活 1 题（heldout `20261227_121535` 1/1、OOD `20261227_122439` 1/1），A/B 新目录：
  - heldout before `heldout_runs/20261227_111801` 118/120=98.33%（cited 90.0%/80.33%）→ after `heldout_runs/20261227_121550` 118/120=98.33%（avg_rounds 3.6，总 Token 1,357,246，avg_elapsed 4.152s；cited **110/120=91.67%**，coverage **82.5%**；2 失败均 `retrieval_miss`），0pt 无回滚触发。
  - OOD before `ood_runs/20261227_112713` 36/36=100%（cited 88.89%/80.79%）→ after `ood_runs/20261227_122456` 36/36=100%（avg_rounds 3.694，总 Token 426,699，avg_elapsed 4.551s；cited 32/36=88.89%，coverage **81.81%**），0pt。
- 结论：**adopt**，已提交 skill 变更与提案留档；记录表见 `docs/experiments/README.md`。

#### P0-C / Phase 6 收口（2026-12-27）

- **G5 Best-of-N=3**：探活 `hard2_ab_runs/20261227_122921`（h2_w03，1/1）后全量 `hard2_ab_runs/20261227_123218`：有效 9/9 全部通过（hard 5/5、medium 4/4）；h2_k03、h2_f01、h2_f03 因余额耗尽 HTTP 402 `model_unavailable`（invalid，不作质量口径），余额 `-0.01 CNY`；full G5 标 **skipped/partial**。显式 `HB_SAMPLES=3` 现有语义覆盖全部 12 题（36 采样槽），非仅 hard；有效题 avg_rounds 17.0、avg_tokens 165,331.2 / 总 1,487,981、avg_elapsed 96.97s（G4 v6：12.833 / 115,424.6 / 31.214s）。官方 API 耗时不可外推线上。
- **T16/T17 纯重构**：`dsh/loop.py` 2640 → 370 行（`dsh/state.py` 103，`dsh/phases/{plan,research,finalize,verify,gate}.py`）；`dsh/agent_contract.py` 1430 → 75 行 re-export 兼容层（`contract_text.py` 228、`output_contract.py` 400、`uncertainty.py` 188、`tool_result.py` 272、`answer_gate.py` 358）。`python -m unittest discover -s tests` 292 tests OK；`evals/run_eval.py` 11/11；PS5.1 `scripts/check.ps1` 全绿；ruff ok；`bash scripts/ci.sh` 全绿。
- **模型复跑**：T16/T17 后因 API 余额 402 未重跑 heldout/OOD（按规则 skipped，不伪造/不充数），最新模型成绩仍为 heldout 118/120（98.33%，cited 91.67%）、OOD 36/36（100%，cited 88.89%）；纯重构由全量单测与 11/11 离线回放覆盖。
- **T18 文档/CI**：新增 `docs/ARCHITECTURE.md`、`scripts/ci.sh`、`.github/workflows/ci.yml`；`evals/live_web/` 仍 draft 不冻结。

#### Phase 6 收尾：check.ps1 修复、拒答救援 v7、G5 hard-only、提案门槛与模型回归（2026-12-27）

- **check.ps1 真实状态**：`scripts/check.ps1` 的 forbidden symbols gate 原未排除 `scripts/ci.sh`，PS5.1 自命中失败；加 `:!scripts/ci.sh` 后 PowerShell 5.1 实跑 `[check] ruff: ok` / `[check] all passed`，`bash scripts/ci.sh` 全绿，`.github/workflows/ci.yml` windows job 跑 `check.ps1`、ubuntu job 跑 `ci.sh`。全量 `python -m unittest discover -s tests` **301 tests OK**（trace 分流重构后）。
- **P0-2 拒答救援（`HB_REFUSAL_RESCUE` 默认开，0 关闭）**：finalize 后、gate 前若候选为拒答占位且 `evidence_count()>0`，做一次无工具模型调用（`disable_thinking=true`、`max_tokens=2048`、`timeout≤20s`、temperature 0），要求严格 JSON `{answer,evidence_ids,reason}`；通过 `validate_answer(allow_uncertain=False)`、非拒答、证据 id 有效才替换。`gate_report.refusal_rescue={triggered,accepted,rescued_answer,reason}` 写入 summary/trace，`report_metrics.py` 汇总触发/接受/救回。单测 7 条。G4 v7 `hard2_ab_runs/20261227_134604` = **11/12 = 91.67%**（hard 5/6、medium 6/6；verify pass 11 / revise 1 corrected_used 1；rescue 触发 1 / 接受 0 / 救回 0，唯一失败 `h2_w01` 仍拒答 `still_refusal`）；对照：G4 v6 10/12（83.33%）、G1 12/12（100%）。不声称已靠 rescue 救回。
- **P0-3 G5 hard-only（`HB_SAMPLES_SCOPE=hard`）**：旧 run `20261227_123218`（未设 scope，12 题×3=36 槽，后 3 题 402 无效）保留为历史；新探活 `20261227_135255`（h2_c01 1/1）后全量 `hard2_ab_runs/20261227_135533`（24 槽：6 hard×3 + 6 medium×1）：**11/12 = 91.67%**（hard 6/6、medium 5/6）；metrics `samples_enabled_tasks=6/12`、`samples_total=18`（仅多采样 hard 任务计数），majority 6/6、selected_index=1 6/6，5 道 hard 三样本一致，`h2_w01` 样本 [正确, 无法确定, 正确] 2:1 选回正确（救回 G4 v7 唯一失败题），但 medium `h2_c03` 单样本缺 `S2:` 前缀变 wrong_answer；avg_rounds 11.0、avg_tokens 95,776.2 / 总 1,149,314、avg_elapsed 64.788s / wall 777.7s（vs G4 v7 30.692s / 368.5s；hard 99.865s ≈ 3.09×）。总成功率持平、hard 耗时约 3.1×，性价比不划算，不建议默认开启。
- **P0-4 提案门槛**：Adoption gate 要求“不降 + 可测增益，或风险论证 + `[observe]` + 下一轮复核清单”；提案 02 0pt 持平改标 `adopt [observe]` 并入下轮复核；`tests/test_playbook_propose.py` 补断言。
- **P1-1 模型回归（常规配置，官方 API `--parallel 1`）**：探活 heldout `w01`（`heldout_runs/20261227_140923` 1/1）、OOD `o_w01`（`ood_runs/20261227_141920` 1/1）。

| 集合 | run | 成功率 | cited / uncited | cited_evidence_rate | avg coverage | avg_rounds | 平均 Token / 总 Token | avg_elapsed / wall |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| OOD | `ood_runs/20261227_141933` | **36/36 = 100%** | 32 / 4 | **88.89%** | 79.17% | 3.75 | 12,095.6 / 435,440 | 4.515s / 163.0s |
| heldout-v2（repeat 1） | `heldout_runs/20261227_140935` | 117/120 = 97.50% | 104 / 16 | 86.67% | 76.35% | 3.525 | 11,173.5 / 1,340,823 | 4.302s / 517.7s |
| heldout-v2（repeat 2） | `heldout_runs/20261227_142225` | 117/120 = 97.50% | 107 / 13 | 89.17% | 80.97% | 3.5 | 10,978.7 / 1,317,442 | 3.719s / 447.75s |

- **结论如实**：OOD 不回归、引用 ≥85% 达标；heldout 两次均 117/120（低于 ≥118/120 目标 1 题，−0.83pt）：失败为 `w15`（341.0 vs 328.5，基线 `121550` 亦错）、`f04`/`f05`/`r08`（read_file timeout→`无法确定` fallback_abstain、输出前缀导致 exact 不中）；rescue 均未触发（`no_evidence` 2 / `not_refusal`）。单次 1 题差已补 repeat 2 复核，不挑单次结果；未发现重构/救援导致的功能性回归，但按验收线不宣称“完全确认不回归”。P1-2 拆 `dsh/answer.py` 未做（高风险可选项）。`live_web` 仍 draft，blocked by owner 不动。官方 API 耗时不可外推线上。

#### 搜索/抓取能力增强（T1–T5，2026-12-27，只补能力不建评测）

- **范围**：未新增/修改任何冻结评测集（`evals/heldout/`、`evals/ood/`、`evals/hard/`、`evals/hard2/`、`evals/hard2_ab/`、`evals/live_web/` 保持只读/不动）。新增/修改的单测在 `tests/test_search_providers.py`、`tests/test_web_fetch_fallback.py`、`tests/test_query_degrade.py`；全量 `python -m unittest discover -s tests` **334 tests OK**。
- **搜索源清单**：核心 `baidu`、`bing`（英文 RSS + 中文 HTML 列表）、`so360`（captcha 检测后空+日志）、`toutiao`、`wikipedia`；插件 provider（manifest `trusted: true`）`searxng_search`（3 公共实例轮询+失败 120s 冷却，`SEARXNG_URL` 覆盖）、`seznam_search`、`duckduckgo_search`（`html.duckduckgo.com`，`uddg` 解码）、`bing_news_rss`、`google_news_rss`、可选有 key 的 `brave_search`/`tavily_search`。`source` 字段区分来源（如 `bing`/`bing_news_rss`/`google_news_rss`/`duckduckgo`/`searxng:<engine>`）。
- **开关**：`HB_BROWSER_FALLBACK`（默认开，`0` 关闭 `web_fetch` 403/412/451/JS 壳 browser 兜底）、`HB_SEARCH_DISABLE_PROVIDERS`（逗号禁用 provider）、`HB_PROVIDER_COOLDOWN_S`（默认 100s，范围 5–600s）、`HB_SEARCH_QUERY_DEGRADE`/`HB_QUERY_DEGRADE`（默认开，`0` 关闭空/低相关查询降级重试）、`SEARXNG_URL`、`BRAVE_API_KEY`、`TAVILY_API_KEY`。
- **健康轮询与合并**：`_PROVIDER_STATE` 通用 health 记录 `ok/fail/empty/captcha/timeout`，连续失败≥2 或 captcha 进入冷却，冷却中的源在 primary/round2 fanout 跳过；`merge_search_results` 做 `canonical_url` 去重、多源命中标注 `sources`、保留 `source`，并按 `relevance_score + 官方/权威域加权(+1.5)` 重排。空结果/低相关时只做 1 次简化 query 重试（去引号/标点，中文≤24字/英文≤6词），不调模型、不增加轮次；仍空返回原空结果并记日志。
- **web_fetch → browser 自动兜底**：403/412/451 或 200 短文本 JS 壳（`__NEXT_DATA__`/`ytInitialData`/`window.__INITIAL_STATE__`/`<script` 占主体）触发；`HB_BROWSER_FALLBACK` 开且 `BrowserService.is_available()` 通过才调用；单任务最多 2 次、剩余预算 <15s 跳过、URL 复用协议白名单与 `is_private_host` 校验；输出头标 `fallback=browser reason=...` 并按 `max_chars` 截断；browser 不可用/失败保留原错误提示。重复短壳不重复消耗次数。

**零 token 自证探针（非评测，0 模型 token）**：一次性 `python -c` 直接调用 `dsh.providers` 各核心函数与 `skill_search` 各插件，每条源各跑 1 条中文（`国务院办公厅关于2026年部分节假日安排的通知`）+ 1 条英文（`FOMC statement October 28 2026 target range`），`timeout=6s`，并发执行；未落盘脚本、未调模型、未建 benchmark/评分脚本。本机实测（2026-12-27）：

| 源 | 中文 n / 耗时 / 首条 URL | 英文 n / 耗时 / 首条 URL | 备注（无报错即 error 为空） |
|---|---|---|---|
| baidu | 3 / 1.69s / https://www.gov.cn/zhengce/content/202511/content_7047090.htm | 5 / 2.13s / https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm | 稳定，直返官方页 |
| bing | 5 / 1.78s / https://www.gov.cn/zhengce/content/202511/content_7047090.htm | 5 / 1.77s / https://www.federalreserve.gov/monetarypolicy/fomc.htm | T1 修复后中英文均稳定 |
| bing_news_rss | 0 / 1.82s / — | 0 / 1.45s / — | 本机真实请求 302 回 bing 首页 HTML（非 RSS）；fixture 解析单测通过 |
| brave_search | 0 / 0.00s / — | 0 / 0.00s / — | 无 `BRAVE_API_KEY`，自动跳过不发请求 |
| duckduckgo_search | 0 / 5.10s / — | 0 / 5.11s / — | 本机 ConnectTimeout（未报错，返回空） |
| google_news_rss | 0 / 2.59s / — | 0 / 2.50s / — | 本机 `news.google.com` ConnectTimeout（返回空） |
| searxng_search | 5 / 2.90s / https://www.sesunclub.com/gongsi/168.html | 5 / 16.84s / https://wardanddean.com/market-intelligence/deposit-competition-loans-outpace-deposits | 多实例轮询；英文慢且首条相关度低 |
| seznam_search | 5 / 2.72s / https://xvanoce.cz/ | 5 / 2.47s / https://www.financecalendar.com/event/fomc-rate-decision-october-2026/ | 现有插件，有返回但中文首条不相关 |
| so360 | 0 / 1.67s / — | 0 / 1.36s / — | 日志 `provider=empty(so360 reason=anti_bot_captcha_redirect)` |
| tavily_search | 0 / 0.00s / — | 0 / 0.00s / — | 无 `TAVILY_API_KEY`，自动跳过不发请求 |
| toutiao | 5 / 1.62s / https://weitoutiao.zjurl.cn/ugc/share/wap/thread/1847849898754131/?channel= | 5 / 2.16s / https://www.163.com/dy/article/L70GIFR705399CGD.html | 本次 5/5，历史曾不稳定 |
| wikipedia | 0 / 24.21s / — | 0 / 24.16s / — | 本机超时返回空 |

结论如实：本机实际稳定能出官方结果的仍是 **baidu + bing** 双源，searxng/seznam/toutiao 可作补充但相关度/耗时波动；DDG/News RSS/wikipedia 受本机网络或目标站重定向影响返回空，so360 captcha 无解。探针仅证明搜索/抓取代码通路，不代表联网答题能力，本地/官方 API 耗时不可外推线上；`evals/live_web/` 仍为 draft，blocked by owner，不冻结不跑分。
