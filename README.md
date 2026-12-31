# debug-agent — Harness Bench 通用任务求解 Agent

面向网页检索、多跳调查、表格/数值分析、编程、密码与编码等混合任务的统一工具调用 Agent；不硬编码题目或答案，按需加载 `skills/` 中的 playbook，核心实现位于 `dsh/` 包。

## 快速开始

依赖（Python 3.12+）：`pip install requests beautifulsoup4 pillow numpy onnxruntime`

> **Harness Bench runner 入口要求（重要）**：线上提交时 `harness-bench run ... -- <Agent>` 请传 **`dsh_agent.exe` 的绝对路径**，不要传 `dsh_agent.cmd`。runner 通过 `promptWithAssets` 把多行题面和 `[附件 N](https://...)` 附件链接拼在换行后，`.cmd` 的 `%*` 批处理转发会在第一个换行处截断题面并丢失全部附件链接；`dsh_agent.exe`（`tools/launcher.cs` 编译）使用 `UseShellExecute=false` 和逐参数引号转义直调 Python，能完整传递多行 prompt 与附件 URL。

### 线上 runner 稳定性加固（本轮未提交 runner，仅本地修复）

- **CLI 硬退出**：真实 CLI 进程在打印并 flush `<hb_result>` 后执行 `os._exit(0)`（可用 `HB_NO_HARD_EXIT=1` 关闭；`main()` 函数仍正常返回 int，兼容进程内单测），防止超时工具遗留的非守护 `ThreadPoolExecutor` 线程在 Python 退出钩子中被 join，造成“答案已产出但 runner 判 180s 超时”。`executor.close()`（浏览器关闭）也加上 4s 上限。
- **抓取总墙钟超时**：`FetchDownloader.read_response` 除 requests 单次读超时外新增总下载 wall deadline（`max(5s, timeout)`），到点关闭连接抛 `TimeoutError`，杜绝慢速涓流 PDF 在工具报超时后继续下载 90 多秒。
- **线程池非阻塞收尾**：搜索批量、`web_fetch` 批量（内部批次预算默认 22s，可用 `HB_FETCH_BATCH_BUDGET_S` 调整）、`crawl` 波次与并行工具调度全部改为 `shutdown(wait=False, cancel_futures=True)` 且限时收集结果；单轮工具批次窗口限制为 `min(25s, 剩余预算*30%)`；撞轮数上限后的 wrap-up 步不再执行新工具调用，直接收尾；`needs_tool_round` 的“请先调用工具”重导次数封顶为 2 次（对齐 `coverage_redirects`），避免模型坚持不调工具时原地空转 9 轮烧光预算。
- **门禁与 rescue 收敛**：修复已通过门禁后因 `final_gate.get("reasons") or reasons` 回退到旧失败原因而继续重试的 bug；门禁 retry 使用 `disable_thinking=True`，不再仅因“发生过 gate_retry”就嵌套调用一次 Verifier，并按最近模型实测耗时动态判断剩余预算是否足够支撑下一次重试；refusal rescue 拒绝接受“目录下有两个镜像文件”这类文件清单元描述答案。
- **共享 cwd 与附件保护**：严格沙箱下 `run_python` 的工作区 `.py` 预扫描只针对本题代码实际 import 的本地模块（无关残留脚本不再连坐封禁 Python，运行时 audit hook 仍拦截网络/子进程事件）；`[附件 N](url)` 提取后钉入 system prompt，要求优先用 `web_fetch` 拉取本题附件、二进制密文用 `rb` 读取，且当 `downloads/` 在启动时已有前序题目文件时向 Constraints 注入防误用提示。
- **凭据脱敏**：trace 记录字段、`<hb_result>` 的 `answer` 与 `outputs` 文本统一经过 `redact_sensitive`（短于 8 字符的 key 不做裸子串替换以避免污染普通单词），继续只向 runner 下发的 `base_url`/`key` 发起模型请求。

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
- `dsh/` 核心包：`dsh/config.py`、`dsh/loop.py`、`dsh/model.py`、`dsh/decision.py`、`dsh/answer.py`、`dsh/memory.py`、`dsh/fetching.py`、`dsh/workspace.py`、`dsh/sandbox.py`、`dsh/tools.py`、`dsh/browser.py`（Phase 4 headless 浏览器工具）、`dsh/providers.py`、`dsh/skills.py`、`dsh/net.py`、`dsh/textutil.py`、`dsh/trace.py`、`dsh/prompts.py`、`dsh/plan_verify.py`（Phase 1 规划/校验/采样/路由纯逻辑）、`dsh/agent_contract.py`。
- `skills/`：playbook + 7 个 provider 插件（`searxng_search`、`seznam_search`、`duckduckgo_search`、`bing_news_rss`、`google_news_rss`、可选有 key 的 `brave_search`/`tavily_search`）；示例：`skills/searxng_search/skill.json`、`skills/searxng_search/provider.py`、`skills/crypto_cipher/skill.json`、`skills/attachment_clues/ocr.py`、`skills/attachment_clues/chart.py`（含 y 轴刻度校准与数值抽取）、`skills/attachment_clues/doc_tables.py`（PDF/CSV/XLSX 表格抽取与跨文件汇总）。大资产（`skills/attachment_clues/rec.onnx` 等）通过 release 资产分发，不入 git 跟踪，见下文“大资产”。
- `tests/`：`test_agent_core.py`、`test_invariants.py`、`test_sandbox_paths.py`、`test_structured_finalizer.py`、`test_contract_model.py`、`test_report_metrics.py`、`test_skill_lint.py`、`test_run_heldout.py`、`test_verify_live_web.py`、`test_aggregate_runs.py`、`test_contract_audit.py`、`test_phase1_plan_verify.py`、`test_label_distribution.py`、`test_phase2_fixes.py`、`test_verifier_probe.py`、`test_phase3_evidence_store.py`、`test_phase3_citations.py`、`test_phase4_citations_verify.py`、`test_phase4_tools.py`、`test_answer_audit.py`、`test_phase5_citations_recall.py`、`test_failure_miner.py`、`test_playbook_propose.py`、`fixtures/minimal_loop_trace.json`。
- `evals/`：`run_eval.py` 离线回放回归套件（3 个手写 smoke case + 8 个脱敏真实 trace 冻结回放 case）、`run_heldout.py` 真实模型 held-out/OOD/hard runner（支持 `--repeat N` 稳定性复跑）、`replay_model.py` 本地 OpenAI 兼容回放服务、`heldout/` 冻结 held-out 集、`ood/` 分布外鲁棒集、`hard/` hard-v1 难度卷（42 题，6 类 × 7）、`hard2/` hard-v2 冻结难度卷（42 题、12 hard / 30 medium，见 `evals/hard2/README.md`）、`diagnostics/` Verifier 离线 probe 报告、`live_web/` 真联网检索草案（draft，未冻结、不跑不计分，含人工核验清单）；详见 `evals/README.md`。
- `scripts/`：`check.ps1` 一键检查、`skill_lint.py` playbook 五段与黑名单校验、`fetch_assets.py` 大资产校验/拉取、`report_metrics.py` 主指标/契约调用统计/失败分类/Phase 1 信号/difficulty×category 双维度与冻结 manifest 校验（支持 `--verify-manifest <dir>`）、`verify_live_web.py` live_web 草案结构与来源可达性核验清单生成（`detail` 记录 HTTP 状态/最终 URL/错误类型，非 2xx 标 ⚠️）、`aggregate_runs.py` 多 run 均值/标准差聚合（含双维度与 `--answers` 不稳定题清单）、`label_distribution.py` score_task label 分布统计、`contract_audit.py` fallback 契约信号只读审计、`answer_audit.py` 答案可复算审计（数值算式复算/文本矛盾检测，输出 diagnostics md+json）、`failure_miner.py` 多 run 失败聚合与脱敏样例、`playbook_propose.py` 基于失败挖掘的 playbook 提案生成与校验（`--apply` 仅改 playbook 与同步字段）；提案记录在 `docs/experiments/`。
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

- 运行在 `Path.cwd()` 生成 `agent_trace.jsonl`（仅 runner 协议角色 `user`/`assistant`/`tool`，字段 `seq/turn/time/role/end_time`，`time` 单调不降，`end_time >= time`）和 `downloads/` 目录；规划/校验/反思/拒答救援等内部阶段调试事件写到独立的 `agent_events.jsonl`（不作为 outputs 提交）；任务预算评估结果写入 debug summary 的 `task_score`/`gate`，不再生成日志型 `decision_trace.jsonl`。
- 12 个工具（Phase 4 新增 `apply_patch`、`browser`）：`web_search`、`web_fetch`、`crawl`、`web_links`、`run_python`、`run_command`、`read_file`、`write_file`、`list_files`、`use_skill`、`apply_patch`、`browser`。`apply_patch` 支持 unified diff 或 `path`+`old`+`new`、`dry_run`、失败/冲突原子回滚并返回命中行号；`browser`（Playwright headless）支持 `open/click/type/scroll/extract/close`，复用 `net.py` 的 SSRF 私网校验并限制超时/HTML 大小，HTML 与截图落盘 `downloads/`，缺少 Playwright/浏览器时返回 `ERROR: browser unavailable`（不崩不重试）。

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
| `HB_PLAN` | Phase 1 Planner：未设置时 medium/hard 开启、simple 跳过；`1` 全题开启；`0` 关闭 |
| `HB_VERIFY` | Phase 1 Verifier：默认开启，`0` 全局关闭（触发条件：label medium/hard、候选 warnings、此前 gate_retry） |
| `HB_SAMPLES` | Phase 1 Best-of-N 样本数（1–5）；未设置时 hard 默认 3、其他 1 |
| `HB_SAMPLES_SCOPE` | 显式 `HB_SAMPLES` 的作用范围：默认 `all`（历史语义，覆盖所有题）；`hard` 仅覆盖 hard 题，其他 label 保持 1（hard-only 口径 6×3+6×1=24 槽） |
| `HB_MODEL_ROUTING` | Phase 1 模型/预算路由总开关，默认关闭（`1` 开启） |
| `HB_MODEL_SMALL` / `HB_MODEL_LARGE` | 路由开启时 simple→small、hard→large，未设则沿用基础模型 |
| `HB_ROUTED_HARD_ROUND_BONUS` / `HB_ROUTED_HARD_TIME_BONUS` | 路由开启且 hard 档时追加轮次/时间预算（默认 2 轮 / 20s） |
| `HB_REFLECTION` / `HB_REFLECTION_MAX_ATTEMPTS` | Phase 1 Reflection 修订重试（默认开启，最多 2 次；`0` 保留旧单次 gate retry） |
| `HB_REFUSAL_RESCUE` | 拒答救援：finalize/verify 后、gate 前，若候选为纯拒答占位且已收集证据（`evidence_count()>0`），做 1 次无工具救援调用；默认开启，`0` 关闭（保留原拒答） |
| `HB_EVIDENCE_STORE` | Phase 3 Evidence Store：默认开，`0` 回退旧 digest/旧编号行为 |
| `HB_CITATIONS` | T10 引用作答与自动证据映射：默认开，`0` 关闭（`cited_evidence_rate` 回退为仅结构化输出引用） |
| `HB_CITE_RECALL` | P0-3 引用召回放宽：默认开（关键 token ≥60% 且 ≥2 个，或数值/URL/保守数值聚合命中即引用）；`0` 回退旧的“全部 token 独立出现”严格匹配 |
| `HB_BROWSER` | Phase 4 `browser` 工具开关：默认开，`0` 返回 `ERROR: browser unavailable: browser tool disabled by HB_BROWSER=0` |
| `HB_BROWSER_EXECUTABLE` | 可选，指定 Chromium/Chrome 可执行文件（否则自动探测本地 ms-playwright/系统 Chrome） |
| `HB_BROWSER_FALLBACK` | `web_fetch` 自动 browser 兜底开关（默认开，`0` 关闭）：403/412/451 或短文本 JS 壳且 browser 可用时渲染一次；单任务最多 2 次、剩余预算 <15s 跳过，失败保留原错误提示 |
| `HB_SEARCH_DISABLE_PROVIDERS` | 禁用搜索 provider 插件（逗号分隔，如 `so360,duckduckgo_search`）；被禁源在 fanout 前跳过 |
| `HB_PROVIDER_COOLDOWN_S` | provider 健康冷却秒数（默认 100，范围 5–600）；连续失败≥2 或 captcha 立即进入冷却，冷却中的源在 fanout 跳过 |
| `HB_SEARCH_QUERY_DEGRADE` / `HB_QUERY_DEGRADE` | `web_search` 空结果/低相关查询降级重试开关（默认开，`0` 关闭）：用去引号去标点、中文≤24字/英文≤6词的简化 query 重试 1 次 |
| `SEARXNG_URL` | 覆盖 SearXNG 公共实例（逗号分隔）；未设时使用 3 个默认公共实例轮询 + 失败 120s 冷却 |
| `BRAVE_API_KEY` / `TAVILY_API_KEY` | 可选 API key；缺少时对应 provider 自动跳过（不发请求、不报错、不重试） |
| `HB_APPLY_PATCH` | Phase 4 `apply_patch` 工具开关：默认开，`0` 返回 `ERROR: apply_patch disabled by HB_APPLY_PATCH=0` |

## 写一个技能

每个技能位于 `skills` 下的独立子目录，并包含合法的 `skill.json`。

- playbook 最小字段：`name`、`type: "playbook"`、`description`、`when_to_use`、`completion_criteria`、`exit_criteria`、`anti_patterns`、`capabilities`、`prompt`（同目录 Markdown 文件）；`playbook.md` 必须包含 `when_to_use`/`steps`/`completion_criteria`/`exit_criteria`/`anti_patterns` 五个非空 `## ` 段，并与 `skill.json` 对应字段一致，`python scripts/skill_lint.py` 会校验。模型通过 `use_skill(name)` 按需展开。示例见 `skills/crypto_cipher/skill.json`。
- provider 最小字段：`type: "provider"`、`"trusted": true`、`entrypoint: "provider.py:search"`；入口须为 `skills` 目录内的 `.py` 文件且小于 512KB。接口返回 `list[dict(url,title,snippet,source)]`，参考 `skills/searxng_search/provider.py` 与 `skills/searxng_search/skill.json`。

## 测试

```powershell
python -m unittest discover -s tests
```

当前测试数：以 `python -m unittest discover -s tests` 实跑输出为准，当前为 **300**（`tests/test_agent_core.py` + `tests/test_invariants.py` + `tests/test_sandbox_paths.py` + `tests/test_structured_finalizer.py` + `tests/test_contract_model.py` + `tests/test_report_metrics.py` + `tests/test_skill_lint.py` + `tests/test_run_heldout.py` + `tests/test_verify_live_web.py` + `tests/test_aggregate_runs.py` + `tests/test_contract_audit.py` + `tests/test_phase1_plan_verify.py` + `tests/test_label_distribution.py` + `tests/test_phase2_fixes.py` + `tests/test_verifier_probe.py` + `tests/test_phase3_evidence_store.py` + `tests/test_phase3_citations.py` + `tests/test_phase4_citations_verify.py` + `tests/test_phase4_tools.py` + `tests/test_answer_audit.py` + `tests/test_phase5_citations_recall.py` + `tests/test_failure_miner.py` + `tests/test_playbook_propose.py`）。

一键检查（py_compile + unittest + skill_lint + 提示词/术语门禁 + ruff）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/check.ps1
```

## 评测与指标

- 离线回放回归套件：`python evals/run_eval.py`（当前 11/11 通过；包含 3 个手写 smoke case 与 8 个脱敏真实 trace 回放 case，模型输出冻结）。
- 真实模型 held-out/OOD runner：先设置 `BASE_URL` / `API_KEY` / `HB_MODEL`（或传 `--base-url` / `--api-key` / `--model`）后运行
  `python evals/run_heldout.py`；OOD 加
  `--tasks evals/ood/tasks.jsonl --answers evals/ood/answers.jsonl --runs-root evals/ood_runs`；冒烟用 `--only w01,w02` 或 `--limit N`，稳定性复跑用 `--repeat N`（每次写入独立时间戳目录，不覆盖旧目录）；产物写入 `evals/heldout_runs/<时间戳>/`（OOD 为 `evals/ood_runs/`）并自动生成 `metrics.json`，详见 `evals/README.md`。runner 从每题 debug summary 的 `gate` 回填 `model_unavailable` / `submission_blocked` 并归一为 `error`，恢复 API 异常告警与 8 类失败统计；summary 缺失时回退旧逻辑并记 warning。
- held-out 与 OOD 集题目/答案分区冻结，先冻结再调、调完才看分，详见 `evals/heldout/README.md` 与 `evals/ood/README.md`。
- `evals/live_web/` 是 20 题真联网检索草案（多跳/时效/官方页面，无 `files`）：manifest 标 `status: draft`、`frozen: false`，需主人人工核验答案后由主人冻结 v1，本轮不计入成绩、不跑模型。核验脚手架：`python scripts/verify_live_web.py`（默认用 requests 检查来源 URL 可达性并写入 `evals/live_web/VERIFY_CHECKLIST.md`；每条记录 HTTP 状态 / 最终 URL / 错误类型，非 2xx 标 ⚠️“待主人人工打开确认/替换来源”；`--offline` 跳过网络检查）；当前清单 24/26 条 2xx，IMF 403 与 BLS ReadTimeout 两条标 ⚠️。脚本只读 tasks/draft、不改答案与 manifest、不冻结、不跑模型。
- 指标报告：`python scripts/report_metrics.py --input evals/report.json`；主指标为任务成功率 / 字段级准确率 / 拒答率 / 误拒率 / 平均轮次 / token，超时与格式错误仅作为 health 指标，失败归入 8 类（检索未召回 / 证据矛盾 / 格式错 / 门禁误杀 / 超时 / 算错 / 契约误判 / 模型拒答）。

### 成绩总表（Phase 6 收口，2026-12-27）

> 口径说明：除线上剖面外均为本地/官方 API `deepseek-flash`（`--parallel 1`）实测，**不可外推为线上 17s/轮服务水位**；hard-v1/hard-v2 的已知 GT 疑点按审计记录保留、不擅改冻结集。

| 评测/实验 | n | 成绩 | 成功率 | 关键细节 |
|---|---:|---|---:|---|
| heldout-v2 | 120 | 117–120/120（最新两次 repeat 均 117/120） | 97.50%（高 98.33%） | 最新引用 cited 86.7% / 89.2%（均 ≥85%）/ coverage 76.35%、80.97%；未达 ≥118/120 目标 1 题：w15 数值错（基线亦失败）、f04/f05 fallback_abstain、r08 前缀格式；详见 Phase 6 P1-1 |
| OOD 分布外 | 36 | 35–36/36（最新 36/36） | 100% | 最新引用 cited 88.89% / coverage 79.17%；health 全绿 |
| hard-v1 | 42 | 38/42 基线（draft 参考） | 90.48% | GT 已知问题 2 题：h_t05、h_k04 suspect（见 `evals/diagnostics/hard_v1_known_issues.md`），不改冻结集 |
| hard-v2 冻结卷 | 42 | 37/42（校准 2） | 88.10% | audit 发现 1 题 suspect：h2_k04；冻结文件只读 |
| hard2_ab G1 baseline | 12 | 12/12 | 100% | 1 sample，关闭 plan/verify/reflection；子集非冻结 |
| hard2_ab G4 校准前 v5 | 12 | 11/12 | 91.67% | revise 10（9 误伤）/ pass 2，corrected_used 0 |
| hard2_ab G4 校准后 v6 | 12 | 10/12 | 83.33% | revise 0 / pass 12（2 warnings），corrected_used 0；失败为模型拒答 |
| hard2_ab G4 校准 + 拒答救援 v7 | 12 | 11/12 | 91.67% | hard 5/6、medium 6/6；verify pass 11 / revise 1（corrected_used 1）；rescue 触发 1 / 接受 0 / 救回 0（`h2_w01` 仍拒答）；avg_elapsed 30.692s |
| hard2_ab 线上剖面 | 12 | 10/12 | 83.33% | `HB_MAX_ROUNDS=9` 等紧预算（模拟线上轮次/墙钟，非线上实测）；官方 API 耗时不可外推线上 |
| 提案闭环 01 / 02 | 120 + 36 | 01 reject（回滚）；02 adopt `[observe]` | — | 02 后 heldout 118/120、OOD 36/36；0pt 持平，进下轮复核清单；本地/官方 API 不可外推线上 |
| G5 Best-of-N=3（hard-only） | 12（24 槽：6 hard×3 + 6 medium×1） | 11/12 | 91.67% | `HB_SAMPLES=3 HB_SAMPLES_SCOPE=hard`；hard 6/6、medium 5/6；avg_elapsed 64.788s（hard ≈3.1× G4 v7）；旧 all-scope 36 槽 run 因 402 仅作历史记录；耗时不可外推线上 |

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

### 稳定性复跑（`--repeat 2`，新时间戳目录）

同一代码、本地快代理、`--parallel 4`；两次独立 run 的样本标准差（ddof=1），由 `scripts/aggregate_runs.py` 计算：

| 指标 | heldout #1 `20261226_214000` | heldout #2 `20261226_214156` | OOD #1 `20261226_213828` | OOD #2 `20261226_213906` | heldout mean±std | OOD mean±std |
|---|---:|---:|---:|---:|---:|---:|
| 任务成功率 | 96.7% (116/120) | 97.5% (117/120) | 100.0% (36/36) | 100.0% (36/36) | 97.08% ± 0.59% | 100.00% ± 0.00% |
| 平均轮次 | 3.558 | 3.483 | 3.667 | 3.722 | 3.5205 ± 0.0530 | 3.6945 ± 0.0389 |
| 平均 Token | 9,385.2 | 9,111.0 | 9,786.2 | 9,954.5 | 9,248.10 ± 193.89 | 9,870.35 ± 119.01 |
| 平均耗时 | 3.788s | 3.862s | 4.125s | 4.434s | 3.825s ± 0.052s | 4.279s ± 0.218s |
| 总耗时 (wall) | 116.078s | 116.953s | 37.906s | 41.484s | 116.516s ± 0.619s | 39.695s ± 2.530s |
| 拒答率 | 0.0% (0) | 0.8% (1) | 0.0% (0) | 0.0% (0) | — | — |
| Health | OK | OK | OK | OK | — | — |
| Contract 模型调用 | 5 次 / 4.17% | 5 次 / 4.17% | 1 次 / 2.78% | 1 次 / 2.78% | 5.00 ± 0.00 / 4.17% ± 0.00% | 1.00 ± 0.00 / 2.78% ± 0.00% |
| 失败分布 | retrieval_miss 3、wrong_answer 1 | retrieval_miss 2、gate_false_reject 1 | 8 类全 0 | 8 类全 0 | — | — |

分项成功率：heldout #1 为 code 20/20、crypto 20/20、file 20/20、reasoning 19/20、table 20/20、web 17/20；#2 为 code 20/20、crypto 20/20、file 19/20、reasoning 20/20、table 20/20、web 18/20；OOD 两次 6 类均 6/6。

**采样波动说明**：本轮未改 agent 解题逻辑/grader，仅补 runner telemetry、`--repeat`、聚合与审计脚本。heldout 基线 `20261226_211927` 为 118/120（失败 `w02`、`w10`），新两次为 116/120（失败 `w04` “8 月 18 日”、`w10` “5 月 1 日”、`w15` 341.0≠328.5、`r08` 带解释的 “取到红球的概率是 2/5”）与 117/120（失败 `w04`、`w10`、`f05` fallback_abstain）。两次新跑之间差 1 题；这些题是输出空格/措辞/计算/门禁采样波动，非回归；`w02` 在新两次均输出正确 `1911 沈`，`w07` 在新两次均保持 `10:07`，OOD 两次均 36/36（含 `o_k01`）。

### Phase 1：Plan → Execute → Verify 复跑（2026-12-26）

本阶段新增：Planner（`[TASK PLAN]` 注入 system 尾部）、无工具 Verifier、Best-of-N 采样、按难度模型/预算路由、Reflection 修订重试；均为纯通用逻辑，无按题特判。默认配置（不设 Phase 1 环境变量）保持既有行为不降分，另跑一组全开配置观察能力触发与成本：

| 指标 | heldout 基线复跑 `20261226_211927` | Phase 1 默认配置 `20261226_221926` | Phase 1 全开 `20261226_222242` |
|---|---:|---:|---:|
| 任务成功率 | 98.3% (118/120) | **99.2% (119/120)** | 96.7% (116/120) |
| 字段级准确率 | 98.3% | 99.2% | 96.7% |
| 平均轮次 | 3.575 | 3.533 | 3.567 |
| 平均 Token | 9,418.8 | 9,296.3 | 10,134.2 |
| 总 Token | 1,130,260 | 1,115,553 | 1,216,109 |
| 平均耗时 | 3.826s | 3.878s | 6.363s |
| 总耗时 (wall) | 116.891s | 117.640s | 197.828s |
| Contract 模型调用 | 5 次 / 4.2% | 5 次 / 4.17% | 5 次 / 4.17% |
| Health | OK (0/0/0) | OK (0/0/0) | OK (0/0/0) |
| 失败分布 | retrieval_miss 2 | retrieval_miss 1 (`w10` “5 月 1 日”空格) | retrieval_miss 2 (`w02` 全名、`w15` 341.0)、wrong_answer 2 (`k08` 去空格、`r08` 带解释) |

OOD 对照（同为 2026-12-26 新时间戳 run，本地快代理 `--parallel 4`）：

| 指标 | OOD 基线复跑 `20261226_211835` | Phase 1 默认 `20261226_222143` | Phase 1 全开 `20261226_222717` |
|---|---:|---:|---:|
| 任务成功率 | 100.0% (36/36) | **100.0% (36/36)** | **100.0% (36/36)** |
| 平均轮次 | 3.639 | 3.667 | 3.778 |
| 平均 Token | 9,710.5 | 9,848.0 | 10,935.1 |
| 平均耗时 | 4.640s | 4.342s | 6.631s |
| 总耗时 (wall) | 43.297s | 41.078s | 63.641s |
| Contract 模型调用 | 1 次 / 2.78% | 1 次 / 2.78% | 1 次 / 2.78% |
| Health / 失败分布 | OK / 8 类全 0 | OK / 8 类全 0 | OK / 8 类全 0 |

触发率与开关观测（全量 120 / 36 题）：
- Phase 1 默认：heldout plan model 0 题（另 120 题 `disabled`）、verify 4 题（3.33%，均为 `candidate_warnings`，verdict 全 pass）、reflection 0、samples 未启用；OOD plan 0、verify 1（2.78%）。
- Phase 1 全开（`HB_PLAN=1 HB_VERIFY=1 HB_REFLECTION=1`）：heldout plan model 115 题 + fallback 5 题、verify 4 题（warnings）、reflection 0；OOD plan model 34 题 + fallback 2 题、verify 1 题。
- 原因：当前 `DecisionRecorder.score_task` 把两套冻结集全部判为 `simple`，所以默认按 label 触发的 Planner / Verifier / hard Best-of-N 在这些题上基本不触发；全开时 `HB_PLAN=1` 会强制每题多一次 planner 调用，heldout 总耗时约 +68%、Token 约 +9%，且输出格式/采样波动使 heldout 为 116/120，因此**默认不把全开作为基线**，保留 `HB_PLAN/HB_VERIFY/HB_REFLECTION/HB_SAMPLES/HB_MODEL_ROUTING` 独立开关。Phase 2 的新 hard 卷（有真正 medium/hard label）再验证 Planner/Verifier/Best-of-N 的实际增益。
- 通用加固：planner 曾在一次 OOD 全开 smoke 中把加权平均算错并写进 `must_check`，导致 `o_t04` 答 22（正确 23）；已在 `PLANNER_PROMPT` 中通用禁止预计算/写入最终数值与算术结果并复跑 OOD 全开 36/36。后处理数字幻觉仍需在 Phase 2 持续观测。

**评测口径（w17 / w02）**：
- `w17` 题面明确写“只输出数字”；按题面 `27.5%` 属格式不合规，但现行 `scripts/report_metrics.py` 的 numeric 比较会剥离末尾 `%`（`_as_number`），因此 #1 的 `27.5%` 被当前 grader 判为正确。numeric 口径本轮仍保持不变；T7 只对 exact/accept/set 做通用归一（NFKC 全半角、空白、CJK 空格、首尾标点）。旧 run 的原始 `metrics.json` 未覆盖，重算结果写在各 run 目录的 `metrics.recheck.json`；严格格式约束以题面和 health/格式指标为准。
- `w02` 题面问“首席制图员的姓氏”，基线答“1911 沈岚”属于**输出粒度误差（姓氏题答全名）**，判错合理，不改答案与 `accept`。

**契约信号审计**：`scripts/contract_audit.py` 对 fallback 题做只读扫描（写 `<run_dir>/contract_audit.md` 与 `.json`）。heldout：115 道 fallback 中 114 道题面含“只输出”等显式格式词（99.13%），但 115 道的 debug contract 全部解析为 `mode=concise`（114 道 `explicit_concise=true`、67 道 `numeric_only=true`）；OOD：35 道 fallback 中 31 道含 `Output only`（88.57%），35 道全部 `mode=concise`（31 道 `explicit_concise`、19 道 `numeric_only`）。结论：4.17% / 2.78% 的契约模型调用率是 **fallback 已足够承接单值/短格式输出**，未见明显漏触发；未修改 `contract_needs_model`。

**live_web 状态**：20 题仍为 `status: draft`、`frozen: false`，未冻结、未跑模型、不计分；`VERIFY_CHECKLIST.md` 已重新生成，24/26 条来源 URL 为 HTTP 2xx，IMF 403 与 BLS ReadTimeout 两条已标 ⚠️“待主人人工打开确认/替换来源”，待主人逐题核验后再冻结 v1。

### Phase 2：新尺子 hard-v1、grader 归一与稳定性补齐（2026-12-26）

- **Planner 数字护栏**：`dsh/plan_verify.py` 在 plan 注入前识别算术等式/计算结果断言（如 `10*2+20*3+30*5=230`、`合计为 42`），从 `fields`/`risks`/`must_check` 删除命中项；若 `fields` 被删空则整份 plan 拒绝走 fallback，trace 记 `guardrail_dropped` / `numeric_guardrail`。不新增 env，始终生效。
- **score_task label 预检**：`scripts/label_distribution.py evals/hard --min-medium-hard 0.5` 实跑：42 题全部判 `medium`（medium/hard 100%，hard 0，simple 0，avg score 0.5422），满足“medium/hard 占大半”；`evals/hard/label_distribution.json` 留档。注意：全部为 medium 意味着 hard 默认 Best-of-N=3 在 hard-v1 上不触发。
- **hard-v1 冻结卷**：`evals/hard/` 42 题（web/table/code/reasoning/crypto/file 各 7），冻结于 2026-12-26，`--verify-manifest evals/hard` 通过；`draft_answers.md` 逐题给出推导/来源，`manifest.json` 记录 SHA-256。冻结后不得改。
- **hard-v1 基线实跑**（默认 Phase 1 配置，`evals/hard_runs/20261226_224425`，42 题）：**38/42 = 90.5%**，平均轮次 5.929，平均 Token 29,641.3，平均耗时 19.752s，wall 247.703s，contract 调用 41/42（97.6%）；分类 code 7/7、crypto 5/7、file 7/7、reasoning 7/7、table 6/7、web 6/7；失败 4 题：`h_w05` 拒答（gate_false_reject）、`h_t05` 算错 3.58≠14.25、`h_k04` 解出反向明文、`h_k07` 少空格 `NORTHGATE`。触发：plan model 39 + fallback 3（100%）、verify 42（pass 41 / invalid 1，corrected_used 0）、samples 0、routing 0。**风险：基线 90.5% 高于 40–70% 目标区间**；遵守“冻结后不改”不原地调题，后续若需要更低难度基线应另起 hard-v2（或由 Phase 4 新 repo 题扩展版本）。
- **T7 grader 通用归一**：`report_metrics.py` 的 exact/accept/set 比较前做 NFKC 全半角、空白折叠、CJK 两侧去空格、首尾标点去除（`8 月 18 日` == `8月18日`），保留大小写与 numeric 原口径；`evals/heldout_runs/*` 与 `evals/ood_runs/*` 历史 run 均已重算写入 `metrics.recheck.json`，不覆盖旧 `metrics.json`。8 个历史 run 分数变化（heldout：180052 117→118、211927 118→119、214000 116→118、214156 117→119、220532 3→4、220551 119→120、221427 117→118、221926 119→120；222242 仍 116/120；OOD 各历史 run 不变）。
- **T8 指标与稳定性**：`report_metrics.py` 新增 plan/verify/samples/路由统计字段与 Markdown 表格、`by_difficulty` 与 `by_category_difficulty` 双维度（自动读取 answers 同目录 `tasks.jsonl` 的 difficulty）、`--verify-manifest <dir>`（`--verify-manifests` 纳入 hard）；`aggregate_runs.py` 新增双维度 mean±std 与 `--answers` 不稳定题清单；`run_heldout.py` 的 `score_run` 改为评分整个 run 目录以纳入 debug summary 的 Phase 1 信号与 difficulty。
- **heldout `--repeat 2`**（`evals/heldout_runs/20261226_224503` = 120/120，`20261226_224704` = 117/120）：均值 **118.5 ± 2.12（98.75% ± 1.77%）**，avg rounds 3.567±0.035，avg tokens 9,468.1±50.4，avg elapsed 3.949±0.051s；不稳定题 3 道：`k10`（SILENT STARS vs STARTS）、`f04`（4 vs 无法确定）、`w15`（328.5 vs 341.0）。聚合见 `evals/heldout_runs/repeat2_aggregate.json`。
- **OOD `--repeat 2`**（`evals/ood_runs/20261226_224927` = 35/36，`20261226_225010` = 36/36）：均值 **35.5 ± 0.71（98.61% ± 1.97%）**，avg rounds 3.750±0.079，avg tokens 10,282.5±462.4，avg elapsed 4.388±0.219s；不稳定题 1 道：`o_f05`（`Unable to determine.` vs `6`）。聚合见 `evals/ood_runs/repeat2_aggregate.json`。
- **新增单测**：T7 归一 1 条、T8 Phase1/difficulty 指标 1 条、hard manifest 校验 1 条、双维度+不稳定题 1 条；全量 **229 tests OK**。
- **风险/说明**：hard-v1 实测 90.5% 未落在 40–70% 目标；Phase 1 触发虽高但 `verify_corrected_used=0`（Verifier 仅 pass/invalid，未产生替换），Best-of-N/模型路由在 medium label 下不触发——Phase 3+ 若需检验这些能力，需新的 hard label 或路由专项实验。`evals/live_web/` 保持 `frozen: false` 未动；`evals/heldout/`、`evals/ood/` 未修改。

### Phase 2 收尾：hard-v1 四组消融（P0-A，2026-12-26）

hard-v1 冻结卷（42 题）上按 `HB_SAMPLES=1 HB_MODEL_ROUTING=0` 实跑四组消融，每组独立新时间戳目录（`run_real_eval.py --parallel 4`），组名 ↔ run 目录：

| 组 | 配置 | run 目录 | 成功率（总） | web / table / code / reasoning / crypto / file | 平均轮次 | 平均 Token | 总 Token | 平均耗时 | wall | plan 来源 | verify | reflection | gate 失败 |
|---|---|---|---:|---|---:|---:|---:|---:|---:|---|---|---:|---:|
| G1 baseline | `HB_PLAN=0 HB_VERIFY=0 HB_REFLECTION=0` | `evals/hard_runs/20261226_230012` | **39/42 = 92.86%** | 6/7 / 6/7 / 7/7 / 7/7 / 6/7 / 7/7 | 5.881 | 26,906.2 | 1,130,060 | 15.238s | 214.954s | disabled:42 | skipped 42 | 0 | 1 |
| G2 只开 Plan | `HB_PLAN=1 HB_VERIFY=0 HB_REFLECTION=0` | `evals/hard_runs/20261226_230348` | **40/42 = 95.24%** | 7/7 / 6/7 / 7/7 / 7/7 / 6/7 / 7/7 | 6.429 | 32,449.2 | 1,362,868 | 19.314s | 228.297s | model:42 | skipped 42 | 0 | 0 |
| G3 只开 Verify | `HB_PLAN=0 HB_VERIFY=1 HB_REFLECTION=1` | `evals/hard_runs/20261226_230737` | **37/42 = 88.10%** | 6/7 / 6/7 / 7/7 / 7/7 / 5/7 / 6/7 | 5.929 | 29,044.4 | 1,219,863 | 18.008s | 231.812s | disabled:42 | 42（pass 41 / invalid 1；corrected_used 0） | 2 | 1 |
| G4 全开 | `HB_PLAN=1 HB_VERIFY=1 HB_REFLECTION=1` | `evals/hard_runs/20261226_231130` | **40/42 = 95.24%** | 6/7 / 6/7 / 7/7 / 7/7 / 7/7 / 7/7 | 5.833 | 30,118.3 | 1,264,970 | 20.836s | 257.969s | model:38 / fallback:4 | 42（pass 40 / invalid 2；corrected_used 0） | 2 | 1 |

- **失败题**：G1 `h_k04,h_t05,h_w05`；G2 `h_k07,h_t05`；G3 `h_f03,h_k04,h_k07,h_t05,h_w05`；G4 `h_t05,h_w05`。
- **成本（全开 G4 vs baseline G1）**：总 Token **+11.94%**（+134,910），平均耗时 **+36.7%**，wall **+20.0%**；Plan 单独 G2 平均 Token +20.6%、平均耗时 +26.7%。
- **结论（如实）**：G4 相对 G1 仅 **+1 题（+2.38pt）**，含单次采样波动（同卷默认基线 `20261226_224425` 为 38/42，G1 为 39/42），当前 hard-v1 上 **Plan/Verify 架构增益未稳定显现**；G2 单独 Plan +1 题，G3 单独 Verify+Reflection 反而 -2 题（新增 `h_f03` 失败），全开 40/42。Verifier 在 G3/G4 全部为 pass/invalid、`corrected_used=0`，抓错能力待 P0-C 离线诊断与 prompt 加固验证。`evals/heldout/`、`evals/ood/`、`evals/hard/` 未修改。

### Phase 2 收尾：箭头式数值归一与案面核查（P0-B，2026-12-26）

- **通用归一**：`dsh/agent_contract.py` 新增 `prompt_requires_arrow_output` / `is_arrow_numeric_like` / `normalize_arrow_numeric_answer`，在 `numeric_only` 契约校验前把 `"原值甲->3.5"` 这类箭头式候选取最后一段右侧（`3.5`），原候选保留在 memory candidates，`gate_report.arrow_numeric_normalized=true`；普通文本/非数值右侧不变。
- **题面明确要求箭头输出时的例外**：`h_w05` 题面写明“输出格式为‘原值→更正后数值’…只输出这一项”，冻结 `answers.jsonl` 期望答案就是 `172→156`。若按通用规则机械取右侧会得到 `156`，反而与题面/grader 不符；因此通用规则检测到题面明确要求箭头格式且整串为箭头数值对时保留原串，并在 `validate_answer` 的 `numeric_only` 校验中接受该数值链（`gate_report.arrow_format_required=true`、`arrow_numeric_normalized=false`）。这是对任务书字面“取右侧”指令的必要口径收窄，依据是冻结题面与期望答案，不涉及题号特判。
- **h_w05 `--only` 复跑**（baseline 开关 `HB_PLAN=0 HB_VERIFY=0 HB_REFLECTION=0 HB_SAMPLES=1 HB_MODEL_ROUTING=0`，run `evals/hard_runs/20261226_231824`）：1/1 通过，答案 `172→156`，`gate.ok=true`，`gate_report.arrow_format_required=true`。
- **h_k07 题面核查**：题面明确要求“输出解密后的英文短语（大写，**单词间单个空格**）”，baseline 模型输出 `NORTHGATE` 属模型输出格式错误；**不改 grader/answers**，仅记录。
- **单测**：`tests/test_phase2_fixes.py` 5 条（通用样例 `10→20`→`20`、`甲->3.5`→`3.5`、`x=>1,234`→`1,234`、非数值/无箭头不变、题面要求箭头保留）。

### Phase 2 收尾：Verifier 抓错离线诊断（P0-C，2026-12-26）

- **工具**：`scripts/verifier_probe.py` 直接对“已知错答案”调 `VERIFIER_PROMPT`（温度 0、单次、不跑整卷），从 hard run 的 `debug/summary_*.json` 取题面 + 重建证据 digest + 被判错候选，输出 markdown 到 `evals/diagnostics/verifier_probe_<ts>.md`，标出 `漏检（pass）` 并给出 `judge_probe`（caught≥2 才 usable）。输入构造/解析/judge 有 `tests/test_verifier_probe.py` 4 条单测（mock 返回）。
- **默认样本**：`h_w05,h_t05,h_k04,h_k07`（`evals/hard_runs/20261226_224425` 的 4 道失败题）。
- **加强 prompt 前后**（`VERIFIER_PROMPT` 已加入：逐字段对照证据重算并核对单位/方向/顺序/空格、证据不足或任何不一致必须 revise、禁止只凭表面合理 pass、严格 JSON；硬格式规则“题面要求单词间单个空格而候选无空格必须 revise”）：

| 题号 | 已知错候选 | 初版 `verifier_v1`（`diagnostics/verifier_probe_20261226_232133.md`） | 加强 `verifier_v4d`（`diagnostics/verifier_probe_20261226_232713.md`） |
|---|---|---|---|
| h_w05 | `无法确定` | revise（corrected_used=True，`172→156`） | revise（corrected_used=True） |
| h_t05 | `3.58` | pass（漏检） | pass（漏检） |
| h_k04 | `REVLIS REVIR ETAG` | invalid（空 raw） | invalid（推理耗尽 1024 completion 预算，JSON 截断） |
| h_k07 | `NORTHGATE` | pass（漏检） | revise（`missing single space between words`） |
| 合计 caught / usable | — | **1/4；False** | **2/4；True** |

- **hard-v1 全量复跑**（默认 Phase 1 配置 + P0-B + v4d，新 run `evals/hard_runs/20261226_232724`）：**39/42 = 92.86%**，平均轮次 6.071，平均 Token 31,230.4，总 Token 1,311,677，平均耗时 23.304s，wall 266.187s；分类 code 7/7、crypto 5/7、file 7/7、reasoning 7/7、table 6/7、web 7/7。verify 42 次触发（pass 38 / revise 3 / error 1），**corrected_used=2**（此前所有 run 为 0）：`h_w06` 由 `33.2` 修为 `33.20`（有效）；`h_k04` revise 仅删除标签得同一错串 `REVLIS REVIR ETAG`（未改对）；`h_f03` revise 无 corrected 保持原答案（判对）。相对冻结基线 `224425` 的 38/42 为 +1 题（`h_w05`、`h_k07` 本 run 通过），但相对全开 G4 的 40/42 为 -1 题：`h_k02` 本 run 模型在 `run_python` 里 `listdir('..')` 触发 strict sandbox 拦截后把错误文本当答案，且 verify 撞到剩余 wall 预算 1.5s 超时（`verdict=error`），属该题模型行为/沙箱边界样本而非 verifier prompt 回退。**不把 92.86% 宣传为架构提升**（与 G1 39/42 持平）。
- **冻结答案与题面矛盾诊断（不改冻结集）**：`h_t05` 按题面数据 B1 2022 合计 1674、2023 合计 1734，`(1734-1674)/1674*100=3.58`，而冻结 `answers.jsonl` 为 `14.25`（numeric tol 0.05）；verifier 对 `3.58` 判 pass 是合理重算，属冻结答案疑似有误。`h_k04` 按题面步骤 Base64→列换位得 `SILVERRIVERGATE`，题面又说逐词反转，则明文应为 `REVLIS REVIR ETAG`，而冻结答案为 `SILVER RIVER GATE`；`draft_answers.md` 的推导与明文计算矛盾。两者均记录为 hard-v1 已知缺陷，按约束不改 `evals/hard/`，后续如重制只能另起 hard-v2。

### Phase 3：证据库与引用作答（T9/T10，2026-12-26）

- **T9 Evidence Store**（`dsh/memory.py`、`dsh/loop.py`、`dsh/prompts.py`）：开关 `HB_EVIDENCE_STORE` 默认开（`0/false/off/no` 回退旧 digest/旧编号行为）。每条证据保留完整字段 `id/kind/source/url/quote/supports_fields/observed_at/status/tool/chars`，`quote` 上限 1200 字符并保留关键句行，id 稳定唯一（`E1..`，精确 key 替换保留原 id）；每个任务 debug 目录落盘 `evidence_store.json`（`{version:1, enabled, total, shown, entries:[...]}`），例如 heldout run 样条 `{"id":"E1","kind":"computation","source":"run_python","url":"","quote":"11","supports_fields":[1],"observed_at":1798299487.927,"status":"ok","tool":"run_python","chars":2}`。`digest()` 改为“Evidence index（每条 id/tool/source + 短摘）+ Latest complete（最新 2 条较完整原文）”，在预算内自适应收缩并保留 Status；新增 `WorkingMemory.read_evidence(id)` 内部回读；summary 记录 `evidence_total/evidence_shown/evidence_store_enabled/evidence_store_file`（heldout 新 run 172/144，OOD 新 run 55/43）。
- **T10 引用作答**（`dsh/answer.py`、`dsh/loop.py`、`dsh/prompts.py`、`scripts/report_metrics.py`）：finalizer 结构化 JSON 可带 `evidence_ids:[...]`；无结构化输出时在答案尾部用 `[EVIDENCE: 1,3]`（兼容 `E2,E4`），`extract_evidence_marker` 解析为规范 `["E1","E3"]`，`clean_final_answer` 剥离尾部标记，最终 answer 文本与无标记一致（不影响 exact grader，`a→b` 不误伤）。gate 校验引用是否存在：有效引用记入 `gate_report.answer_evidence_ids` 与 `evidence_coverage = min(1, 有效引用数 / 证据总数)`；引用不存在只加警告 `finalizer_unknown_evidence_id`、无有效引用只加警告 `uncited_answer`，均不拒答/不重试；summary 顶层同步 `answer_evidence_ids/evidence_coverage`。`report_metrics.py` 增加 `cited_evidence_rate / cited_answers / uncited_answers / avg_evidence_coverage` 及顶层 `citations` 表和 Markdown 表。
- **单测**：`tests/test_phase3_evidence_store.py` 4 条（长证据 quote 不丢、id 稳定唯一与回读、digest 预算内保留索引与最新条、落盘结构与开关回退）；`tests/test_phase3_citations.py` 6 条（尾部标记剥离、结构化合法引用、无引用/越界 id 仅 warning 不拒、尾部标记端到端剥离并记录、env 关闭、report_metrics 引用指标）；`tests/test_structured_finalizer.py` 旧的 unknown-id 重试流程测试按 T10 改为“warning 且不触发 gate retry”。全量 **248 tests OK**，PS5.1 `scripts/check.ps1` all passed。
- **收尾全量复跑（默认配置，新时间戳目录；不得当作能力提升）**：

| 集合 | run 目录 | 成功率 | 平均轮次 | 平均 Token / 总 Token | 平均耗时 / wall | 引用指标（cited / uncited / rate / avg coverage） | 证据 total/shown |
|---|---|---:|---:|---:|---:|---|---|
| heldout-v2 | `evals/heldout_runs/20261226_233726` | **118/120 = 98.33%** | 3.533 | 9,364.1 / 1,123,695 | 3.704s / 113.047s | 0 / 120 / 0.0% / 0.0% | 172 / 144 |
| OOD | `evals/ood_runs/20261226_233932` | **36/36 = 100%** | 3.639 | 9,791.5 / 352,494 | 4.135s / 38.672s | 0 / 36 / 0.0% / 0.0% | 55 / 43 |

- **不回归结论**：heldout 本 run 118/120 位于既有均值 118.5±2.12（97.5%–100%）区间内；OOD 36/36 为既有均值 35.5±0.71 的上界，均未回归。**引用率如实说明**：默认 heldout/OOD 全量 `cited_evidence_rate=0.0%`、`uncited_answers` 等于任务数（120 / 36），gate 均仅记 `uncited_answer` 警告且答对；原因是两套题默认走 research 直接作答路径（heldout summary 中 `structured_finalizer=false` 120/120、`finalizer_calls=0`），未触发 finalizer 引用要求，模型也未在尾部自发加 `[EVIDENCE: ...]` 标记。引用闭环目前由结构化/尾部标记单测与端到端单测验证；要提升默认引用率需后续把引用要求推广到 research 直答路径或启用结构化 finalizer，本轮未做。

### Phase 3 收尾：引用闭环、Verifier 加固与 hard-v2（P0-A/P0-B/P0-C，2026-12-26/27）

**P0-A T10 引用真正生效（`d7751b2`）**：
- 采用方案 a（gate 层自动映射，不强制 medium/hard 走 finalizer）：直答路径保持原输出格式与零额外模型调用，避免 finalizer 引入格式漂移/成本。`dsh/answer.py` 新增 `citations_enabled()`（`HB_CITATIONS` 默认开，`0/false/off/no` 关闭）与保守的 `evidence_matches_answer` / `auto_cite_evidence`：答案归一化后须在证据 `quote/source/url` 中按词边界完整出现（标点压缩变体、数值仅格式差异如 `33.2` vs `33.20` 视为相等；多 token 文本须全部 token 独立出现；拒答类答案不映射）。显式引用（结构化 `evidence_ids` / 尾部 `[EVIDENCE: ...]`）优先于自动映射；`gate_report.citation_source` 记 `explicit|auto|none`。
- 单测：`tests/test_phase4_citations_verify.py` 覆盖自动映射命中/不命中/结构化路径/开关关闭（及后续 P0-B 的 verifier 加固测试），全量单测通过。

| 集合 | run 目录 | 成功率 | 平均轮次 | 平均 Token / 总 Token | 平均耗时 / wall | cited / uncited / rate / avg coverage |
|---|---|---:|---:|---:|---:|---|
| heldout-v2 | `evals/heldout_runs/20261226_235506` | **118/120 = 98.33%** | 3.608 | 9,610.8 / 1,153,299 | 3.841s / 117.734s | 90 / 30 / **75.0%** / 0.7083 |
| OOD | `evals/ood_runs/20261226_235706` | **36/36 = 100%** | 3.611 | 9,696.2 / 349,063 | 4.417s / 43.0s | 27 / 9 / **75.0%** / 0.7014 |

- 两套集合引用率均达 **75.0%（≥50% 目标）**，成功率不回归（heldout ≥118/120、OOD ≥35/36）。`report_metrics.py` 正确输出 `cited_answers/uncited_answers/cited_evidence_rate/avg_evidence_coverage` 与 `citations` 表。

**P0-B Verifier 专项加固 + h_k02 类防护（`db961a5`）**：
- `VERIFIER_PROMPT` 升级为 `verifier_v5` fail-closed 机械门禁：S1 证据含 `…`/`metadata only`/`full text not stored` → 必须 revise；S2 digest 含 `False`/`mismatch`/`stderr`/`Traceback`/error → 必须 revise；S3 候选为 tool error/沙箱拒绝且证据有答案 → revise；S4 纯数字/大小写/单词间单空格等格式不符 → revise；S5 数值/日期/单位须按证据 raw rows 重算并写出算式，任何不一致 → revise；禁止手算 base64/cipher，输出仍严格 JSON。
- 空 raw/非法 JSON 同 prompt 重试 1 次（`max_tokens` 1024→4096，支持 `reasoning_content` 回退）；剩余 wall <8s 时 verify 直接跳过并记 `verdict=skipped_budget`；`dsh/answer.py` 新增 `answer_is_tool_error`，gate 前检测候选是否等于/包含最近一条 `ok=false` 工具输出去空白前 60 字符 → `answer_is_tool_error` 走重答/reflection，不提交沙箱拦截/报错文本。
- `scripts/verifier_probe.py` v5 复测（`evals/diagnostics/verifier_probe_v5_20261227.md`，run-dir 基线 `evals/hard_runs/20261226_224425` 的 4 个失败题）：**4/4 revise**（前版 v1 1/4、v4d 2/4）：h_w05 revise(corrected_used=True，`172→156`)、h_t05 revise（S1 证据截断）、h_k04 revise（E6 `False` 矛盾检查，不再空 raw）、h_k07 revise（stderr traceback 触犯 S2）。
- hard-v1 全量复跑（新目录 `evals/hard_runs/20261227_001021`）：**38/42 = 90.48%**，平均轮次 7.476，平均 Token 42,258.5，总 Token 1,774,858，平均耗时 30.222s；verify 触发 42（pass 25 / revise 16 / skipped_budget 1 / error 0 / invalid 0），**corrected_used=2**；失败 h_f03、h_k02、h_k04、h_t05；相对上一轮 `20261226_232724`（39/42）为 -1 题（h_f03 波动），但 verify 修订显著增多、无 error/invalid，h_k02 verify 不再撞预算（记 revise）。不把该波动当能力提升或回退。
- 单测：`tests/test_phase4_citations_verify.py::ToolErrorVerifierHardeningTests`（沙箱报错复制、gate 拒绝走 finalizer 恢复、<8s `skipped_budget`、非法 JSON 重试 max_tokens=2048/4096）与 `tests/test_verifier_probe.py` 重试单测；全量 258 tests OK。

**P0-C hard-v2（冻结卷 `evals/hard2/`）**：
- 草稿 `evals/hard2_draft/` 42 题（6 类×7，每题在原 hard-v1 基底上加 `_audit/_seal/_layer` 多阶段复核：数值审计规则、F2 归档格式校验位、S2 五步封签、二次加密层、code 类多文件 `tests/`、web 反注入与复核页）。`label_distribution.py evals/hard2_draft --min-medium-hard 0.5`：**simple 0 / medium 30 (71.4%) / hard 12 (28.6%)**，每类恰好 2 hard，满足 **hard ≥12**。
- 难度校准（G1 baseline，最多 2 轮上限）：

| 轮次 | 草稿状态 | run 目录 | 成功率 | 平均轮次 | 平均 Token / 总 Token | 平均耗时 | 失败题 |
|---|---|---|---:|---:|---:|---:|---|
| 校准 1 | 审计/格式/加密层（无 S2 封签） | `evals/hard2_draft_runs/20261227_002052` | **38/42 = 90.48%** | 8.86 | 52,139.5 / 2,189,860 | 22.79s | h2_t05,h2_k02,h2_k04,h2_k06 |
| 校准 2 | 加 S2 封签+跨语言 helper+长题面 | `evals/hard2_draft_runs/20261227_002701` | **37/42 = 88.10%** | 19.62 | 174,103.3 / 7,312,338 | 52.51s | h2_w03,h2_w06,h2_k02,h2_k04,h2_k06 |

- **水位如实说明**：两轮均 **>80%**（未落入 60–75% 目标）；按任务书“最多 2 轮”上限停止加难并冻结为 `evals/hard2/`，不宣称难度达标。难度确实提高（平均轮次 8.86→19.62、Token 52.1k→174.1k、耗时 22.79→52.51s），但成功率仅 90.48%→88.10%；仍保留 12 道 hard 以触发 Best-of-N/模型路由。
- 冻结产物：`evals/hard2/{tasks.jsonl,answers.jsonl,draft_answers.md,label_distribution.json,manifest.json,README.md}`；`manifest.json` 记 `frozen_at: 2026-12-27`、`version: 2.0.0`、counts 与 sha256：tasks `555a9bcac04750f7035abe3c10fe6d5b3c8525b72618ba9fcd4cd27145f17174`、answers `880762937ed08474a90e51902cf8e09cc22cc53bab3fcac743a34ca21ad0d952`、draft_answers `100ae3ede720dc261cb52979e3815ebfb59ad6bebfa3b9c9fe7ad745eba9e765`；`report_metrics.py --verify-manifest evals/hard2` 校验 ok。冻结后不再改题（改题只能另起 hard-v3）。
- **六组 A/B（G1–G6 × `--repeat 2`，仍未完成，如实记录阻塞）**：计划在 `evals/hard2_runs/` 依次跑 G1 baseline、G2 只 Plan、G3 只 Verify、G4 全开、G5=G4+`HB_SAMPLES=3`、G6=G5+`HB_MODEL_ROUTING=1`（`HB_MODEL_LARGE` 未设时回退 base 模型），每组新时间戳目录。本轮追加排查：Raccoon 通道实测 50 请求/60 秒限流，持续约 292 次调用后两个账号均返回 `429 200109`“检测到异常调用行为，当前账号已被临时限制使用”；qwenwork 余额主要落在不可直接消费的“长期积分”（available 约 0.09），继续调用触发 HTTP 402 与约 10 分钟 `routing_cooldown`；trae（429 4011）、zcode（1113 无余额）、workbuddy（401）、doubaowork（极慢且工具链不兼容）均不可用于评测。官方 DeepSeek API（`deepseek-flash`）随后用于慢速收尾回归（见下），单次 hard2 一组预计 2.2M–7.3M tokens、十二次重复成本与耗时远超本轮预算，因此未启动六组 A/B；受 429/402 污染的 `hard2_runs/` 目录均已删除，当前为空，**无可信六组对比表与“哪组最优/值不值”结论**，不以无效样本充数。已冻结的 G1 草稿两轮校准水位（37–38/42）见上表，待明确 A/B 预算后按同一脚本与开关重跑。

### Phase 4：工具面扩张（T11–T13，P0-D，2026-12-27）

- **T11 `browser`**（`dsh/browser.py`、`dsh/tools.py`、`dsh/config.py`）：Playwright headless 工具，动作 `open(url, wait_ms, screenshot)`（保存 HTML 与全页截图到 `downloads/` 并返回 title/路径/可见文本）、`click(selector)`、`type(selector,text[,submit])`、`scroll(delta_y)`、`extract(selector)`、`close`。初始 URL 与页内所有 http(s) 子请求都经 `net.is_private_host` SSRF 私网校验（route 拦截）；仅额外允许 `data:text/html` 与工作区内 `file://` fixture；导航 20s、动作 8s、wait≤10s、HTML 截断 2,000,000 字符。缺 Playwright 包/浏览器二进制时返回 `ERROR: browser unavailable ...`，不崩不重试；`HB_BROWSER=0` 可一键关闭；`HB_BROWSER_EXECUTABLE` 可指定 Chromium（本机实测用已有 ms-playwright chromium-1243 + pip 安装 playwright 1.66.1 可用）。
- **T12 `apply_patch` + repo 工程流程**（`dsh/workspace.py`、`dsh/tools.py`、`skills/programming_solver/`）：支持 unified diff（`patch`，多文件/多 hunk）与 `path`+`old`+`new` 片段替换，`dry_run` 预演，返回命中行号；任何冲突/上下文缺失/多处歧义都在内存校验后整体报错（`ERROR: patch failed, no files changed (rolled back)`），不会落盘半截修改；`HB_APPLY_PATCH=0` 关闭。`programming_solver` playbook 增补“读 README/源码→先跑失败测试→定位→`apply_patch`（先 dry_run）→重跑全量测试→运行入口验证”流程（五段 schema 过 `skill_lint`）。hard-v2 code 类 7 题均为多文件 repo + `tests/` + 测试命令（满足 2–3 个多文件 repo 修复任务）。
- **T13 文档深度**（`skills/attachment_clues/doc_tables.py`、`chart.py`、`attachment_clues`/`table_ranking`/`web_research` playbook）：`doc_tables.pdf_tables` 优先 pdfplumber，缺库时用 pypdf 文本坐标聚类重建行列并标注 `mode=pypdf-coords`，两者都缺时返回 `plain-text-fallback` 提示；`doc_tables.cross_summarize` 支持多 CSV/XLSX（stdlib zip+xml 解析多 sheet）逐文件行数/数值列 sum/mean/min/max 与按 key 的 shared/only/duplicates 汇总；`chart.analyze_chart` 增加 y 轴刻度 OCR 校准（`y_value_calibration`/`y_values_est`/`extrema`）并提供 `extract_chart_numbers()` 结构化输出。`requirements.txt` 记录 `playwright==1.66.1`、`greenlet==3.5.6`、`pypdf==7.4.2` 与降级说明（pdfplumber 为可选未装）。
- 单测：`tests/test_phase4_tools.py` 11 条——工具 schema 注册；browser 私网/本地文件越界拦截、缺库/开关关闭优雅降级、`data:text/html` 端到端 open/click/extract/type/scroll/close 与 HTML/截图落盘、工作区 file fixture；apply_patch dry_run/命中行号、多文件冲突原子回滚/歧义/缺失不落盘、unified diff 修复后 `python -m unittest discover -s tests` 由失败转通过、开关关闭；doc_tables 多 CSV+XLSX 交叉汇总/pypdf PDF 表格/缺库降级提示、chart 刻度校准与数值/极值抽取。全量 **269 tests OK**，PS5.1 `scripts/check.ps1` all passed，`skill_lint` 11 playbooks 0 errors。
- **P0-D 后收尾模型回归（官方 DeepSeek API 慢速单并发实测，已取得有效新数字）**：改用官方 `https://api.deepseek.com` 的 `deepseek-flash`（模型列表显示为 DeepSeek-V4.1-Flash，即同一模型），**单并发 `--parallel 1`** 慢速运行，不经过本地快代理；两个新时间戳目录均为有效全量结果：
  - heldout `evals/heldout_runs/20261227_095816`：**118/120 = 98.33%**，平均轮次 3.575，总 Token 1,352,437（平均 11,270.3），平均耗时 4.554s；引用 cited 87 / uncited 33，`cited_evidence_rate = 72.5%`，`avg_evidence_coverage = 68.13%`；失败 2 题（`gate_false_reject` 1、`wrong_answer` 1），无 timeout / model_unavailable；与上一轮 T10 `20261226_235506`（118/120、cited 75.0%、coverage 70.83%）成功率持平，引用率在容差内，**不回归**。
  - OOD `evals/ood_runs/20261227_095438`：**36/36 = 100%**，平均轮次 3.667，总 Token 420,871（平均 11,690.9），平均耗时 5.019s；引用 cited 28 / uncited 8，`cited_evidence_rate = 77.78%`，`avg_evidence_coverage = 70.0%`；与上一轮 OOD `20261226_235706`（36/36、cited 75.0%、coverage 70.14%）成功率持平，引用率略升，**不回归**。
  - 本轮另有本地网关 qwenwork 串行 heldout `evals/heldout_runs/20261227_091253`（116/120 = 96.67%，cited 91 / uncited 29 = 75.83%，coverage 69.93%），其中 k01/k02/w10 出现 140–165s 上游长等待（k02 为 `model_unavailable`）、w15 为算错；随后 OOD 尝试遇 qwenwork HTTP 402 与 `routing_cooldown`（`ood_runs/20261227_093244`、`20261227_094356` 已删除，不充作结果），Raccoon 两账号仍返回 `429 200109`，故以官方 API 全量作为 P0-D 最终回归口径。P0-D 默认路径未改行为，新工具开关默认不降低既有成绩。

### Phase 4 收尾与 Phase 5 学习闭环（2026-12-27）

**P0-1 hard-v2 缩表 A/B（12 题子集，6 类×2，6 hard + 6 medium）**：子集固化为 `evals/hard2_ab/{subset.json,tasks.jsonl,answers.jsonl,README.md}`（不改冻结 `hard2/`，不含审计 suspect `h2_k04`），官方 API `deepseek-flash`、`--parallel 1`、先探活后全量；G5 因额度未跑并如实标 skipped。

| 组 | run 目录 | 成功率（总 / 6 类） | avg_rounds | 平均 Token / 总 Token | 平均耗时 / wall | plan / verify / reflection | 结论 |
|---|---|---|---:|---:|---:|---|---|
| G1 baseline | `evals/hard2_ab_runs/20261227_101702` | **100% (12/12)**；6 类全 2/2 | 13.333 | 108,459.3 / 1,301,512 | 25.999s / 312.0s | 0 / 0 / 0 | 基线 |
| G4 全开 | `evals/hard2_ab_runs/20261227_102421` | **91.67% (11/12)**；web 1/2，其余 2/2 | 11.667 | 103,129.1 / 1,237,549 | 32.436s / 389.5s | 12（model8/fallback4）/ 12（revise10/pass2，corrected 0）/ 1 任务 1 次 | −8.33pt、Token −4.9%、耗时 +24.8%，**本子集不值**；n=12 单题 8.33pt 无统计显著 |
| G5 = G4+3采样 | — | skipped（余额 6.08，未以无效样本充数） | — | — | — | — | — |

**P0-2 答案可复算审计**：新增 `scripts/answer_audit.py`（数值算式复算含 tolerance、文本末态/反转矛盾检测、`unverifiable` 列人工）+ `tests/test_answer_audit.py` 6 条。报告 `evals/diagnostics/answer_audit_hard_v1_20261227_102043.{md,json}`：ok 35 / suspect 2（`h_t05` 数值 3.58 vs 冻结依据 14.25、`h_k04` 反转末态矛盾）/ unverifiable 5；`answer_audit_hard_v2_20261227_102043.{md,json}`：ok 41 / suspect 1（`h2_k04` 反转末态矛盾）/ unverifiable 0（≤2，无需 hard-v3）。hard-v1 已知问题记录 `evals/diagnostics/hard_v1_known_issues.md`（只诊断，不改冻结卷）。

**P0-3 线上预算剖面 + 引用召回放宽**：
- 线上剖面（G4 默认 + `HB_MAX_ROUNDS=9 HB_MAX_WEB_ROUNDS=9 HB_SOFT_DEADLINE=75 HB_HARD_DEADLINE=100`，模拟线上 17s/轮×9≈153s；run `evals/hard2_ab_runs/20261227_103153`，报告 `evals/diagnostics/online_profile_hard2_ab_20261227.md`）：**10/12 = 83.33%**（宽预算 G4 91.67% → −8.34pt；2 题 model_refusal；Token −12.8%；平均轮次 10.583；平均耗时 32.492s；health clean；cited 100% / coverage 31.97%）。**hard-v2 子集线上紧预算水位约 83.3%**，难度含不可转移算力约束；本地/官方 API 耗时不可外推线上。
- 引用召回（`HB_CITE_RECALL`，默认开；`0` 精确回退旧严格匹配）：关键 token ≥60% 且 ≥2，或数值/URL 命中即 cite，并加通用保守聚合匹配（求和/去极值均值/重复 token/文件数/行数/JSON true 汇总/重复 key/Markdown 表体/百分比总额/数值乘积/阈值计数等），不按题特判。单测 `tests/test_phase5_citations_recall.py` 10 条。官方 API 慢速新目录：heldout `evals/heldout_runs/20261227_111801` **118/120 = 98.33%**（不回归），cited **108/120 = 90.0%**，coverage **80.33%**；OOD `evals/ood_runs/20261227_112713` **36/36 = 100%**（不回归），cited **32/36 = 88.89%**，coverage **80.79%**；均达 ≥85% 目标。

**T14 失败挖掘**：新增 `scripts/failure_miner.py` + `tests/test_failure_miner.py`，报告 `evals/diagnostics/failure_miner_20261227_103337.{md,json}`（5 个 run：tasks 282 / passed 267 / failed 15；failure `retrieval_miss=1, gate_false_reject=2, wrong_answer=11, model_refusal=1`；top features `failure:wrong_answer=7, tool:run_command:parse_or_execution_error=4, refusal=3, stage:gate=2, mode:sandbox_blocked=2` 等）；对 metrics 与重判不一致的旧版校准 run 采用 metrics aggregate 并标 `grading_mismatch=true`，未改任何 prompt/playbook。

**T15 playbook 提案闭环**：新增 `scripts/playbook_propose.py` + `tests/test_playbook_propose.py`，从 failure_miner 报告与 `skills/*/playbook.md` 生成 `docs/experiments/proposals/01_sandbox_tool_guard.md` 及草案；规则仅允许改 `skills/*/playbook.md` 与同步字段、过 `skill_lint`、不含实体名/答案/题号。验证链：`skill_lint` 11 playbooks 0 errors；回放 `evals/run_eval.py` 11/11；heldout A/B 提案前 `evals/heldout_runs/20261227_111801` 118/120 = 98.33% → 提案后 `evals/heldout_runs/20261227_113155` 117/120 = 97.50%（−0.83pt > 0.5pt 回滚门槛）；OOD A/B 提案前 `evals/ood_runs/20261227_112713` 36/36 → 提案后 `evals/ood_runs/20261227_114127` 36/36（持平）。**结论 reject 并已回滚 `skills/programming_solver/{playbook.md,skill.json}`**；提案留档、失败闭环记录见 `docs/experiments/README.md`。

### Phase 5 校准：Verifier v6（P0-A，2026-12-27）

- **逐题审计（旧 G4 run `evals/hard2_ab_runs/20261227_102421`）**：新增 `scripts/verifier_revise_audit.py`，产出 `evals/diagnostics/verifier_revise_audit_20261227_115752.{md,json}`。12 题 verify 触发 12，**revise 10 / pass 2，corrected_used 0**；10 个 revise 中 **9 个是误伤**（h2_t01/h2_t03/h2_c01/h2_c03/h2_r01/h2_r03/h2_k03/h2_f01/h2_f03 verify 时候选正确却被改成错答），仅 h2_w01 verify 前是拒答 `无法确定` 真错，但 reflection 后仍改成错答 `S2:GO4PK:4`；最终 11/12，false_harm=9。
- **Verifier v6 判定规则**（`dsh/plan_verify.py`、`dsh/prompts.py`、`dsh/loop.py`，开关 `HB_VERIFY_REVISE_GUARD` 默认开，`0` 回退旧 fail-closed）：revise 只在满足其一才生效——(a) corrected 经 `validate_answer` 通过并应用；(b) issues 明确指出证据原文/任务格式与候选的直接矛盾（引证据句、数值 expected-got、显式失败复算、题面格式如单词间单个空格）。"insufficient evidence digest / cannot independently confirm / truncated / tool failure only"等证据不足类**降级为 pass + warning**；无 corrected 的 revise 保留候选并记 `revise_without_corrected` warning，不再触发 reflection。`tests/test_phase1_plan_verify.py`/`tests/test_verifier_probe.py` 补/改 3 条（无 corrected 不触发 reflection、证据不足降级 pass+warning、真矛盾仍 revise），全量 **290 tests OK**。
- **verifier_probe 4 题（官方 API `deepseek-flash`，`--gt-suspect-ids h_t05`）**：报告 `evals/diagnostics/verifier_probe_v6_20261227.md`，**caught 3/4**：h_w05 revise（corrected_used，`172→156`）、h_k04 revise（证据行 `final: ETAGREVIRREVLIS` 与候选 `REVLIS REVIR ETAG` 矛盾）、h_k07 revise（题面要求单词间单个空格，候选无空格）；h_t05 为 pass 并标 `*` GT 疑云，`missed_penalized=0`。
- **G4 校准后复跑**（官方 API、`--parallel 1`、先 `--only h2_k03` 探活 1/1，再全量新目录 `evals/hard2_ab_runs/20261227_120222`）：

| 版本 | run 目录 | 成功率（6 类） | avg_rounds | 平均 Token / 总 Token | 平均耗时 / wall | verify 分布 | corrected_used | 失败题 |
|---|---|---|---:|---:|---:|---|---:|---|
| 校准前 v5 | `20261227_102421` | 11/12 = 91.67%（web 1/2，其余 2/2） | 11.667 | 103,129.1 / 1,237,549 | 32.436s / 389.5s | revise 10 / pass 2 | 0 | h2_w01 |
| 校准后 v6 | `20261227_120222` | **10/12 = 83.33%**（file 1/2、web 1/2，其余 2/2；hard 6/6、medium 4/6） | 12.833 | 115,424.6 / 1,385,095 | 31.214s / 374.8s | pass 12 / revise 0 | 0 | h2_w03、h2_f03（均为模型拒答 `无法确定`） |

- **结论如实写**：v6 把误伤 revise 从 9 降到 **0**（revise 10→0）、avg_elapsed −3.8%、无 error/invalid（2 题按规则降级为 pass+warning），但成功率 **−1 题（11/12→10/12）未达 ≥11/12 目标**。原因不是 verifier 改错，而是模型本轮对 h2_w03、h2_f03 直接给出 `无法确定`（verify 证据不足仅降级 pass+warning，不再靠反射碰运气改答案）；旧轮 h2_f03 是候选正确被误 revise 保留了正确候选、h2_w03 由模型当轮解出。n=12 单题 = 8.33pt，波动不可归因于 verifier；v6 保留候选的策略在正确候选上为正贡献（9 题免误伤），但对拒答类不提供救援，需由 finalizer/reflection 策略单独处理。官方 API 耗时不可外推线上。

### Phase 5 校准：提案门槛修正 + 提案 02（P0-B，2026-12-27）

- **门槛修正**：`docs/experiments/README.md` 与 `scripts/playbook_propose.py` 模板统一为「`--repeat 2` 均值差 >0.5pt」或「单次差 >1 题（n=120 时 >0.83pt）且 OOD 不升/下降」才回滚；单次仅差 1 题必须补一次 `--repeat 2` 再裁定。原因：n=120 单次抽样存在 ±2 题波动，旧「单次差 >0.5pt」规则会把噪声误判成回退，从而否决一切合理提案。提案 01 保留旧门槛下 reject 记录（新门槛自 02 起适用）。
- **failure_miner 子类型**：`scripts/failure_miner.py` 对 `wrong_answer` 进一步拆通用子模式（format_whitespace/format/unit/multi_field/numeric/reasoning），不输出答案/gold 全文；新报告 `evals/diagnostics/failure_miner_20261227_121420.{md,json}`：5 runs / 282 tasks / passed 267 / failed 15，wrong_answer=11 中可分类 7 条：`format_whitespace=2`（h_k07、h2_k06）、`format=2`（r08、h2_k02）、`reasoning=2`（h_k04、h2_k04）、`numeric=1`（h_t05）；unit/multi_field=0；hard2 校准轮 4 条仅 metrics 可读单列为 `metrics_only_unclassified`。格式族（空格+格式）4/7 = 57.1% 为主因，crypto 占 3/4。
- **提案 02**（`docs/experiments/proposals/02_format_family_answer_guard.{md,_playbook.md}`）：目标 `skills/crypto_cipher/`，追加通用最终答案格式/空格/Python repr 防护步骤与反模式并同步 `skill.json` 五字段；`skill_lint` 11/11、`evals/run_eval.py` 11/11 通过；官方 API 慢速单并发先探活 1 题（heldout `20261227_121535` 1/1、OOD `20261227_122439` 1/1），A/B：

| 套件 | 提案前 | 提案后 | 变化 | 引用（前→后） |
|---|---|---|---|---:|
| heldout-v2 (n=120) | 118/120 = 98.33%（`111801`） | 118/120 = 98.33%（`121550`，avg_rounds 3.6、总 Token 1,357,246、avg_elapsed 4.152s） | 0pt | cited 90.0% → **91.67%**，coverage 80.33% → **82.5%** |
| OOD (n=36) | 36/36 = 100%（`112713`） | 36/36 = 100%（`122456`，avg_rounds 3.694、总 Token 426,699、avg_elapsed 4.551s） | 0pt | cited 88.89% → 88.89%，coverage 80.79% → **81.81%** |

 结论：按新门槛（0pt，无回滚触发）**adopt**，`skills/crypto_cipher/` 变更已提交；`tests/test_failure_miner.py`、`tests/test_playbook_propose.py` 补测后全量 **292 tests OK**。官方 API 耗时不可外推线上。

### Phase 5 校准：G5 Best-of-N=3（P0-C，2026-12-27，部分完成/余额 402）

- 探活 `evals/hard2_ab_runs/20261227_122921`（h2_w03，1/1，3 samples，30 轮，325,947 token，160.8s）通过后启动全量 `evals/hard2_ab_runs/20261227_123218`（12:32:18–12:48:01，wall 943.2s）。**显式 `HB_SAMPLES=3` 按现有语义覆盖全部 12 题（36 采样槽），并非仅 hard 题；本条如实记录，未改默认语义。**
- 前 9 题（h2_w01/w03/t01/t03/c01/c03/r01/r03/k01）全部有效成功；第 10–12 题（h2_k03、h2_f01、h2_f03）在 ~23s 内因 **HTTP 402 Insufficient Balance** 返回 `model_unavailable`（无模型调用、tokens=null），`health.ok=false`、`timeouts=3`，当前账号余额 `-0.01 CNY`（`is_available=false`）。按规则停止，**未删除 run 目录、未重试、未把 3 个无效样本当质量失败/成功**；G5 全量口径标 **skipped/partial（额度耗尽）**。

| 组 | 有效 n | 成功率（有效题口径） | hard 分项 | avg_rounds | 平均 Token / 总 Token | 平均耗时（有效题） | samples 触发/选择 |
|---|---:|---:|---|---:|---:|---:|---|
| G4 v6 校准后 `20261227_120222` | 12 | 10/12 = 83.33% | 6/6（medium 4/6） | 12.833 | 115,424.6 / 1,385,095 | 31.214s | 1 sample/task |
| G5 `20261227_123218` 有效题 | 9 | **9/9 = 100%**（raw 9/12=75% 含 3 invalid_402，不作质量口径） | 5/5（file hard invalid；medium 4/4） | 17.0（hard 17.4 / medium 16.5） | 165,331.2 / 1,487,981（hard 169,257 / medium 160,424） | 96.97s（hard 97.65 / medium 96.12） | 12/12 启用 ×3、共 36 槽；majority 9/9；selected_index 1=8、2=1；7 题三样本同答、2 题两值 |

**结论**：G5 全量因余额耗尽未完成，**不能把 raw 9/12=75% 当质量结果**，也无完整 12 题 hard 对比；有效 9 题全过（含 5 hard、4 medium）未见相对 G4 单样本的 hard 明确加分，而有效题平均耗时约 3.1×、平均 Token +43%，且 3 样本对全部题生效（36 槽），性价比不佳。待账号充值/额度恢复后需按 hard-only 语义重跑 G5 才能正式裁定；官方 API 耗时不可外推线上。

### Phase 6 工程收口（T16–T18，2026-12-27）

- **T16 拆 `dsh/loop.py`**：拆为 `dsh/state.py`（`RunState` + finalization/gate 工厂）与 `dsh/phases/{plan,research,finalize,verify,gate}.py` 五个 phase mixin；公共 `AgentLoop`/`run_agent`/`RunState` 及 `parse_dsml_tool_calls`/`parse_tool_arguments`/`execute_tool_calls`/`collapse_old_tool_messages`/`trim_messages` 保持 `dsh.loop` 导入兼容，`call_model`/`log` 经 `dsh.loop` 解析以保留既有测试 patch 点。`dsh/loop.py` 从 2640 行降至 **370** 行（`state.py` 103；phases plan 276 / research 732 / finalize 722 / verify 260 / gate 380）。
- **T17 拆 `dsh/agent_contract.py`**：拆为 `contract_text.py`（228）、`output_contract.py`（400）、`uncertainty.py`（188）、`tool_result.py`（272）、`answer_gate.py`（358）；`agent_contract.py` 保留为 75 行显式 re-export 兼容层（`__all__` 保留公共 API）。纯搬移不改逻辑。
- **验收**：`python -m unittest discover -s tests` **301 tests OK**（新增 trace 分流不变量测试）；`evals/run_eval.py` 11/11；ruff All checks passed。
- **P0-1 修复 `scripts/check.ps1` 误报（真实状态）**：此前 `check.ps1` 的 forbidden symbols gate 未排除 `scripts/ci.sh`，会自命中 `scripts/ci.sh:39` 的禁词串导致 PS5.1 失败；已在该 gate 的 Paths 加 `:!scripts/ci.sh` 与 `ci.sh` 对齐。修复后 PowerShell 5.1 实跑 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\check.ps1 -Python <3.12>` 走到 `[check] ruff: ok` / `[check] all passed`；`bash scripts/ci.sh` 全绿；`.github/workflows/ci.yml` 的 windows job 运行同一 `check.ps1`、ubuntu job 运行 `ci.sh`。
- **P0-2 拒答救援（v7）**：`HB_REFUSAL_RESCUE` 默认开（`0` 关闭）。finalize 后、gate 前若候选是拒答占位且有证据（`evidence_count()>0`），做一次无工具 model 调用（`disable_thinking=true`、`max_tokens=2048`、`timeout≤20s`、temperature 0）要求严格 JSON `{answer,evidence_ids,reason}`，`validate_answer(allow_uncertain=False)` 且非拒答且证据 id 有效才替换；结果记 `gate_report.refusal_rescue` 并由 `report_metrics.py` 汇总触发/接受/救回。单测新增 7 条，全量 300 tests OK。G4 v7 `hard2_ab_runs/20261227_134604` = **11/12（91.67%）**，但 rescue 触发 1 / 接受 0 / 救回 0（`h2_w03`/`h2_f03` 为模型自行答对，`h2_w01` 救援后仍拒答），如实不声称靠 rescue 救回。
- **P0-3 G5 hard-only `HB_SAMPLES_SCOPE`**：默认 `all` 保持历史语义（显式 `HB_SAMPLES` 覆盖全部题）；`hard` 时显式 `HB_SAMPLES` 仅用于 hard，其余 1；不设 `HB_SAMPLES` 仍 hard→3/其他→1。单测覆盖两种语义。旧 G5 run `20261227_123218`（未设 scope，12 题×3=36 槽、后 3 题 402 无效）保留为历史记录；hard-only 全量 `20261227_135533`（24 槽）**11/12 = 91.67%**（hard 6/6、medium 5/6），avg_elapsed 64.788s（hard 99.865s ≈ 3.1× G4 v7），总成功率与 G4 v7 持平、性价比不划算，结论如实写入 `docs/experiments/README.md`。
- **P0-4 提案采纳门槛**：`docs/experiments/README.md` 与 `scripts/playbook_propose.py` 模板加入 Adoption gate（不降 + 可测增益，或写明风险论证并标 `[observe]` 进下轮复核清单）；提案 02 为 0pt 持平，记录改为 **adopt `[observe]`** 并列入下轮复核清单；`tests/test_playbook_propose.py` 补断言。
- **T18 文档与 CI**：新增 `docs/ARCHITECTURE.md`、`scripts/ci.sh`（bash：py_compile → unittest → skill_lint → 3 条 git grep 门禁 → ruff）、`.github/workflows/ci.yml`（ubuntu 跑 ci.sh + windows 跑修好的 check.ps1，本地已校验 YAML 与 `bash scripts/ci.sh` 通过）；`evals/README.md`、`docs/experiments/README.md` 已补齐本轮记录。`evals/live_web/` 仍为 draft 不冻结（blocked by owner）。P1-2 拆 `dsh/answer.py` 为可选高风险项，本轮未做（保持 1190 行单文件以免引入回归风险）。
- **P1-1 模型回归（T16/T17 + v6 + 提案 02 后）**：先探活 1 题（heldout `w01` 1/1、OOD `o_w01` 1/1），官方 API `deepseek-flash` `--parallel 1`：
  - OOD `ood_runs/20261227_141933`：**36/36 = 100%**，cited 32/36 = 88.89%（≥85%），coverage 79.17%，avg_rounds 3.75、avg_elapsed 4.515s，health 全绿 → 不回归。
  - heldout `heldout_runs/20261227_140935`：**117/120 = 97.50%**，cited 104/120 = 86.67%（≥85%），coverage 76.35%，avg_elapsed 4.302s；失败 `w15`（341.0 vs 328.5，基线 `121550` 同一题亦失败）、`f04`/`f05`（read_file timeout 无证据 → `无法确定` fallback_abstain，rescue 记 `no_evidence`）。因单次差 1 题按新门槛补一次 repeat（`heldout_runs/20261227_142225`）：**117/120 = 97.50%**，cited 107/120 = 89.17%，coverage 80.97%，avg_elapsed 3.719s；失败 `w15`、`f04`（同上）、`r08`（输出前缀「取到红球的概率是 2/5」exact 不中）。**如实结论：OOD 与引用（≥85%）达标；heldout 两次均 117/120，低于 ≥118/120 目标 1 题（−0.83pt），未完全确认不回归**；失败集中在既有数值错与工具超时/格式随机波动，未发现 T16/T17 重构或拒绝救援逻辑导致的确定性回归；未挑单次结果粉饰，保留全部 run 目录。官方 API 耗时不可外推线上。

## 搜索/抓取能力增强（T1–T5，2026-12-27）

- **T1 修复 bing/so360**：`bing_search` 英文走 Bing RSS（去掉会返回无关热门的 `ensearch=1`，`min_score=1`），中文走 HTML 列表解析 `li.b_algo` 并用 CJK 二元组宽松过滤；`so360_search` 检测最终 URL 含 `qcaptcha.so.com` / 页面含“访问异常页面/验证码”即记日志 `provider=empty(so360 reason=anti_bot_captcha_redirect)` 并返回空，不再死循环。空结果/异常统一记录 `provider=empty(<name> reason=...)`。
- **T2 新增搜索源（provider 插件，manifest `trusted: true`）**：`duckduckgo_search`（POST `html.duckduckgo.com/html/`、浏览器 UA、1.2s 限速锁、解码 `uddg` 真实 URL）、`searxng_search`（3 个默认公共实例轮询 + 失败 120s 冷却，`SEARXNG_URL` 可覆盖）、`bing_news_rss` / `google_news_rss`（RSS item title/link/description，`source` 分别为 `bing_news_rss` / `google_news_rss`）、可选有 key 的 `brave_search` / `tavily_search`（`requires_env` 缺 key 时 `skill_search`/`plugin_search_jobs` 自动跳过）。`dsh/providers.py` 新增 `_provider_disabled` 支持 `HB_SEARCH_DISABLE_PROVIDERS` 与 `requires_env`；无新依赖。
- **T3 健康轮询 + 结果合并**：`_PROVIDER_STATE` 泛化为通用 health（`ok/fail/empty/captcha/timeout` 计数、连续失败≥2 或 captcha 冷却默认 100s、`HB_PROVIDER_COOLDOWN_S` 可调），`FetchService` 的 primary/round2 都跳过冷却源并记录超时/空/captcha；`merge_search_results` 用 `canonical_url` 去重、多源命中保留 `sources`、每个结果保留 `source`，按 `relevance_score + 权威域加权(+1.5)` 稳定排序（`.gov/.gov.cn/.edu/.edu.cn/.int` 等后缀及联合国/欧盟等白名单）。
- **T4 `web_fetch` → `browser` 自动兜底**：`FetchService.fetch_one` 在 `_check_fetch_status` 返回 403/412/451 或检测到 200 短文本 JS 壳（`__NEXT_DATA__`/`ytInitialData`/`window.__INITIAL_STATE__`/`<script` 占主体）时，若 `HB_BROWSER_FALLBACK` 开且 `BrowserService.is_available()` 通过，调 `browser.open` 渲染取正文；输出头标 `fallback=browser reason=...`，仍受 `max_chars` 长度截断；单任务最多 2 次、剩余预算 <15s 跳过、URL 复用协议白名单与 `is_private_host` 校验；browser 不可用/失败保留原 HTTP 错误提示；重复短壳不重复消耗兜底次数。
- **T5 查询降级重试**：`web_search` 汇总后若所有 provider 0 条或词面相关命中 <2 条，自动以 `simplify_search_query` 去掉引号/标点并截短（中文≤24字、英文≤6词）重试 1 次；仍为空则保留原空结果并记日志；不新增模型调用/轮次；`HB_SEARCH_QUERY_DEGRADE`/`HB_QUERY_DEGRADE` 可关闭。
- **零 token 自证（非评测）**：用一次性命令直接调 `dsh.providers` 各源各跑 1 条中文+1 条英文查询（不调模型，0 token），本机实测 baidu 3/5、bing 5/5 稳定；searxng、seznam、toutiao 有结果但相关度/耗时波动；so360 仍 captcha 空、wikipedia 超时空、bing_news_rss 被重定向首页、google_news_rss ConnectTimeout、duckduckgo ConnectTimeout；缺 key 的 brave/tavily 秒级跳过。完整探针表与首条 URL 见 `evals/README.md` 末节（仅证明通路，不代表联网答题成绩，本地耗时不可外推线上）。

## Known limitations

- strict 沙箱（AST/正则黑名单 + 进程内 audit hook）只用于防误操作，**不是安全边界**；真正隔离需要容器或受限用户。
- **真联网能力未评（N/A）**：`evals/live_web/` 20 题仍为 draft（未冻结、未跑模型，API 余额 402，2026-12-27）。零 token 通路体检：早期记录见 `evals/diagnostics/web_provider_probe_20261227.md`（当时仅 baidu 稳定）；T1–T5 增强后的多源探针见 `evals/README.md` 末节——本机 baidu/bing 稳定，searxng/seznam/toutiao 有结果但相关度/耗时不稳定，so360 仍 captcha 空、wikipedia 超时、News RSS 因重定向/网络超时空、DDG ConnectTimeout，可选 brave/tavily 缺 key 自动跳过；只证明搜索/抓取通路，不代表联网答题能力，不宣称任何 live 成绩，本地耗时不可外推线上。
- 本地 OCR：`skills/attachment_clues/ocr.py` + `skills/attachment_clues/rec.onnx`（PP-OCR rec 模型，release 资产；SHA-256 见“大资产”表）。
- 历史迭代日志中的分数、Token 与评测结论来自内部实验目录，未随本仓库提供，不可复现；详见 `CHANGELOG.md`。
- 已完成依赖倒置：FetchService 通过构造注入 `(workspace, providers, net_policy, downloader)` 获得协作者，不再回指 ToolExecutor。
