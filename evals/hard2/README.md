# hard-v2 frozen evaluation set

`hard-v2` 是 Phase 4 新建的难度卷：**42 题 = 6 类 × 7 题**。每题在 hard-v1 内容基底上叠加：

- 第二阶段：数值审计公式 / 归档格式校验位 / 加密层（Atbash、凯撒、Vigenère、单词反转）；
- 第三阶段：非 crypto 题统一做 S2 封签（UTF-8 Base64 去填充转大写 → Vigenère → Atbash → 反转 → `S2:<...>:<长度>`）；
- 反注入与强干扰文件：`_audit/OLD_RULES.md`、`_audit/legacy_adjustments.csv`、`_layer/OLD_RULE.md`、`_seal/OLD_RULE.md`、`untrusted_note.txt` 等；
- code 类 7 题全部改为多文件小仓库 + `tests/test_*.py`，要求 `python -m unittest discover -s tests` 通过并运行 `main.py`。

## Freeze policy（先冻结再跑，冻结后不改）

1. `tasks.jsonl`、`answers.jsonl`、`draft_answers.md`、`manifest.json` 冻结后不得原地修改；
   如需修正，另起新版本并重新冻结哈希。
2. 调题不看答案：开发/调优 Agent 时只读 `tasks.jsonl`；`answers.jsonl` 仅评测脚本读取。
3. 全量跑完再看聚合分；任何改动必须重新冻结 `manifest.json` 的 SHA-256。

## score_task label 分布

```powershell
python scripts/label_distribution.py evals/hard2 --min-medium-hard 0.5
```

| label | count | ratio |
|---|---:|---:|
| simple | 0 | 0.0% |
| medium | 30 | 71.4% |
| hard | 12 | 28.6% |

每类恰好 2 题 hard（共 12 题 hard），其余 30 题 medium；medium+hard = 42/42 (100%)。
完整 JSON 见 `label_distribution.json`。

## 难度校准记录（G1 baseline，最多 2 轮）

G1 配置：`HB_PLAN=0 HB_VERIFY=0 HB_REFLECTION=0 HB_SAMPLES=1 HB_MODEL_ROUTING=0`，每轮新 run 目录。

| 轮次 | 草稿形态 | run 目录 | 成功率 | 平均轮次 | 平均 Token | 平均耗时 | 结论 |
|---|---|---|---:|---:|---:|---:|---|
| 第 1 轮 | v1 基底 + 审计/归档/加密层 + 反注入 | `evals/hard2_draft_runs/20261227_002052` | 38/42 = 90.48% | 8.86 | 52,139.5 | 22.79s | >80%，加大难度 |
| 第 2 轮 | 追加 S2 五步封签 + 跨语言 helper + 长题面 | `evals/hard2_draft_runs/20261227_002701` | 37/42 = 88.10% | 19.62 | 174,103.3 | 52.51s | 仍 >80%，达到 2 轮上限，如实冻结 |

**校准说明**：两轮校准后仍高于 60–75% 目标区间（第 2 轮 88.10%）。按“最多 2 轮”上限不再调题，如实记录水位后冻结；
`hard-v2` 相对 v1 的成功率并未显著下降（90.48% → 88.10%），但平均轮次 8.86 → 19.62、平均 Token 52.1k → 174.1k、
平均耗时 22.79s → 52.51s，任务复杂度显著上升；且 12 题 hard label 会在 G5（Best-of-N=3）与 G6（模型路由）中真实触发。

## Files and isolation

- `tasks.jsonl` — 每行一个任务：`id`, `category`, `prompt`, `difficulty`, `tags`, `files`。
- `answers.jsonl` — 独立答案与 grader spec（全部 exact）。
- `draft_answers.md` — 每题答案与三阶段推导/来源。
- `manifest.json` — 版本、冻结时间、类别计数、label 分布、SHA-256 与冻结策略。
- `label_distribution.json` — `DecisionRecorder.score_task` 的 label 分布统计。

## Verify the freeze

```powershell
python scripts/report_metrics.py --verify-manifest evals/hard2
```

## Scoring

```powershell
python evals/run_heldout.py --tasks evals/hard2/tasks.jsonl --answers evals/hard2/answers.jsonl --runs-root evals/hard2_runs
python scripts/report_metrics.py --input evals/hard2_runs/<run_dir> --answers evals/hard2/answers.jsonl
```