# hard-v2 subset A/B (P0-1)

冻结卷 `evals/hard2/` 保持不变；本目录只读抽取子集用于低额度 A/B。
原始任务书要求固定抽 20 题（12 hard 抽 ≥8、6 类均衡），因官方 API 余额有限，
按任务书允许的降级方案改为 **12 题**（6 类 × 2，6 hard + 6 medium）。
详见 `subset.json`（含 `downgraded_from: 20`、抽法、prompt sha256）。

- `tasks.jsonl` / `answers.jsonl`：从 `evals/hard2/` 过滤得到的 12 题副本（冻结卷未改）。
- 子集 IDs：`h2_w01, h2_w03, h2_t01, h2_t03, h2_c01, h2_c03, h2_r01, h2_r03, h2_k01, h2_k03, h2_f01, h2_f03`
- 类别：web/table/code/reasoning/crypto/file 各 2 题；hard 为每类第 1 题，medium 为每类第 3 题。
- audit 说明：`scripts/answer_audit.py` 对 hard-v2 全量 42 题仅 1 题 suspect（`h2_k04`，不在本子集内），因此本表无需标 `*`。

## 配置与命令

官方 API（`https://api.deepseek.com`，`deepseek-flash`，`--parallel 1` 慢速单并发），
每组前用 `--only` 单题探活；正式运行均新建 run 目录。

- G1 baseline：`HB_PLAN=0 HB_VERIFY=0 HB_REFLECTION=0 HB_SAMPLES=1 HB_MODEL_ROUTING=0`
  - run: `evals/hard2_ab_runs/20261227_101702`
- G4 全开：`HB_PLAN=1 HB_VERIFY=1 HB_REFLECTION=1 HB_SAMPLES=1 HB_MODEL_ROUTING=0`
  - run: `evals/hard2_ab_runs/20261227_102421`
- G5（G4 + `HB_SAMPLES=3`）：**未跑**。G4 后官方余额 6.08 CNY，需优先保证后续 P0-3 线上剖面、
  heldout/OOD 引用回归与 T15 A/B 的额度，故如实省略，不用无效样本充数。

## 结果表（每组各 1 次，n=12）

| 组 | 成功率(总) | web | table | code | reasoning | crypto | file | 平均轮次 | 平均 Token | 总 Token | 平均耗时(s) | 总耗时(s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| G1 baseline | 100.0% (12/12) | 100% (2/2) | 100% (2/2) | 100% (2/2) | 100% (2/2) | 100% (2/2) | 100% (2/2) | 13.333 | 108,459.3 | 1,301,512 | 25.999 | 312.0 |
| G4 全开 | 91.67% (11/12) | 50% (1/2) | 100% (2/2) | 100% (2/2) | 100% (2/2) | 100% (2/2) | 100% (2/2) | 11.667 | 103,129.1 | 1,237,549 | 32.436 | 389.5 |
| 差值 G4−G1 | **−8.33pt** | −50pt | 0 | 0 | 0 | 0 | 0 | −1.666 | −5,330.2 (−4.9%) | −63,963 (−4.9%) | +6.437 (+24.8%) | +77.5 |

> 单次、n=12，单题权重 8.33pt；G4 唯一错题为 `h2_w01`（web/hard，输出封签错误），
> 不构成统计显著差异，也不能外推线上水位。

## 触发与 Verifier 统计

| 信号 | G1 | G4 |
|---|---|---|
| Plan 触发 | 0/12 (disabled=12) | 12/12 (model=8, fallback=4) |
| Verify 触发 | 0/12 | 12/12 |
| Verifier verdict | — | revise=10, pass=2, corrected_used=0 |
| Reflection | 0 任务 / 0 次 | 1 任务 / 1 次 |
| Best-of-N samples | 0/12 (avg=1.0) | 0/12 (avg=1.0) |
| 模型路由 | 0/12 | 0/12 |

专项消耗（官方余额观测）：
- G1 阶段（含探活 1 题 257,427 tokens）：余额 8.71 → 7.80 CNY；G1 正式 12 题总 Token = 1,301,512。
- G4 阶段（含探活 1 题 338,875 tokens）：余额 7.80 → 6.08 CNY；G4 正式 12 题总 Token = 1,237,549。
- 本表为官方 API 单并发观测；历史本地快代理耗时不可外推线上。

## 结论（值不值）

**本子集上 G4 不值**：成功率反而下降 8.33pt（1 题），总 Token 仅降 4.9%，平均耗时升 24.8%；
Plan 12 次触发中 4 次退化为 fallback，Verify 触发 12 次 revise 10 次但 `corrected_used=0`，
Reflection 仅 1 次，未带来可验证的改对收益。样本小、波动大，暂不建议默认全开。