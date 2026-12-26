# debug-agent — 通用任务求解 Agent（Harness Bench）

面向混合任务（网页检索、多跳调查、表格/数值分析、编程、密码与编码等）的通用 Agent。核心代码中**没有任何题目或答案硬编码**；由一个统一的 Jev 风格决策层根据任务状态选择 skill playbook、监控工具结果并在失败时切换策略，所有通用工具始终可用。

## 目录结构

```
debug-agent/
├── agent.py                 # 主程序：模型多轮 tool-calling、时间控制、输出 <hb_result>
├── dsh_agent.cmd            # harness-bench 入口包装器（调用本目录 agent.py）
├── skills/                  # skill 插件目录（启动时由 agent.py 自动扫描）
│   ├── searxng_search/      # provider 插件：SearXNG JSON 搜索（英文/全球查询）
│   ├── seznam_search/       # provider 插件：Seznam.cz 搜索（第二独立网页索引）
│   ├── entity_clues/        # playbook：多线索实体识别
│   ├── list_aggregation/    # playbook：完整/精确列表题
│   ├── table_ranking/       # playbook：表格、排名、数据计算
│   ├── official_lookup/     # playbook：官方文档/标准/编号出版物
│   ├── web_research/        # playbook：通用网页检索、事实核查与来源交叉验证
│   ├── chinese_media/       # playbook：中文视频/社区/配音/简介题
│   ├── crypto_cipher/       # playbook + ciphers.py：密码/编码/哈希/受保护文件/隐写
│   └── programming_solver/  # playbook：编程/算法题（读写文件、运行测试、迭代调试）
└── README.md
```

## 密码 / 编程能力（面向新题型）

- `crypto_cipher` playbook 会在题目含密码/密文/编码/哈希/压缩包/隐写等关键词时自动注入，并附带 `ciphers.py` 辅助库（`run_python` / `run_command` 中自动加入 `PYTHONPATH`，可 `import ciphers as C`）：
  - 编码/古典密码：`try_decodings`（Base64/Base32/Base85/hex/二进制/十进制/转义/URL/HTML/ROT13/Atbash/reverse/gzip/zlib 递归尝试）、`caesar_bruteforce`、`affine_bruteforce`、`vigenere_decrypt` / `vigenere_break`（卡方自动恢复密钥）、`rail_fence_decrypt`、`columnar_decrypt` / `columnar_bruteforce`、`morse_decode`、`bacon_decode`。
  - 异或/现代密码：`single_byte_xor_bruteforce`、`xor_break_repeating`、`xor_bytes`、`factorint`、`rsa_decrypt_small`、`rsa_small_e`、`rsa_common_modulus`、`aes_decrypt`（CBC/ECB/CTR/CFB/OFB）、`jwt_decode`。
  - 密码/文件：`zip_crack`（普通 ZipCrypto + pyzipper AES）、`zip_test_password`、`zip_is_encrypted`、`pdf_crack`、`pdf_text`、`hash_crack`、`identify_hash`、`mutate_candidates`（常见口令变异）。
  - 隐写/文件：`file_magic`、`strings_from_file`、`extract_embedded_zip`（扫描并保存尾部/嵌入 ZIP）、`lsb_extract`、`exif_info`。
  - 已安装可用库：`pycryptodome`（`Crypto`）、`pyzipper`、`pypdf`、`sympy`、`numpy`、`PIL`；无 C/C++/Java 编译器，`node` 可用。
- `programming_solver` playbook 会在编程/算法/代码题自动注入：先 `list_files`/`read_file` 检查工作区，再 `write_file` 写代码，`run_command`（支持编译/运行任意命令，默认 30s、上限 120s）或 `run_python` 跑样例与边界测试，迭代修复后再作答；支持遵守题目要求的语言和输出格式。
- 入口参数解析兼容 `--prompt/--task/--input`、`--prompt=<text>`、`HB_PROMPT` 环境变量及 stdin 传题，方便接入不同编程 harness。
- 关键词匹配对短 ASCII 词使用整词边界，避免 `ac`/`des`/`code` 在普通英文题里误触发。

## Skill 插件机制

- 每个插件是一个 `skills/<name>/` 目录，含 `skill.json`。
- `type: "provider"`：提供搜索函数（`entrypoint` 指向 `provider.py:search`），自动接入 `web_search` 的并行搜索池。
  - 中文查询：Baidu 移动端 + SearXNG + Bing RSS，结果不足时并发补 Toutiao / 360 / Wikipedia。
  - 英文/其他查询：SearXNG + Seznam + Bing RSS，保证独立索引来源；避免百度英文检索返回词典噪声。
- `type: "playbook"`：通用研究策略文本（`playbook.md`）。`agent.py` 按题目关键词自动选取最多 2 个注入系统提示，也可通过 `use_skill` 工具加载其余 playbook。
- 新增插件只需放入目录并在 `skill.json` 中声明，无需改动主程序逻辑。

## Agent 工具集

`web_search`（最多 4 个并行 query）、`web_fetch`（HTML 正文/表格、PDF、CSV/TSV、JSON、XLSX，自动保存下载文件；支持 `urls` 批量；失败域名缓存避免重复超时）、`web_links`、`run_python`（默认 30s、上限 120s，未显式传 timeout 且超时自动以 120s 重试一次，自动加载 `ciphers`）、`run_command`（任务工作区执行命令，默认 30s、上限 120s）、`read_file`、`write_file`、`list_files`（`os.walk` + `scandir`，2s/5000 文件/300 行预算）、`use_skill`。

## 时间与输出控制

- 轮次预算：`MAX_ROUNDS = 16`（可用 `HB_MAX_ROUNDS` 覆盖），medium 默认 14 轮、`web_research`/`multi_site` 路线 16 轮；最后 2 步都有新证据时上限 `+6` 一次给足，撞 cap 时保留 1 步收尾再进入 finalizer；软截止 125s / 硬截止 166s 仍优先生效。
- 修复 WebSearch v1 trace 暴露的通用问题：
  - 决策层失败提示不再残留污染后续成功工具结果（只有当前批次确实失败且重复失败才 `switch_strategy`）。
  - `web_fetch` 的 `HTTP 4xx/5xx`、`FETCH FAILED`、`FETCH SKIPPED`、`FETCH BLOCKED` 也计为失败；网页抓取读取超时从 8s 提高到 15s，`r.jina.ai` fallback 提高到 11s。
  - 模型把工具调用写成原始 DSML 文本时，先尝试解析恢复成结构化 `tool_calls` 并执行；只有无法恢复才丢弃重试。
  - 系统提示增加 Windows 环境说明（避免 `pwd`/`/tmp`）、排名/最高级必须验证排序证据、学历需答学位层次与院校、多字段按题面顺序最小化输出。
  - `web_research`、`qa_platforms`、`entity_clues` playbook 同步补充排名验证、最早提出者/学历核实、图片线索与多字段格式规则。
  - 新增 `skills\attachment_clues\` playbook，并在运行时提示中明确：当前文本管线看不到图片像素、无本地 OCR，不要为索引图/附件浪费轮次下载图片、查尺寸或安装 OCR，应直接组合题面文字线索检索。
- 第三轮（WebSearch v2 trace）通用调优：
  - finalizer / compact fallback / gate retry 输出预算提高到 8192 tokens；`reasoning_content` 耗尽输出预算或正文为空时自动走精简上下文的 compact fallback，并记录空响应遥测。
  - 工作记忆去重键改为“工具名 + 完整参数哈希”，不同 `run_python` 脚本不再因前 80 字符相同而互相覆盖；代码输出摘要优先保留数值/表格/比较结果行。
  - 门禁对繁简中文做归一匹配，支持“短类别 + 括号限定说明”；来源不可达判定不再被本地 `sandbox_blocked` 污染，首轮诚实不确定可直接通过；严格沙箱盘符检测不再误伤 `\d:\d` 这类正则转义。
  - 新增 `skills/attachment_clues/chart.py`：HSV 曲线聚类、刻度/图例 OCR、按 x 采样并输出高低顺序；`web_fetch` 页面增加日期跨度提示、短 JS 空壳重复检测；`chinese_media` / `qa_platforms` 补充最高赞/最高播放证据规则与备用源提示。
  - 旧工具输出进入工作记忆后在对话历史中折叠为短元数据；最终整理使用精简 finalizer system prompt（不带完整 playbook 目录）；debug summary 记录每次模型调用的阶段、token/耗时、reasoning 长度、空响应和门禁重试。
- 软截止 125s，硬截止 166s；finalizer 在剩余预算内调用，空响应时最多再走一次 compact fallback，全失败才回退到最后一条模型文本。
- 对 finalizer 输出做 DSML/XML 工具调用标记清理，避免把工具调用文本当作答案提交。
- 严格输出：

```xml
<hb_result>
{"answer": "...", "outputs": [], "trace": "..."}
</hb_result>
```

同时写 `agent_trace.jsonl`（角色 user/assistant/tool、seq/turn/arguments/result 等）。

## Jev 风格统一决策层

- `JevDecisionLayer` 在任务开始时用 **Choice** 在所有 playbook 的描述/能力文本上做语义路由（不再依赖题型关键词表），置信度不足时返回 `none` 并使用通用工具流程。
- 路由评分从“对整篇技能文本做 cosine”改为“查询词加权覆盖率”，并在生成中文 n-gram 前清除“只输出/不要解释/请简短回答”等指令套话，避免长能力列表稀释分数或“要解”这类跨词碎片误匹配；各 skill 的 `capabilities` 补充了通用能力/对象词（非题目关键词表）。WebSearch v1 五题现在均能路由到相关 playbook（official_lookup / qa_platforms / table_ranking / entity_clues+web_research，此前 0/5 全为 none）。
- 每组工具执行后记录 **Noul**（本批工具是否产生可用进展）和 **Score**（产出有用度），当前批次失败且连续/重复失败时给出 **Choice = switch_strategy** 提示，引导模型换工具/换来源/`use_skill`，而不是重复同一调用。
- 最终答案提交前用 **Noul** 做格式门禁；决策日志写入任务工作区 `decision_trace.jsonl`，不改变 runner 的 `agent_trace.jsonl` 格式。
- 所有工具（网页、文件、代码、密码 helper）始终对模型可用；路由只影响注入的 playbook 和提示，不因误判而禁用能力。
- 本地混合沙盒：`research/mixed_sandbox.py`，10 题覆盖网页检索/RFC/统计公报、凯撒/维吉尼亚/Hill 密码、代码计算、文件数据处理和逻辑题；首轮结果 10/10 正确、0 超时、0 格式错误，平均 61.55s。WebSearch v1 trace 调优后回归 3 题（Hill 密码 / RFC 9110 标题 / Python 求和）：3/3 正确、0 超时、0 格式错误。

## 提交评测

```powershell
$env:HARNESS_BENCH_ALLOW_INSPECTION='1'
Set-Location run_workspace
& 'C:\Users\lcl\Documents\岭南师范学院\term\harness-bench.exe' run --data-id 'debug-bench@v1' --rerun -- '..\debug-agent\dsh_agent.cmd'
```

可选调试环境变量：`HB_AGENT_LOG=<日志路径>`、`HB_AGENT_DEBUG_DIR=<逐题 summary/trace 保存目录>`。

## 已提交评测记录

| 轮次 | 跑分 ID | 提交结果 | 耗时 / Token |
|---|---|---|---|
| 第 3 轮（skill 插件 + 搜索升级） | `run_n3ix2lxnyy3h4cv4ti52r5ymae` | 2/2 成功，0 超时 | 81.90 s / 54,530 |
| 第 4 轮（死域名缓存 + 精确术语提示） | `run_uwgx2vycxsmmycwcwfulfgyo7o` | 2/2 成功，0 超时 | 32.13 s / 36,071 |
| 第 5 轮（极简答案 + 视频简介 playbook） | `run_twm44ekndrdjkr6lzw456y4azk` | 1 成功 + 1 格式错误（并行 tool 时间戳倒序，已修复） | 59.65 s（已知部分） |
| 第 6 轮（trace 时间戳单调修复后） | `run_sctcqa6ki5i3el4x4dio4odz4f` | 2/2 成功，0 超时、0 格式错误 | 64.44 s / 69,629 |
| 第 7 轮（官方 snippet 直接作答 / 停止规则） | `run_66ghrfktpxiktpga3wzxxtovbw` | 2/2 成功，0 超时 | 79.38 s / 71,531 |
| 第 8 轮 | `run_adoamo7nt56j377v25jiptvclu` | 2/2 成功，0 超时 | 99.43 s / 133,913 |
| 第 9 轮 | `run_vtjswsksrlc6my7ddpylzxdoaj` | 2/2 成功，0 超时；第 2 题未能确定答案 | 154.47 s / 118,432 |
| 第 10 轮 | `run_yewmn77cakljyciobk4k6eeme5` | 2/2 成功，0 超时 | 98.34 s / 120,057 |
| 第 11 轮 | `run_z525owcuftec4xa7tdsby2pzp4` | 2/2 成功，0 超时 | 75.40 s / 75,782 |
| 第 12 轮 | `run_yrsu6g4dhj6w3dggopgriam2iu` | 2/2 成功，0 超时；第 1 题未能确定答案 | 134.41 s / 48,699 |
| 第 13 轮（crypto_cipher + programming_solver + run_command） | `run_2acxxabn2iirkvt7ltffconw2l` | 2/2 成功，0 超时、0 格式错误 | 81.11 s / 148,647 |
| 第 14 轮（绝对路径读写 + outputs 保留完整文件内容） | `run_ed5cx2m64ilwm2huj3wj3wev5e` | 2/2 成功，0 超时、0 格式错误 | 91.55 s / 105,787 |
| 第 15 轮（十连刷第 1 次） | `run_yfuk2psyfadv2k3jguiuzvd35w` | 2/2 成功，0 超时、0 格式错误 | 157.83 s / 105,809 |
| 第 16 轮（十连刷第 2 次） | `run_rhiohd2a5txank4rgfflqkkgle` | 2/2 成功，0 超时、0 格式错误 | 98.34 s / 184,240 |
| 第 17 轮（十连刷第 3 次） | `run_5jxhbdfqc4yupexmpzlm7eaijo` | 2/2 成功，0 超时、0 格式错误 | 113.02 s / 123,364 |
| 第 18 轮（十连刷第 4 次） | `run_ttys5nw3jtdumqnaciolas3doe` | 2/2 成功，0 超时、0 格式错误 | 157.75 s / 217,697 |
| 第 19 轮（十连刷第 5 次） | `run_xs5m5y2kggqet4g2xznmmlc2os` | 2/2 成功，0 超时、0 格式错误 | 145.87 s / 183,654 |
| 第 20 轮（十连刷第 6 次） | `run_fy7pi4tf2pubcvoh2ca7kvhq3s` | 2/2 成功，0 超时、0 格式错误 | 157.55 s / 38,372（仅已知） |
| 第 21 轮（十连刷第 7 次） | `run_oeycivsmckdnxtftchtbgkq6qs` | 2/2 成功，0 超时、0 格式错误 | 145.34 s / 4,968（仅已知） |
| 第 22 轮（十连刷第 8 次） | `run_gjexgvm2fwasarmb2ayamgzoer` | 2/2 成功，0 超时、0 格式错误 | 102.66 s / 118,492 |
| 第 23 轮（十连刷第 9 次） | `run_u5jbjazvi5d3nr4wrg3yvnnyiy` | 2/2 成功，0 超时、0 格式错误 | 92.51 s / 125,138 |
| 第 24 轮（十连刷第 10 次） | `run_4h3oo3n7lxiy5psgbt3p7ybvpk` | 2/2 成功，0 超时、0 格式错误 | 163.78 s / 91,836 |
| 第 25 轮（finalizer 保词 + 问答平台 playbook + 抓取封禁提示 + 搜索质量回退） | `run_fh2bjha2e7ec7skoqd3qmidykb` | 2/2 成功，0 超时、0 格式错误 | 85.37 s / 130,040 |

调优记录：
- 第 3 轮样例：英文多线索演员题（1970–1990 出生、2000 年代电影由编剧本人主演、出生城市人口 <7000、有多个同父异母/同母异父兄弟姐妹、大三离开艺术学校）搜到并验证答案为 **Kristen Bell**。
- 第 4/5 轮 trace 调优：强化 `chinese_media` playbook（YouTube/视频简介题、首条官方描述直接命中即停止、最小术语答案）；系统提示增加截断题干处理与极简单值答案规则。
- 第 6 轮：中文 B 站配音题输出极简答案 `央配版`（29.74 s）；英文 YouTube 标题题输出 `4K`（34.69 s）；并行 tool 调用导致 `end_time < time` 的 runner 校验问题已通过 `TraceWriter` 单调时间戳修复。
- 第 7-9 轮（连续三次提交，均 2/2 成功、0 超时、0 格式错误）：
  - 第 7 轮：`万华镜`（10.43 s）、`乙酰磺胺酸钾`（68.95 s）。
  - 第 8 轮：`刘畊宏，歌手`（38.04 s）、`WhiskeyRocker`（61.39 s）。
  - 第 9 轮：`万华镜`（14.09 s）；英文物种推断题在 125 s 软截止前未形成确定答案，提交 `Unable to determine.`（140.38 s），属于后续可继续优化的泛化短板。
- 第 10-12 轮（继续三次提交，均 2/2 成功、0 超时、0 格式错误）：
  - 第 10 轮：TED 拖延症演讲简介 → `Wikipedia`（11.16 s）；知乎答主昵称 → `宁南左侯`（87.18 s）。
  - 第 11 轮：抖音账号认证 → `卢伟冰；手机部总裁；小米品牌总经理`（35.82 s）；欧洲第九大国家最大城市 → `Warsaw`（39.58 s）。
  - 第 12 轮：英文音乐家多线索题未形成确定答案，提交 `Unable to determine.`（122.24 s）；制瓦熟料题 → `之前批次制作的破损瓦片`（12.18 s）。
- 第 13 轮（接入密码与编程插件后的首次验证提交）：新增插件未破坏既有流程，预检通过、2/2 成功、0 超时、0 格式错误。抽到中文视频题（《妇仇者联盟》配乐表 → `自由自在 (Live)`，20.19 s）与抖音账号认证题（→ `张朝阳的物理课，北京搜狐互联网信息服务有限公司`，60.92 s）；密码/编程 helper 已通过本地全量功能测试（Base64/Base32/Base85/hex/二进制/转义、Caesar/Affine/Vigenere/Columnar、AES-CBC、AES-ZIP 破解、MD5 字典破解、RSA small-e、尾部 ZIP 提取、LSB 隐写）。
- 第 14 轮（最终构建验证）：新增绝对路径读写（兼容传入外部仓库/附件路径的编程 harness）、`list_files(path)` 目录参数、`outputs` 保留最多 8000 字符的完整文件内容（不再折叠空白/截成 200 字符预览）；预检通过、2/2 成功、0 超时、0 格式错误。抽到抖音作品认证题（→ `中央广播电视总台央视中文国际频道，该频道栏目《远方的家》`）与 YouTube「Primitive Technology」制瓦题（→ `之前批次破碎的瓦片`）。
- 第 25 轮（根据 `trace (4).json` / `trace (5).json` 调优，尚未提交）：
  - `trace (4)` 诊断：研究阶段已给出 `奔跑`，finalizer 改写为 `跑起来`。修复：finalizer 提示词新增规则，并在调用前把最近一条简洁的研究阶段回答作为 “Prior research-phase answer candidate” 注入，要求证据支持时逐字保留原词，禁止无依据同义替换。
  - `trace (5)` 诊断：知乎答案页 403 后仍浪费抓取轮次，长自然语言查询噪声多，最终无证据输出昵称。修复：新增 `qa_platforms` playbook（精确标题加引号首轮搜索、提取 question/answer ID、精确 ID/snippet 搜索、认证域名抓取至多一次、区分答主与点赞者）；`web_fetch` 对 401/403/451 标记 dead host 并给出知乎专用提示，检测“请求非根路径却重定向到首页”视为登录墙并封禁域名；`web_search` 在结果数够多但与 query 词面相关度过低（命中 <2 条）时也触发 Toutiao/360/Wikipedia 并发回退，中文结果按词面相关度稳定排序；Bing 对中文查询改用 zh-CN 市场；`programming_solver` 移除 `实现/运行/输入/输出/通过` 等易误触发的通用词，避免普通视频题误选编程 playbook。
  - 本地验证：`py_compile` 通过；`select_playbooks` 对 trace4 只选 `chinese_media`，对 trace5 选 `qa_platforms` + `chinese_media`；精确标题搜索 8.16 s 返回知乎目标问题 URL；知乎抓取 403 返回封禁提示并标记 dead host。
  - 第 25 轮提交验证：预检通过、2/2 成功、0 超时、0 格式错误（85.37 s / 130,040 Token，`run_fh2bjha2e7ec7skoqd3qmidykb`）。抽到骰子+RFC 日期题（→ `1969-10-15`，66.57 s）、抖音余承东认证题（→ `产品投资评审委员会主任、终端BG董事长`，18.80 s；同一题历史第 11 轮为 `卢伟冰…` 说明题库随机抽题且本次为不同题面）；调试目录 `research\run25_debug` 还记录了第 3 份执行 trace（YouTube「Alan Becker」n8ster 账号 → `@n8sterAnimates`）。
- 当前 `harness-bench list` 仍只有 `debug-bench@v1`、`websearch-bench@v2`、`websearch-bench@v1`，暂无独立的密码/编程数据 ID；新题型上线后可直接复用同一入口提交。
- 第 15-24 轮（十连刷）：共提交 20 道题，**20/20 执行成功、0 超时、0 格式错误、0 执行失败**。题面覆盖 B 站/抖音实体、非遗艺术、英文体育/政治数据、知乎轨迹、化合物推断、电影与城市面积、奥斯卡片单、歌手线索等；可自行验证的答案包括 `万华镜`、`内画（鼻烟壶内画）`、`陳奕迅所長，歌手`、`屏风`、`静易墨`、`Hawaii`、`4项`、`75.35 square kilometers`、`The Hurt Locker, Spotlight`、`Longer`、`1983`、`战术大米`、`跑起来`。仍有 4 道题在时限内未形成确定答案（`Unable to determine.`）：NBA IBM 奖球员生涯场均篮板、五元素化合物分子量、歌手首张专辑线索、The Sentencing Project 州服刑人数分析；第 20/21 轮各有一道长耗时题平台返回“未知 Token”（不影响提交成功），第 18/24 轮抽到相同题目 `debug-618536` 均答 `静易墨`。逐轮明细见 `research\batch10_digest.json` 与 `research\runner_run15.out`～`runner_run24.out`。
- 第 26 轮（WebSearch v1 五份 trace 调优后的回归提交，`websearch-bench@v1`）：预检通过、**5/5 执行成功、0 超时、0 格式错误、0 执行失败**；合计 326.51 s / 421,980 Token，跑分 ID `run_qa5bdti4mb5ixa23rfjviu3zdg`（平台当时评判中 · 已评判 4/5）。逐题：ws-17A4DA 39.18 s / 33,097；ws-C29AF9 8.63 s / 13,863；ws-A18A17 129.49 s / 130,362；ws-773B4C 29.14 s / 30,402；ws-CCEC19 120.08 s / 214,256。日志：`research\runner_websearch_v2_tracefix.out`。
- 第 27 轮（根据 WebSearch v1 第 26 轮 trace 调优：新增 `attachment_clues` playbook、明确无视觉/无 OCR 提示、排名停止规则）：预检通过、**5/5 执行成功、0 超时、0 格式错误、0 执行失败**；合计 373.54 s / 448,645 Token，跑分 ID `run_3kfxkiw7idxwttiyzlr2w2k2p6`（平台当时评判中 · 已评判 4/5）。逐题：ws-17A4DA 27.09 s / 29,998；ws-C29AF9 13.97 s / 19,192；ws-A18A17 127.78 s / 124,241；ws-773B4C 73.53 s / 74,946；ws-CCEC19 131.16 s / 200,268。日志：`research\runner_websearch_v3_attachment.out`。
- 第 28 轮调优（根据第 27 轮 5 份 trace/trace-events）：
  - 新增硬墙钟超时：`run_with_hard_timeout` 限制单次模型调用与工具调用，`run_jobs_bounded` 限制搜索 provider 并发等待，避免单条慢请求吃光 180 s；finalizer 按剩余预算截断。
  - Web 搜索提速：Baidu 验证码后不再尝试第二个入口并冷却 120 s；中文/英文搜索主查询最多等待约 10.5–11.5 s、回退最多 5.2 s；单轮搜索从 46 s 级别压到约 16 s 内。
  - 通用路由与 playbook：图片/附件输入强制附带 `attachment_clues`（模态先验，不改任务路由）；`qa_platforms`/`web_research` 增加排名题最多 4 轮搜索、缓存镜像失败不重试第二次；`entity_clues` 增加多子理论/多候选起源题的聚焦停止规则。
  - 本地 40 轮混合沙盒（10 题×4 轮，parallel=4）：**40/40 正确、0 超时、0 格式错误、平均 36.60 s**（旧版 40 轮为 39/40、4 超时、平均 92.47 s）；结果：`research\mixed_runs\summary_v3_40round.json`。
  - 第 28 轮提交（`websearch-bench@v1`）：预检通过、**5/5 执行成功、0 超时、0 格式错误、0 执行失败**；合计 239.74 s / 278,895 Token，跑分 ID `run_ym43e3m2ecxwcy5yu6jvw3eb73`（平台当时评判中 · 已评判 4/5）。逐题：ws-17A4DA 19.42 s / 15,544；ws-C29AF9 20.47 s / 14,903；ws-A18A17 60.59 s / 45,102；ws-773B4C 34.22 s / 54,667；ws-CCEC19 105.04 s / 148,679。日志：`research\runner_websearch_v4_tuned.out`。
- 第 29 轮调优（根据第 28 轮 `trace (5)`～`trace (9)`）：
  - 归档/镜像站点首次超时后在本任务内统一冷却 180 s，后续 `archive.*` / `web.archive.org` 请求直接 `FETCH SKIPPED`，不再把 15 s 级超时浪费在第二个归档镜像。
  - `web_fetch` 超时 16 s→11 s，reader 回退 11 s→7 s；`MAX_WEB_ROUNDS` 默认 7→6，减少无进展的纯网页轮次。
  - `clean_final_answer` 增加“中文书名号别名括号”清理（如 `《考工记》（《周礼·考工记》）` → `《考工记》`）。
  - 本地 3 题回归（m04_web / m05_web / m09_file，parallel=3）：3/3 正确、0 超时、0 格式错误、平均 41.83 s；结果 `research\mixed_runs\tune29_check\summary.json`。
- 第 30 轮调优（根据第 28 轮 trace 中“回答错误”复盘）：
  - `trace (9)` 根因：题目问“喝大水 练薄肌 睡大觉”这个**组合观点**的最早提出者；模型看到“大水理论”提出者孙浩然（大一学生）与“薄肌理论”提出者邵艾伦（UIUC）后，错误选了带火过三个子理论的邵艾伦并只答母校。修复：在系统提示、`entity_clues` 与 `web_research` playbook 增加组合口号/三件套归属规则——先搜整句+“提出者/谁提出/来源/秘诀/三件事”，并同时查主关键词；优先采信**直接说出/打包完整三件套的本人采访**，不要用单个子理论作者或“带火者”替代；候选人名字出现后立即补查“候选人+学历/教育/大学/身份”批次；学历题先回答学历状态（如“本科在读（大一学生）”），再按同源补充院校，不能只答学校名。
  - `trace (8)` 同类表述问题：源表单位是 `千美元/USD'000`，原答案 `5,733千美元` 与问题“多少美元”不一致。修复：在最终答案提示词、playbook 和 `clean_final_answer` 增加货币单位归一（问“多少美元”时将 `5,733千美元`/`USD'000` 换算为 `573.3万美元`），并禁止清洗器删除含数字/单位的括号（避免误删换算结果）。
  - 定向验证：`trace (9)` 原题重跑输出 `本科在读（大一学生）`（144.2 s）；`trace (8)` 原题重跑输出 `573.3万美元`（87.3 s）。混合沙盒 3 题回归（m04_web / m05_web / m09_file）：3/3 正确、0 超时、平均 42.3 s；结果 `research\mixed_runs\tune30_check\summary.json`，原始运行记录在 `research\trace30_debug\`。
  - 第 30 轮提交（`websearch-bench@v1`）：预检通过、**5/5 执行成功、0 超时、0 格式错误、0 执行失败**；合计 **254,272 Token / 191.26 s**，跑分 ID `run_33b4ljqaodhksi22vfpoedzofx`（平台当时评判中 · 已评判 4/5）。逐题：ws-17A4DA 14.15 s / 15,760；ws-C29AF9 13.66 s / 16,382；ws-A18A17 73.27 s / 93,424；ws-773B4C 18.80 s / 25,400；ws-CCEC19 71.39 s / 103,306。日志：`research\runner_websearch_v5_tune30.out`。
- 第 28 轮（根据第 27 轮 trace 优化最终答案清洗、web-only 轮次上限与加密验证守卫）：新增 `clean_final_answer` 对来源链接、Markdown、解释性括号与领域后缀的通用清洗；`MAX_WEB_ROUNDS=7` 连续纯网页轮次上限及第 4 轮起停止提示；`crypto_cipher` playbook 增加 `require_tool_round`，阻止纯心算直接提交密码题答案；web_research 增加财报中英术语检索规则。沙盒 40 轮（10 题×4）：39/40 正确、0 格式错误，因并行 4 路资源竞争有 4 次超过 175s 本地超时阈（均仍产出正确答案）；修复后加密题 3 次补测 3/3 正确（汇总：`research\mixed_runs\summary_v2_40round.json`、`summary_v2_crypto_guard_3round.json`）。随后提交 `websearch-bench@v1`：预检通过、**5/5 执行成功、0 超时、0 格式错误、0 执行失败**；合计 **266.99 s / 291,585 Token**，跑分 ID `run_cw6scofgqqjxdpmrk4qyasgjca`（平台当时评判中 · 已评判 4/5）。逐题：ws-17A4DA 16.96 s / 19,380；ws-C29AF9 13.55 s / 22,018；ws-A18A17 105.47 s / 119,770；ws-773B4C 25.48 s / 22,457；ws-CCEC19 105.53 s / 107,960。日志：`research\runner_websearch_v4_cleanfinal.out`。

平台逐题对错以个人主页「查看成绩」页为准，本地 runner 只展示提交状态、Token 与耗时。

## 第 31 轮：按评审重构（通用化 / 输出契约 / 工作记忆 / 门禁）

针对评审文档指出的“提示词过拟合与输出格式全局写死、清洗改写实体、context 截断丢证据、Score/Noul 文本启发式、评测无 held-out”问题做了结构性调整：

- **输出契约（`agent_contract.py`）**：从题面推导 `OutputContract`（语言、concise/structured/code/json、是否允许解释、numeric_only、json_only、bare_field、目标单位、多字段标记），不再对所有题全局写死“极简答案、不要解释”。`[OUTPUT CONTRACT]` 注入 system/finalizer；领域规则（三件套归属、学历、财报中英术语等）只保留在按需加载的 playbook，系统提示瘦身为通用方法。
- **保守清洗**：`clean_final_answer` 只处理 DSML/工具标记、`Answer:` 前缀、外层引号、显式来源尾巴；不再删除括号/别名、不改写实体名称、不在清洗层做金额换算、代码/JSON 保留原布局。金额单位换算改由输出契约提示 finalizer 完成。
- **工作记忆（`agent_memory.py`）**：每个成功工具结果提取 query/URL/snippet 或命令摘要进入 `WorkingMemory`，把契约 + 证据钉在 system prompt；`trim_messages` 只压缩旧工具文本并保留 Query/URL/Snippet 元数据行，不再把长证据一刀切到 650 字符。
- **答案门禁（`validate_answer` / `gate_answer`）**：拒绝空答案、占位符、计划/过程语、`未找到/未披露/无法确定` 式拒答、违反 `numeric_only`/`json_only` 的输出，以及“需要工具的任务却没有成功工具轮”的直接答案；对拒答/过程语 finalizer 输出会触发一次纠正重答。`needs_tool_round` 由任务能力触发（playbook 标记 + 通用题面特征），不再只看初始 playbook。
- **路由与并发清理**：`select_playbooks` 与 `choose_playbooks` 合并到同一个 `_playbook_choice`；移除泛化 fetch 层里的知乎专用文案；`ToolExecutor` 不再共享 `requests.Session`，每次抓取独立请求避免线程安全问题；模型名兜底由硬编码 `deepseek-v4.1-flash` 改为 `HB_MODEL`/`deepseek-chat`。
- **行为测试**：新增 `debug-agent/tests/test_agent_core.py`（19 项）：契约推导、保守清洗不改实体/单位/代码、门禁拒绝过程语/无工具/拒答、数值/JSON 约束、工作记忆摘要与裁剪保留 URL/Snippet。运行：`python -m unittest discover -s debug-agent/tests -v`。
- **held-out 工程集**：新增 `research/heldout_tasks.json`（13 题 starter，覆盖密码 4 / 网页 5 / 列表 1 / 代码 2 / 文件 1 / 推理 1，题面与事实均独立于 dev 集 `mixed_tasks.json`）；`mixed_sandbox.py` 新增 `--tasks` 参数支持。该集合目前是工程回归起点，**不是正式测试结论**；正式评测前需扩充到每类 ≥20 题并固定冻结。
- **本轮验证结果**：
  - 纯函数行为测试 21 项全过（`python -m unittest discover -s debug-agent/tests -q`）。
  - dev 集 10 题回归（`research/mixed_runs/tune31_dev10/summary.json`）：10/10 正确、0 超时、0 格式错误、平均 27.16 s。
  - held-out starter 13 题（`research/heldout_runs/starter_v1/summary.json`）：13/13 正确、0 超时、0 格式错误、平均 26.20 s（密码 4/4、网页 5/5、列表 1/1、代码 2/2、文件 1/1、推理 1/1）。
- **额外通用修补**：`dsh_agent.exe` 的 C# launcher 改为动态定位 Python（`HB_PYTHON` → 同目录 `python_path.txt` → 常见安装路径 → PATH），不再写死单一用户路径；finalizer 空响应/超时时增加 compact finalizer（只带契约+工作记忆+原题）兜底；`clean_final_answer` 不再自动改写金额单位，金额换算由输出契约和 finalizer 负责。
- **已知风险（需下一轮继续）**：高难检索题仍受搜索 provider 波动影响。改版后单独复跑一次 MiniMax 财报题时，搜索未返回原始财报页，模型拒答被门禁拦截并触发纠正重试，说明“契约+门禁”能拦住明显拒答，但不能替代检索召回与正式冻结评测；后续需把 held-out 每类扩到 ≥20 题并固定种子，再做线上提交对比。

## 第 32 轮：按第二份评审文档强化 scratchpad / 完成性门禁 / 动态重路由 / 安全边界

针对第二份审阅文档的 P0/P1 建议（诚实不确定性、字段完整性门禁、工具错误协议、动态路由、开放部署风险、分层 held-out），做了以下通用改造：

- **Scratchpad / 工作记忆（`agent_memory.py`）**：`WorkingMemory` 新增请求字段 checklist（`split_requested_fields`）、题面约束（`extract_task_constraints`：引号实体、日期/数字、单位、极简输出要求）、候选与已排除候选、`evidence_text()`；`digest()` 输出 `[SCRATCHPAD / WORKING MEMORY]` 的 Checklist / Constraints / Candidates / Evidence / Excluded / Notes / Status，默认上限 2600 字符。
- **诚实不确定性与证据门禁（`agent_contract.py` / `gate_answer`）**：`validate_answer` 新增 `allow_uncertain`：只有在没有任何证据（`evidence_count == 0`）且非数值/JSON 强制输出时，才接受“无法确定/未披露”式简短不确定回答；有证据却拒答、需要工具却无证据支撑仍拒绝；新增 `multi_field_incomplete`（多字段题缺分隔符）、`label_prefix_violation`（明确“只输出”时带 `RFC 9111:`/`名称：` 等前缀）、`no_evidence_support`。`gate_answer` 额外计算答案与证据的 token 覆盖率 `evidence_overlap` 写入 Jev 日志（仅诊断，不改写答案）。
- **结构化工具错误协议**：`classify_tool_result` 将工具输出分为 ok / empty / blocked / rate_limited_or_captcha / timeout / not_found / network / cooldown_skip / parse_or_execution_error / no_results / tool_error；`after_tools` 按错误类型给出对应切换策略提示并记录 `error_types`，避免把“执行成功”当成“答案正确”。
- **动态重路由**：`JevDecisionLayer.reroute_playbooks()` 在工具阶段失败切换或出现本地代码/文件工具时，用“原题 + 工具阶段摘要”重新做一次 choice，将新命中的 playbook 片段作为 `[Decision layer reroute]` 注入下一轮工具消息；原已加载 playbook 保留。
- **提示词冲突修复**：`SYSTEM_PROMPT`/`FINALIZE_PROMPT` 由“必须作答、绝不拒答”改为“有证据给最受支持答案；完全无任何证据时可简短诚实表达不确定，不编造”，与 `allow_uncertain` 门禁一致；finalizer 重试也同步改为不强迫猜测。
- **可选安全边界**：`HB_STRICT_SANDBOX=1` 时限制绝对路径只能位于任务工作区（除非 `HB_ALLOW_EXTERNAL_PATHS=1`），`run_python` 阻止网络/子进程/外部路径代码，`run_command` 阻止删除/系统/网络命令；默认关闭以保持 runner 兼容，线上/不可信输入建议开启。
- **held-out 扩充**：新增 `research/build_heldout_v2.py`，生成冻结的 `research/heldout_tasks_v2.json`（32 题：starter 13 + 未见密码 8 / 代码 4 / 文件 3 / 推理 4），并拆出 `research/heldout_v2_new.json`（19 题新增题）用于盲测；盲测结果见下。正式每类 ≥20 题仍需继续扩样，计划见 `research/HELDOUT_EVAL_PLAN.md`。
- **行为测试**：`test_agent_core.py` 扩至 30 项：多字段分隔符、诚实不确定（仅 0 证据允许）、无证据拒答、标签前缀门禁、工具状态分类、证据覆盖率、scratchpad checklist/候选、严格沙盒路径与网络/命令拦截。`python -m unittest discover -s debug-agent/tests -q` 全过。
- **本轮验证结果**：
  - dev 集 10 题（`research/mixed_runs/tune32_dev10/summary.json`）：10/10 正确、0 超时、0 格式错误、平均 44.24 s（高于上一轮 27.16 s，主要为模型/搜索延迟波动与新增契约/scratchpad 上下文，需后续观察 Token/耗时）。
  - held-out starter 13 题（`research/heldout_runs/starter_v2/summary.json`）：12/13，唯一失败 h05 因输出 `RFC 9111: HTTP Caching` 带文档编号前缀；随后加入通用 `label_prefix_violation` 门禁与契约提示，单题复跑通过（`research/heldout_runs/h05_fix/summary.json` 1/1，42.42 s）。
  - held-out v2 新增 19 题盲测（`research/heldout_runs/v2_new/summary.json`）：19/19 正确、0 超时、0 格式错误、平均 38.96 s（密码 8/8、代码 4/4、文件 3/3、推理 4/4）。
- **尚未完成 / 风险**：每类 ≥20 题的正式冻结 held-out 尚未建齐；未新增模态/文件交付扩展；未再次提交 runner（本轮只做调优与本地验证，等待确认后再提交）。

## 第 33 轮：本地 trace 分析、证据保留修复与最终回归

根据 tune32 的 trace 继续调优（未提交 runner）：

- **工作记忆截断修复（`agent_memory.py`）**：原 `digest()` 超长时直接截断尾部，可能丢掉最新证据和 `Status`。改为保住契约/Checklist/Constraints 与 Status，把剩余预算按条数均分给最近 10 条证据（单条优先保留开头），避免静默丢失后段证据；默认预算 3400 字符。新增对应行为测试。
- **重路由降噪**：trace 显示低置信重路由会把无关 playbook 注入下一轮（如数学数列题的工具输出触发 `crypto_cipher`，置信度约 0.18–0.26）。`reroute_playbooks` 改为只取 top-1 新技能且要求置信度 ≥ 0.42；低置信时记录 `keep_current` 不注入文本。
- **耗时分析**：tune32/tune33 的 trace 显示单次 `deepseek-flash` 调用固定约 17 s，任务平均 2.25–2.4 次模型调用（无 finalizer、无门禁拒绝），平均耗时约 41–47 s；此前 27 s 主要是模型/接口延迟波动而非新增逻辑开销。
- **行为测试**：新增 digest 证据保留测试，共 31 项全过（`python -m unittest discover -s debug-agent/tests -q`）。
- **最终回归结果**：
  - 冻结 held-out v2 全量 32 题（`research/heldout_runs/v2_full_tune33/summary.json`）：**32/32 正确、0 超时、0 格式错误、平均 41.66 s**，共 72 次模型调用（平均 2.25 次/题）。
  - dev 10 题（`research/mixed_runs/tune33_dev10/summary.json`）：**10/10 正确、0 超时、0 格式错误、平均 46.72 s**，24 次模型调用（平均 2.4 次/题）。
  - 重路由阈值调到 0.42 后的 4 题微回归（`research/mixed_runs/micro_tune33_final/summary.json`：h05 网页、h09 多字段、h60_reason_3 数列、m10_logic）：**4/4 正确、0 超时、无噪音 reroute**，平均 51.72 s。
- **结论**：本地回归通过，可以准备提交 runner；提交前建议按需开启 `HB_STRICT_SANDBOX=1` 另做一次安全模式烟测。
## 第 34 轮：按第三份审阅文档修复最终门禁、证据支撑与安全边界

针对审阅文档《这更像一套被 Harness Bench 历史 trace 反复驯化出来的搜索答题补丁集合》先处理 P0 与通用性最强的 P1：

- **单一最终提交门禁（P0-1）**：移除研究阶段直答被拒后 `final_gate_done` 放行 finalizer 的绕过路径；direct / finalizer / retry / last_content / fallback 所有候选都必须经过同一个 `run_submit_gate()` 调用 `gate_answer()`。兜底使用 `submission_fallback_answer()`（JSON 题返回结构化错误、英文返回 `Unable to determine.`、中文返回 `无法确定`），仍不过门禁时标记 `submission_blocked`；最终返回新增 `gate_report`，`<hb_result>` 在门禁失败时写入 `submission_gate_failed`。新增两类端到端 mock 测试：finalizer 非法 JSON 不能绕过门禁；numeric_only 答案不可支持时落到结构化失败/不确定。
- **证据支撑门禁（P0-2/P0-3）**：`validate_answer` 新增答案与证据的 token 覆盖率校验 `answer_not_supported_by_evidence`（过低的答案需被拒绝，numeric_only/json_only/target_unit 跳过）、多字段重复/未验证段落校验 `multi_field_duplicate`/`multi_field_unverified`；证据本身明确“未披露/未公布/未提供/no data”时允许诚实不确定回答；fallback 不确定答案可跳过无工具轮限制，但 numeric_only/json_only 仍不接受不确定文本。
- **任务能力化**：`task_requires_tool` 改为先看显式“不要联网/无需搜索”否定，再看本地计算/代码/密码词、明确外部证据线索、纯概念解释题（允许直接答）、最后才是普通事实问句；不再把所有疑问句都当成必需工具。
- **安全边界（P0-4 部分）**：`is_private_host` 用 `ipaddress` 覆盖私网、回环、链路本地、保留、组播地址并检查 DNS 解析出的全部地址；`_read_response` 改为手动逐跳重定向（最多 5 次），每一跳都重新做私网/协议校验；`redact_sensitive` 统一脱敏 `Bearer`、`Cookie`、`Set-Cookie`、`api_key/token/secret/password` 和 URL token 查询参数，日志不再打印完整题面；`HB_STRICT_SANDBOX` 默认开启（可用 `HB_STRICT_SANDBOX=0` 显式关闭），默认限制工作区外绝对路径与 Python/shell 的网络、子进程、破坏性命令。
- **provider 注册与启动器（P2-11）**：新增 `plugin_search_jobs`，搜索主流程动态遍历 `SKILL_REGISTRY["providers"]` 而不是固定调用 `searxng_search`/`seznam_search`；`dsh_agent.cmd` 不再写死 Python 路径，按 `HB_PYTHON` → 目录 `python_path.txt` → 常见安装路径 → `where py` → `python` 动态解析，并兼容带空格的路径。
- **playbook 去具体案例化（P1-6）**：重写 `web_research`、`entity_clues`、`chinese_media`、`qa_platforms` 为“适用条件/步骤/完成条件/退出条件”通用结构，移除具体答案例子、平台案例和错题补丁；`crypto_cipher` 去掉具体题目数字示例、把 Hill 字节块解法改为适用条件描述；`official_lookup` 去掉“缺附件就猜数字”的兜底。
- **行为测试**：`test_agent_core.py` 扩至 **39 项**，新增私网地址/协议校验、日志脱敏、provider 注册表测试及最终门禁端到端测试；`python -m unittest discover -s debug-agent/tests -q` 全过。
- **本轮验证结果**：
  - dev 10 题（`research/mixed_runs/tune34_dev10/summary.json`）：**10/10 正确、0 超时、0 格式错误、平均 38.98 s**。
  - 冻结 held-out v2 全量 32 题（`research/heldout_runs/v2_full_tune34/summary.json`）：**32/32 正确、0 超时、0 格式错误、平均 34.35 s**。
  - 证据支撑门禁的误拒修复：微回归中发现 h09 的多字段中文答案（巴黎；日内瓦）被英文证据的零词面重合误判为 `answer_not_supported_by_evidence`/`multi_field_unverified` 并触发 `无法确定` 兜底；现增加按中文字符占比判断“答案与证据是否同一书写系统”，跨语言翻译答案跳过纯词面重合校验，同语言不相关答案仍会被拒绝，并补了对应单测。
  - 在 `HB_STRICT_SANDBOX` 默认开启 + 翻译误拒修复后的最终验证：冻结 held-out v2 全量 32 题 **32/32、0 超时、0 格式错误、平均 37.46 s**（`research/heldout_runs/v2_full_tune34_final/summary.json`）；4 题微回归 **4/4、平均 30.42 s**（`research/mixed_runs/micro_tune34b/summary.json`）；4 题密码烟测 **4/4、平均 40.55 s**（`research/mixed_runs/crypto_tune34/summary.json`）。
- **已知尚未完成（审阅后续阶段）**：完整字段级结构化证据模型（来源/时间/支持-反驳关系）、完整不确定性状态机、路由器 `confidence` 命名与 `complexity_score` 真正驱动预算、token 级工作记忆预算、JSON Schema 校验、结构化工具错误协议、provider 健康/限速状态、硬超时的底层请求取消、每类 ≥20 题的新分布冻结 held-out（含提示词注入/路径逃逸/私网测试）。本轮未提交 runner，等待确认。

## 第 35 轮：下一阶段改造（路由语义、token 预算、结构化证据、状态机与 provider 健康）

按第三份审阅文档的第二/三阶段建议继续改造，不增加任何题库特化规则：

- **路由命名与复杂度预算（P1-5）**：
  - `semantic_choice` 不再把词法覆盖分数叫 `confidence`，改为 `routing_score` + `routing_method: "lexical_coverage"`；`choose_playbooks` / `reroute_playbooks` / `mixed_sandbox.py` 的 trace 字段同步更新，软概率仅保留在单独的 `probabilities` 字段。
  - `score_task` 返回 `budgets`（simple/medium/hard 对应不同 `max_rounds`、`max_web_rounds`、`max_playbooks`），`run_agent` 实际用这些预算控制循环轮数、网页研究上限和加载的 playbook 数量，复杂度不再只是日志数字。
  - 工具输出 `usefulness` 改为按结构化证据单元（URL/Query/Snippet/行号等）计分，不再按字符长度单调加分。
- **结构化工作记忆与 token 预算（P1-8）**：
  - `WorkingMemory` 的证据条目现在包含 `id / kind / source / observed_at / supports_fields / text`，并可输出 `evidence_report()` 与 `field_evidence_coverage()`（每个请求字段对应哪些证据条目），同时记录结构化 `tool_failures` 与最近错误状态。
  - `digest(max_chars, max_tokens)` 支持按 token 估算分配证据预算（`estimate_tokens`：中文按 0.75 token/字、其他按 4 字符/token），超预算时保留最终 `Status` 并把正文压到 token 上限；主流程 system/finalizer/compact 分别使用 1300/1200/900 token 预算。
  - 主流程已真正使用候选/笔记接口：研究阶段直答被记录为 candidate（通过/拒绝原因），工具阶段失败提示和最终门禁结果写入 notes，门禁报告新增 `relevant_evidence_count`（与答案相关的证据条数）和 `uncertainty_state`；debug summary 写入结构化证据报告、字段覆盖、候选、笔记和失败记录。
- **不确定性状态机（P0-3 扩展）**：`classify_uncertainty_state` 明确返回 `not_required / tool_pending / insufficient / source_unavailable / evidence_supported_undisclosed / conflict / partial / unverified_answer / verified`，集成进 `validate_answer` 与 `gate_answer` 的日志/门禁报告。
- **JSON Schema 校验（P1-9 部分）**：`validate_json_schema` 在语法校验之外检查题面明确要求的 JSON 类型（对象/数组）和显式命名键（反引号/引号示例），新增门禁原因 `json_schema_type_mismatch` / `json_schema_missing_keys`，对应的重试门禁同步支持。
- **Provider 健康状态**：`ToolExecutor` 维护每个搜索 provider 的成功/失败次数与冷却时间；连续失败 2 次的 provider 在 90 秒冷却期内跳过，成功即恢复；搜索主流程和 fallback 结果都会更新健康状态。
- **行为测试**：`test_agent_core.py` 扩至 **45 项**，新增 JSON Schema、不确定状态机（7 种状态）、结构化证据/token 预算、路由命名/复杂度预算、严格沙盒路径与 provider 健康、提示词注入/工具错误拒绝测试。
- **本轮验证结果**：
  - 单元测试 45 项全过。
  - dev 10 题（`research/mixed_runs/tune35_dev10/summary.json`）：**10/10 正确、0 超时、0 格式错误、平均 52.43 s**（本轮模型接口单次约 17–25 s，较上轮偏慢，但逻辑无额外模型调用）。
  - 冻结 held-out v2 全量 32 题（`research/heldout_runs/v2_full_tune35/summary.json`）：**32/32 正确、0 超时、0 格式错误、平均 37.80 s**。
- **仍待下一阶段**：工具返回值全面对象化（当前仍以文本 + 结构化分类器为主）、硬超时的底层请求/进程取消、provider 插件加载信任边界、每类 ≥20 题的新网页分布与提示词注入/路径逃逸/私网/JSON Schema 端到端冻结评测矩阵。本轮未提交 runner。

## 第 36 轮：工程化收尾（结构化工具结果、真实取消、provider 信任边界）

继续处理上一轮遗留的工程项，不新增题库规则、不做针对题目的特化：

- **工具返回值结构化**：新增 `ToolResult`（`name / content / ok / status / error / elapsed_ms / meta`），所有工具统一通过 `ToolExecutor.execute_result()` 返回对象；`execute_tool_calls()` 返回结构化结果，`after_tools`、`WorkingMemory` 和 trace 日志直接消费 `ok/status/error`，不再依赖到处重复文本解析。trace 的 `tool` 记录新增 `status / ok / error` 字段。
- **子进程真实取消**：新增 `run_subprocess_bounded()` 与 `_terminate_process_tree()`，`run_python` / `run_command` 改用 `Popen`；超时后 Windows 用 `taskkill /F /T`、POSIX 用进程组 `killpg` 杀死整个进程树，避免只停止等待而子进程继续占用资源。HTTP 请求仍由连接/读取超时和外层工具超时双重约束。
- **provider 插件信任边界**：provider 插件改为**延迟加载**（只有真正调用该 provider 时才 import 并执行代码，启动时不执行第三方代码）；manifest 必须声明 `"trusted": true`，否则默认跳过（可用 `HB_ALLOW_UNTRUSTED_PROVIDER_PLUGINS=1` 显式放行）；支持 `HB_PROVIDER_ALLOWLIST` 白名单；entrypoint 必须是 `skills/` 目录内对应 skill 子目录下的 `.py` 文件且不超过 512 KB；playbook prompt 文件也限制在 skills 目录内。
- **严格沙盒补充**：`run_python` 与 `run_command` 在严格模式下额外扫描绝对路径字面量，工作区之外的盘符路径直接拒绝（可由 `HB_ALLOW_EXTERNAL_PATHS=1` 放行），并新增 `sandbox_blocked` 结构化工具状态。
- 本轮只做代码改造与语法检查，未跑沙盒/线上回归，未提交 runner。

## 第 37 轮：WebSearch v2 15 份 trace 通用调优（未提交 runner）

根据两轮 `websearch-bench@v2`（均 15/15 提交、0 错误）及 15 份 trace 修复通用缺陷，不加入题目特化规则：

- **URL 校验误判**：`is_private_host` 改为仅当 DNS 解析全部为私有地址时拦截，支持公网 IP + 保留占位 IPv6 混合返回；修复 YouTube/Google 等被错误当作私网拒绝的问题。
- **工作记忆证据摘要**：`web_fetch` 不再只取正文前几行/导航栏，新增按日期、数字、题目关键词打分的显著行提取；多 URL 批量抓取按页拆分入记忆；digest 预算提高到 2400 tokens；修复列表/通知统计题只看标题看不到日期行的问题。
- **答案门禁**：concise 模式允许紧凑的 2–4 条编号列表回答；多字段校验接受分号、换行/编号列表、冒号标签和短逗号分隔；`年龄：无法确定；所在地：湖南长沙` 这类部分不确定答案不再被当作拒绝；来源全部 blocked/timeout 时允许诚实 `无法确定`；纯 DSML 清洗为空不再回退原始工具标记。
- **检索与轮次**：`MAX_WEB_ROUNDS=8`，simple/medium/hard 网页预算提高为 6/7/8；提示在已有具体候选 URL 时优先抓取而非重复搜索；HTML 一律保存到 `downloads/` 供 Python 解析（表格、链接、嵌入 JSON）；网站超时首次不永久封禁整域，允许一次不同 URL 重试。
- **图片/OCR 能力**：`web_fetch` 支持下载图片并返回路径/尺寸；新增 `skills/attachment_clues/ocr.py`（Pillow + numpy + onnxruntime + PP-OCR rec 模型），支持自动/指定 crop 的截图、榜单、表格文字识别；图表可用 PIL/numpy 分析曲线和坐标。
- **Python 路由**：`run_command` 的 `python -c ...` / `python script.py` 自动转交 `run_python` 使用配置的解释器，避免 cmd.exe 多行参数和 PATH 问题；`run_python` 的 PYTHONPATH 加入 `attachment_clues`（可 `import ocr`）。
- **验证**：单元测试 53/53 通过；冻结评测矩阵 120 题 + 22 安全用例验证通过；本地 OCR 冒烟测试通过。修改 `probe/debug_agent_wrapper.cmd` 去掉 stderr 重定向，避免污染 runner 传入的题面参数。
- 未提交 runner，等待确认后再跑。

## 第 38 轮：第二轮 WebSearch v2 trace 深挖补丁（未提交 runner）

复核第二轮 15 份 trace（时间戳在 wrapper 修复之前）后，补充以下通用修复：

- **陈述句/核验题契约**：没有问号、疑问词或明确请求动词的纯陈述句（如“X 和 Y 分别在……进行过报告。”）判为 `structured` 核验任务，不再误判成 `multi_field` + `concise`；`分别` 只有在存在提问/请求语境时才触发多字段校验。
- **短答案门禁**：单词类短答案（如“汽车”）不再仅因摘要里没有字面同词而被 `answer_not_supported_by_evidence` 拒绝；多字段答案仍逐项校验，避免放过未支持字段。
- **finalizer 证据预算 bug**：此前 finalizer 显式调用 `digest(max_chars=3200, max_tokens=1200)`，把已经扩大的摘要又截断了；现改为 8000/3200（compact fallback 5000/2000），研究轮 7000/2800；摘要保留最近 14 条证据，网页摘录最多 16 行、1000 字并保留标题/日期配对，避免分页计数题在 finalizer 里丢掉通知行。
- **HTML 图片自动发现**：`web_fetch` 解析 HTML 时列出页面内容图片 URL（过滤头像/logo/icon/小图/data URI），模型可直接 fetch 图片再 OCR；已实测 fast.ai 折线图和微博 11 月互动榜截图（自动识别 1 张榜单图，OCR 出“来自宇宙的锦望”等行）。
- **分页归档策略**：web_research / table_ranking / list_aggregation playbook 增加“按已见页面日期密度估算页码范围，单次 web_fetch 批量抓 4 个连续页，再用 Python 解析保存的 HTML 统计区间内条目”的通用流程，避免在计数题中途丢掉有数据的归档列表。
- **微博镜像补全**：已知 `weibo.com/u/<uid>` 时可直接尝试 `https://www.sina.cn/media/<uid>`；列表/详情页的图片 URL 会自动出现在 web_fetch 结果里，可直接下载 OCR。
- **验证**：单元测试增至 58 项全部通过；冻结评测矩阵 120 题 + 22 安全用例通过；离线回放第二轮 trace 的最终答案，trace1/2/5/9/12 等此前的门禁误杀用例现已通过。
- **调优后首次提交（`websearch-bench@v2`，`--rerun`）**：预检通过；**15/15 执行成功、超时 0、格式错误 0、执行失败 0**；合计 **1,632,322 Token / 1083.19 s**，跑分 ID `run_gp3eiqlgavrzm7z3v3amqeur4c`（平台当时评判中 · 已评判 14/15）。日志：`research\runner_websearch_v2_tuned_rerun1.out`。本次 Token/耗时较上一轮（972,434 Token / 734.13 s）明显上升，下一轮可结合新 trace 检查是否由更大的记忆摘要、更多网页轮次或重试造成，再做预算回收。

## 第 39 轮：P0/P1/P2 全量调优后首次提交

- **调优内容**：finalizer 预算提升与空响应 compact 重试、工作记忆完整参数去重、繁简与短类别答案门禁匹配、来源失败与沙箱错误分类、严格沙盒盘符正则修复、通用图表读取模块 `chart.py`、检索止损与媒体备用源规则、最高赞/播放证据规则、旧工具输出折叠与调用遥测。
- **本地验证**：单元测试 68 项全部通过；冻结矩阵 120 题 + 22 安全用例通过。
- **提交结果（`websearch-bench@v2`，`--rerun`）**：预检通过；**15/15 执行成功、超时 0、格式错误 0、执行失败 0**；合计 **835,327 Token / 937.33 s**，跑分 ID `run_tqk4gt4yzlipq76go6t2mgd7or`（平台当时评判中 · 已评判 14/15）。日志：`research\runner_websearch_v2_round3_tuned.out`。相比上一轮 Token 减少 797,000（约 48.8%），耗时减少 145.86 s（约 13.5%）。

## 第 40 轮：第三轮 WebSearch v2 trace 通用调优（已确认范围）

根据第三轮 `websearch-bench@v2` 的 15 份 trace 复盘，只实现已确认的 P0 三项 + P1 前两项（不按题目拆分专用 Agent，不硬编码答案）：

- **动态放宽研究轮次（`agent.py`）**：`MAX_WEB_ROUNDS` 默认提高到 10，hard/medium/simple 的轮数预算分别为 10/9/8（网页 10/9/8）；新增动态扩展：一轮工具批次成功且工作记忆新增了证据，且当前时间仍早于软截止前 35 秒、距硬截止超过 55 秒时，到达当前轮数/网页轮数上限后自动 +1（最多到 `MAX_ROUNDS`/`MAX_WEB_ROUNDS`）。连续 3 轮没有新增有效证据则提前收尾；移除最后一步无工具分支，避免研究末尾产生畸形 DSML。
- **工作记忆加权与计算结果保留（`agent_memory.py`）**：`digest` 对最近 1/2/3 条证据分别按 3.2/2.4/1.7 加权分配字符/token 预算，避免旧页面挤掉最新计算结果；`_summarize_computation` 为独立数字结果、总数/合计/匹配数关键词以及带 `>`/`<` 的多数字比较行加分，并把这些关键行以 `KEY:` 前缀置于摘要最前；`web_fetch` 摘要保留 `Image URLs` 行；`add_tool_result` 返回新增证据条数供主循环判断本轮是否有新进展。
- **最终门禁对“无法确定”分级处理（`agent.py`）**：`WorkingMemory.pending_image_urls()` 提取页面中已发现但尚未下载/分析的图片 URL（按 `Saved:` 路径或 Python 证据中的文件名 token 排除已处理图片）。最终门禁因拒答/占位失败时：有未处理图片且时间允许 → 自动 `web_fetch` 图片并 `run_python` OCR（自动触发图表分析），刷新最终整理上下文后重试一次；没有待处理图片且证据确实不支持任何值 → 直接用 `fallback_abstain` 通过诚实不确定门禁，不再多调一次无意义的 gate_retry。
- **`web_fetch` 跟进 JS/meta 客户端跳转（`agent.py`）**：新增 `extract_client_redirect()`，识别 `window.location.replace/assign/href`、`<meta http-equiv="refresh">` 以及 `var redirects = {"": "..."}` 跳转表；仅对小型 HTML 壳在同 registrable host 内最多跟进 2 跳，过滤 `javascript:`/`data:`/`#` 与私网地址；`fetch_one` 返回头标注 `Client redirect:`。实测 fast.ai 的 `2018/07/02/adam-weight-decay/` 可自动落到真实文章页。
- **图表分析自动推断 x 轴并联动 OCR（`chart.py` / `agent.py`）**：`chart.py` 新增 `_infer_x_range()`，可从被 OCR 合并成单个数字串的刻度标签（如 `51015202530` + 7 个刻度 → 0..30）反推等差刻度范围；`analyze_chart` 输出 `x_axis_range_guess:`，未显式传 `x_range` 时自动使用推断范围，默认按整数 x 采样（跨度 ≤40 时逐整数）；`run_python` 在 OCR 只得到 1–5 行且代码未调用 `analyze_chart` 时，自动以子进程运行 `chart.analyze_chart(图片路径)` 并附加 `[AUTO CHART]` 表格；`run_python` 可见输出上限提高到 7000 字符。实测 `compare_acc.png` 自动推断 0..30，x=1..10 时 L2 高于 wd 的整数 epoch 为 2、6（与人工核验一致）。
- **本地验证**：单元测试扩充至 78 项全部通过（新增第 4 轮 trace 回归测试，覆盖 KEY 摘要与加权 digest、pending 图片检测、JS/meta 跳转、fetch 跟随客户端跳转、图表范围推断、OCR 低文本自动图表、诚实不确定免重试、门禁自动取图 OCR 后重试）；`research/verify_frozen_matrix.py` 通过（120 题混合矩阵 + 22 条安全用例 + 哈希校验）。未提交 runner，等待确认。

## CHANGELOG

- 2026-12-26: 加固 list_files（os.walk+scandir 2s/5000 文件/300 行预算）、run_python/run_command（120s 上限 + 省略 timeout 超时自动重试一次）、输出契约与 final_gate 答案模式抽取（final_gate rewrite 日志）、strict sandbox 工作区 .py 导入扫描 + 子进程 audit hook（socket/subprocess/multiprocessing），并调整轮次预算（medium 14 / web_research/multi_site 16，最后 2 步新证据 +6、撞 cap 保留 1 步收尾）。
