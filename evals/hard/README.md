# hard-v1 frozen evaluation set

`hard-v1` 是 Phase 2 新建的难度卷：**42 题 = 6 类 × 7 题**，类别为
`web`、`table`、`code`、`crypto`、`file`、`reasoning`。题目全部自包含在
`tasks.jsonl`（本地镜像站/数据/多文件代码小仓库放在每题的 `files` 中），
不依赖外部网络；所有答案均单独保存在 `answers.jsonl`，草稿推导与可复算依据见
`draft_answers.md`。

## Freeze policy（先冻结再跑，冻结后不改）

1. **先冻结再跑**：`tasks.jsonl`、`answers.jsonl`、`manifest.json` 冻结后不得原地修改；
   如需修正，另起新版本（如 `hard-v2`）并更新 manifest 与 SHA-256。
2. **调题不看答案**：开发/调优 agent 时只读 `tasks.jsonl`；`answers.jsonl` 只允许评测脚本读取。
3. **全量跑完再看聚合分**：先完整跑完 42 题，再用 `scripts/report_metrics.py` 对答案评分。
4. **任何改动必须重冻结**：修改 tasks/answers 会使下方 sha256 失效并需要升级 version。

## 题型分布（6 类 × 7 题）

- `web`：3 跳以上本地镜像站点（首页 → 目录 → 详情 → 勘误/校准/通告），含旧稿干扰、冲突记录与跨页计算。
- `table`：长表格/多表交叉（订单×退货×汇率、去重就诊、长成绩表、区间费率、同比、闭馆日罚款、循环赛排名）。
- `code`：多文件 Python 小仓库缺陷修复（需读 README/测试/多模块源码，修复后运行 `main.py` 得到答案）。
- `reasoning`：需二次验算/反直觉的多步推理（平均速度陷阱、贝叶斯阳性预测值、闰年星期日跳班、圆排列、工程合作、同余发车、逻辑排班）。
- `crypto`：组合编码与古典密码（Base64+ROT13+栅栏、Base32+凯撒、零宽字符隐写、列换位+反转、摩斯+凯撒、Bacon+凯撒、Playfair）。
- `file`：多文件统计（轮转日志去重、多月发票+抵扣、配置合规、传感器中位数、递归 TODO 计数、访问日志 Top 路径、包清单筛选求和）。

## score_task label 分布（进 Phase 2 前预检）

```powershell
python scripts/label_distribution.py evals/hard --min-medium-hard 0.5
```

草稿/冻结版分布：**medium 42 / 42（100%），hard 0，simple 0**；medium+hard 占比 **100% ≥ 50%**，
满足“medium/hard 占大半”要求。完整 JSON 见 `label_distribution.json`。

## Files and isolation

- `tasks.jsonl` — 每行一个任务：`id`, `category`, `prompt`, `difficulty`（均为 `hard`）, `tags`, `files`（相对工作区路径 → 文件内容）。
- `answers.jsonl` — 独立答案与 grader spec（`answer`, `grader`, `accept`/`tolerance`），绝不注入 agent 工作区。
- `draft_answers.md` — 每题 draft 答案、推导步骤与来源文件/站点页面（可复算依据）。
- `manifest.json` — 版本、冻结时间、类别计数、SHA-256 与冻结策略。
- `label_distribution.json` — `DecisionRecorder.score_task` 的 label 分布统计。

## Verify the freeze

```powershell
python scripts/report_metrics.py --verify-manifests
```

或单目录验证：

```powershell
python scripts/report_metrics.py --verify-manifest evals/hard
```

## Scoring

```powershell
python evals/run_heldout.py --tasks evals/hard/tasks.jsonl --answers evals/hard/answers.jsonl --runs-root evals/hard_runs
python scripts/report_metrics.py --input evals/hard_runs/<run_dir> --answers evals/hard/answers.jsonl
```

目标基线区间为 40%–70% 任务成功率（当前 agent 必须拿不全分）；baseline 与后续升级的 A/B 成绩记录在 `evals/README.md` 与根 `README.md`。