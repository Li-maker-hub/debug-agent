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
- `skills/`：10 个 playbook + 2 个 provider；示例：`skills/searxng_search/skill.json`、`skills/searxng_search/provider.py`、`skills/crypto_cipher/skill.json`、`skills/attachment_clues/ocr.py`、`skills/attachment_clues/rec.onnx`。
- `tests/test_agent_core.py`、`tests/test_invariants.py`、`tests/fixtures/minimal_loop_trace.json`。
- 入口：`dsh_agent.cmd`（调用 `agent.py`）与 `dsh_agent.exe`（由 `tools/launcher.cs` 编译的启动器）。
- `tools/launcher.cs`、`tools/crypto_cli.cpp`、`tools/crypto_cli.exe`、`README.md`、`CHANGELOG.md`。

## 运行契约与产物

- 运行在 `Path.cwd()` 生成 `agent_trace.jsonl`（字段 `seq/turn/time/role/end_time`，`time` 单调不降，`end_time >= time`）、`decision_trace.jsonl`（既有 `choice/score/noul` 键名不变）和 `downloads/` 目录。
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

- playbook 最小字段：`name`、`type: "playbook"`、`description`、`when_to_use`、`capabilities`、`prompt`（同目录 Markdown 文件）；模型通过 `use_skill(name)` 按需展开。示例见 `skills/crypto_cipher/skill.json`。
- provider 最小字段：`type: "provider"`、`"trusted": true`、`entrypoint: "provider.py:search"`；入口须为 `skills` 目录内的 `.py` 文件且小于 512KB。接口返回 `list[dict(url,title,snippet,source)]`，参考 `skills/searxng_search/provider.py` 与 `skills/searxng_search/skill.json`。

## 测试

```powershell
python -m unittest discover -s tests
```

当前测试数：**134 = 122（`tests/test_agent_core.py`）+ 12（`tests/test_invariants.py`）**。

## Known limitations

- strict 沙箱（AST/正则黑名单 + 进程内 audit hook）只用于防误操作，**不是安全边界**；真正隔离需要容器或受限用户。
- 本地 OCR：`skills/attachment_clues/ocr.py` + `skills/attachment_clues/rec.onnx`（PP-OCR rec 模型）；`skills/attachment_clues/rec.onnx` 的 SHA-256：`48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b`。
- 历史迭代日志中的分数、Token 与评测结论来自内部实验目录，未随本仓库提供，不可复现；详见 `CHANGELOG.md`。
- FetchService 通过 owner 回指 ToolExecutor，债务待解。
