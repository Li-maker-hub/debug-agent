# debug-agent — Harness Bench 通用任务求解 Agent

面向网页检索、多跳调查、表格/数值分析、编程、密码与编码等混合任务的统一工具调用 Agent；不硬编码题目或答案，按需加载 `skills/` 中的 playbook，核心实现位于 `dsh/` 包。

## 快速开始

依赖（Python 3.12+）：`pip install requests beautifulsoup4 pillow numpy onnxruntime`

```powershell
python agent.py --baseurl <url> --key <token> prompt "<task>"
```

六种等价传参形式：

- `python agent.py --baseurl <url> --key <token> prompt "<task>"`（空格形式）
- `python agent.py --baseurl=<url> --key=<token> --prompt="<task>"`（等号形式）
- `python agent.py --baseurl <url> --key <token> "<task>"`（末尾裸题面）
- `python agent.py --baseurl <url> --key <token> --task "<task>"` 或 `--input "<task>"`（别名）
- 通过 stdin 传入题面
- 通过环境变量 `HB_PROMPT` 传入题面

缺参时退出码为 2，用法打印到 stderr。成功后 stdout 严格只有三行：

```xml
<hb_result>
{"answer": "...", "outputs": [], "trace": "..."}
</hb_result>
```

`outputs` 是产物路径列表；`trace` 是 trace 文件路径；致命异常也兜底输出该三行结构并返回退出码 0（日志走 stderr）。

## 目录结构

- `agent.py`：薄入口（CLI → `run_agent` → `<hb_result>`）；`agent_contract.py`、`agent_memory.py`：兼容 shim。
- `dsh/` 核心包：`dsh/config.py`、`dsh/loop.py`、`dsh/model.py`、`dsh/decision.py`、`dsh/answer.py`、`dsh/memory.py`、`dsh/fetching.py`、`dsh/workspace.py`、`dsh/sandbox.py`、`dsh/tools.py`、`dsh/providers.py`、`dsh/skills.py`、`dsh/net.py`、`dsh/textutil.py`、`dsh/trace.py`、`dsh/prompts.py`、`dsh/agent_contract.py`。
- `skills/`：playbook + 2 个 provider；示例：`skills/searxng_search/skill.json`、`skills/searxng_search/provider.py`、`skills/crypto_cipher/skill.json`、`skills/attachment_clues/ocr.py`。大资产（`skills/attachment_clues/rec.onnx` 等）通过 release 资产分发，不入 git 跟踪，见下文“大资产”。
- `tests/`：`test_agent_core.py`、`test_invariants.py`、`test_sandbox_paths.py`、`test_structured_finalizer.py`、`test_contract_model.py`、`test_report_metrics.py`、`test_skill_lint.py`、`test_run_heldout.py`、`test_verify_live_web.py`、`fixtures/minimal_loop_trace.json`。
- `evals/`：`run_eval.py` 离线回放回归套件（3 个手写 smoke case + 8 个脱敏真实 trace 冻结回放 case）、`run_heldout.py` 真实模型 held-out/OOD runner、`replay_model.py` 本地 OpenAI 兼容回放服务、`heldout/` 冻结 held-out 集、`ood/` 分布外鲁棒集、`live_web/` 真联网检索草案（draft，未冻结、不跑不计分，含人工核验清单）；详见 `evals/README.md`。
- `scripts/`：`check.ps1` 一键检查、`skill_lint.py` playbook 五段与黑名单校验、`fetch_assets.py` 大资产校验/拉取、`report_metrics.py` 主指标/契约调用统计/失败分类与冻结 manifest 校验、`verify_live_web.py` live_web 草案结构与来源可达性核验清单生成。
- 入口：`dsh_agent.cmd`（调用 `agent.py`）与 `dsh_agent.exe`（由 `tools/launcher.cs` 编译的启动器，release 资产）。
- `tools/launcher.cs`、`tools/crypto_cli.cpp`、`README.md`、`CHANGELOG.md`。

## 大资产（不入 git 跟踪）

以下二进制/模型资产已从 git 跟踪移除，作为 release 资产分发。克隆仓库后先拉取到对应路径并校验 SHA-256：

- 检查本地资产：`python scripts/fetch_assets.py --check`
- 拉取资产：`$env:HB_ASSET_BASE_URL="<release 资产基址>"; python scripts/fetch_assets.py --fetch`

| 路径 | 用途 | 大小（字节） | SHA-256 |
|---|---|---|---|
| `skills/attachment_clues/rec.onnx` | 本地 OCR（PP-OCR rec 模型） | 10857958 | `48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b` |
| `dsh_agent.exe` | `tools/launcher.cs` 编译的 Windows 启动器 | 6144 | `d9a2838fc6110d5c98a3af29c19c501f2782d88ae3cc2e94033420ef33da0bc1` |
| `tools/crypto_cli.exe` | `tools/crypto_cli.cpp` 编译的密码学加速器 | 318464 | `14f861b49039a68d7541a922295433555181ba56ad134b8d6d296ff686621531` |

`skills/crypto_cipher/ngrams.bin.gz`（313025 字节，SHA-256 `c6e671cedb004ce2ba1e342085f3ce4be2041ce0d04e653c17ce24d3491940ad`）随仓库提供，首次调用密码评分时才解压加载。

## 运行契约与产物

- 运行在 `Path.cwd()` 生成 `agent_trace.jsonl`（字段 `seq/turn/time/role/end_time`，`time` 单调不降，`end_time >= time`）和 `downloads/` 目录；任务预算评估结果写入 debug summary 的 `task_score`/`gate`，不再生成日志型 `decision_trace.jsonl`。
- 9 个工具名与入参 schema 保持不变：`web_search`、`web_fetch`、`crawl`、`run_python`、`run_command`、`read_file`、`write_file`、`list_files`、`use_skill`。

| 环境变量 | 作用 |
|---|---|
| `HB_PROMPT` | 通过环境变量传入题面 |
| `HB_MODEL` | 覆盖模型名 |
| `HB_MAX_ROUNDS` / `HB_MAX_WEB_ROUNDS` | 轮次上限覆盖（默认 16 / 16） |
| `HB_SOFT_DEADLINE` / `HB_HARD_DEADLINE` | 软截止 125s / 硬截止 166s |
| `HB_STRICT_SANDBOX` | 严格沙箱开关（默认开启，`0` 关闭） |
| `HB_ALLOW_EXTERNAL_PATHS` | 允许读写工作区外路径（默认 0） |
| `HB_PROVIDER_ALLOWLIST` | provider 插件白名单（逗号分隔） |
| `HB_ALLOW_UNTRUSTED_PROVIDER_PLUGINS` | 放行未声明 `trusted: true` 的 provider 插件 |
| `HB_PYTHON` | `dsh_agent.cmd` 指定的 Python 解释器 |
| `HB_AGENT_LOG` / `HB_AGENT_DEBUG_DIR` | 诊断日志路径 / 逐题 debug summary 目录 |

## 写一个技能

每个技能位于 `skills` 下的独立子目录，并包含合法的 `skill.json`。

- playbook 最小字段：`name`、`type: "playbook"`、`description`、`when_to_use`、`completion_criteria`、`exit_criteria`、`anti_patterns`、`capabilities`、`prompt`（同目录 Markdown 文件）；`playbook.md` 必须包含 `when_to_use`/`steps`/`completion_criteria`/`exit_criteria`/`anti_patterns` 五个非空 `## ` 段，并与 `skill.json` 对应字段一致，`python scripts/skill_lint.py` 会校验。模型通过 `use_skill(name)` 按需展开。示例见 `skills/crypto_cipher/skill.json`。
- provider 最小字段：`type: "provider"`、`"trusted": true`、`entrypoint: "provider.py:search"`；入口须为 `skills` 目录内的 `.py` 文件且小于 512KB。接口返回 `list[dict(url,title,snippet,source)]`，参考 `skills/searxng_search/provider.py` 与 `skills/searxng_search/skill.json`。

## 测试

```powershell
python -m unittest discover -s tests
```

当前测试数：以 `python -m unittest discover -s tests` 实跑输出为准，当前为 **191**（`tests/test_agent_core.py` + `tests/test_invariants.py` + `tests/test_sandbox_paths.py` + `tests/test_structured_finalizer.py` + `tests/test_contract_model.py` + `tests/test_report_metrics.py` + `tests/test_skill_lint.py` + `tests/test_run_heldout.py` + `tests/test_verify_live_web.py`）。

一键检查（py_compile + unittest + skill_lint + 提示词/术语门禁 + ruff）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/check.ps1
```

## 评测与指标

- 离线回放回归套件：`python evals/run_eval.py`（当前 11/11 通过；包含 3 个手写 smoke case 与 8 个脱敏真实 trace 回放 case，模型输出冻结）。
- 真实模型 held-out/OOD runner：先设置 `BASE_URL` / `API_KEY` / `HB_MODEL`（或传 `--base-url` / `--api-key` / `--model`）后运行
  `python evals/run_heldout.py`；OOD 加
  `--tasks evals/ood/tasks.jsonl --answers evals/ood/answers.jsonl --runs-root evals/ood_runs`；冒烟用 `--only w01,w02` 或 `--limit N`；产物写入 `evals/heldout_runs/<时间戳>/`（OOD 为 `evals/ood_runs/`）并自动生成 `metrics.json`，详见 `evals/README.md`。
- held-out 与 OOD 集题目/答案分区冻结，先冻结再调、调完才看分，详见 `evals/heldout/README.md` 与 `evals/ood/README.md`。
- `evals/live_web/` 是 20 题真联网检索草案（多跳/时效/官方页面，无 `files`）：manifest 标 `status: draft`、`frozen: false`，需主人人工核验答案后由主人冻结 v1，本轮不计入成绩、不跑模型。核验脚手架：`python scripts/verify_live_web.py`（默认用 requests 检查来源 URL 可达性并写入 `evals/live_web/VERIFY_CHECKLIST.md`；`--offline` 跳过网络检查）；脚本只读 tasks/draft、不改答案与 manifest、不冻结、不跑模型。
- 指标报告：`python scripts/report_metrics.py --input evals/report.json`；主指标为任务成功率 / 字段级准确率 / 拒答率 / 误拒率 / 平均轮次 / token，超时与格式错误仅作为 health 指标，失败归入 8 类（检索未召回 / 证据矛盾 / 格式错 / 门禁误杀 / 超时 / 算错 / 契约误判 / 模型拒答）。

### 首考成绩（heldout-v2）与 OOD 分布外水位

模型 `deepseek-v4.1-flash`，本地快代理，4 并发；全部为冻结集新时间戳 run 目录结果。

| 指标 | heldout-v2 首跑 | heldout-v2 复跑 | OOD 首考 | OOD 全量复跑 |
|---|---:|---:|---:|---:|
| run 目录 | `evals/heldout_runs/20261226_180052` | `evals/heldout_runs/20261226_211927` | `evals/ood_runs/20261226_193116` | `evals/ood_runs/20261226_211835` |
| 任务成功率 | 97.5% (117/120) | **98.3% (118/120)** | 97.2% (35/36) | **100.0% (36/36)** |
| 字段级准确率 | 97.5% | 98.3% | 97.2% | 100.0% |
| 拒答率 | 0.8% (1) | 0.0% (0) | 2.8% (1) | 0.0% (0) |
| 误拒率 | 0.8% (1/120) | 0.0% (0/120) | 2.8% (1/36) | 0.0% (0/36) |
| 平均轮次 | 3.592 | 3.575 | 3.722 | 3.639 |
| 平均 Token | 9734.7 | 9418.8 | 10011.4 | 9710.5 |
| 总 Token | 1,168,165 | 1,130,260 | 360,411 | 349,578 |
| 平均耗时 | 4.969s | 3.826s | 4.738s | 4.640s |
| 总耗时 (wall) | 150.656s | 116.891s | 44.203s | 43.297s |
| Health（超时/格式错/进程异常） | 全绿（0/0/0） | 全绿（0/0/0） | 全绿（0/0/0） | 全绿（0/0/0） |
| Contract 模型调用 | 55 次 / 45.8%（重算，占模型调用 11.3%） | 5 次 / 4.2%（占模型调用 1.6%） | 0 次 / 0.0% | 1 次 / 2.8%（占模型调用 1.0%） |
| 失败分布 | retrieval_miss 1、gate_false_reject 1、wrong_answer 1 | retrieval_miss 2（其余 7 类为 0） | gate_false_reject 1（其余 7 类为 0） | 全 0（8 类） |

分项成功率：heldout-v2 复跑 6 类为 code 20/20、crypto 20/20、file 20/20、reasoning 20/20、table 20/20、web 18/20（首跑 crypto 19/20、web 18/20，其余 4 类 20/20）；OOD 全量复跑 6 类全部 6/6（首考 crypto 5/6，其余 5 类 6/6）。完整分项、拒答率与耗时表见 `evals/README.md`。

修复复跑验收：
- `w07` 单题复跑（`evals/heldout_runs/20261226_211813`）：输出 `10:07`，`gate.ok=true`，4 轮 / 11,640 tokens / 4.593s，contract fallback 0 次。
- `o_k01` 单题复跑（`evals/ood_runs/20261226_211818`）：输出完整大写多词明文，`gate.ok=true`，3 轮 / 8,224 tokens / 3.406s，contract fallback 0 次。
- heldout 复跑新增失败 `w02`、`w10` 归入 `retrieval_miss`；不再有 `gate_false_reject` / 拒答 / 误拒。

**OOD（英文/注入/干扰/镜像站）才是分布外水位**：OOD 首考 97.2%（唯一失败为 `o_k01` 被 `truncated_long_answer` 误杀），修复截断前缀判定与双语契约信号后全量复跑 100.0% (36/36)。但 OOD 仅 36 题，且 heldout-v2/OOD 的 web 类都是本地镜像 HTML，不能替代真联网能力评估；`evals/live_web/` 仍是 20 题 draft（`frozen: false`），需主人按 `VERIFY_CHECKLIST.md` 逐题核验并冻结 v1 后再跑一局真联网检索。

**耗时口径提醒**：以上均为本地快代理成绩，**本地快代理 4.97s/题（复跑 3.83s/题）不可外推到线上**（线上单轮约 17s；P0-3 已加 60s 剩余预算安全阀并收紧纯格式题契约触发，但线上总耗时与超时率需在线上代理实测）。

## Known limitations

- strict 沙箱（AST/正则黑名单 + 进程内 audit hook）只用于防误操作，**不是安全边界**；真正隔离需要容器或受限用户。
- 本地 OCR：`skills/attachment_clues/ocr.py` + `skills/attachment_clues/rec.onnx`（PP-OCR rec 模型，release 资产；SHA-256 见“大资产”表）。
- 历史迭代日志中的分数、Token 与评测结论来自内部实验目录，未随本仓库提供，不可复现；详见 `CHANGELOG.md`。
- 已完成依赖倒置：FetchService 通过构造注入 `(workspace, providers, net_policy, downloader)` 获得协作者，不再回指 ToolExecutor。
