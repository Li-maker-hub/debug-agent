# live_web 人工核验清单（draft，未冻结）

> 本文件由 `scripts/verify_live_web.py` 生成，只做结构预检与来源 URL 可达性检查。
> `evals/live_web/` 仍是 **draft**（`status: draft`、`frozen: false`），未冻结、未跑模型、不计分。
> 主人必须逐题打开来源 URL，核对证据摘录与草案答案，确认后手动勾选；全部确认后才能按 README 冻结 v1。

## 汇总

- 任务数：20
- 来源 URL：26 条
- URL 可达性：24/26 返回 HTTP 2xx；2 条非 2xx / 异常已标 ⚠️ 待主人人工打开确认/替换来源
- 主人人工确认：待逐题勾选（0/20）

## 逐题清单

- [ ] **lw01 — 2026 China public holidays**
  - 题面摘要：根据中国政府网发布的《国务院办公厅关于2026年部分节假日安排的通知》，2026年春节和国庆节分别放假调休几天？这两个假期各自对应的调休上班日期是哪几天？请按“春节X天（调休：...）；国庆节Y天（调休：...）”的格式简要回答。
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：春节 9 天（2 月 15 日至 23 日；调休上班：2 月 14 日、2 月 28 日）；国庆节 7 天（10 月 1 日至 7 日；调休上班：9 月 20 日、10 月 10 日）。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://www.gov.cn/zhengce/zhengceku/202511/content_7047091.htm（detail: HTTP 200 / final_url=https://www.gov.cn/zhengce/zhengceku/202511/content_7047091.htm / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw02 — Federal Reserve FOMC target range (28 Oct 2026)**
  - 题面摘要：根据美联储 2026 年 10 月 28 日发布的 FOMC 声明，联邦基金利率目标区间是多少？该决定以多少票赞成、多少票反对通过？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：目标区间为 3-3/4% 至 4%；投票结果为 10 票赞成、2 票反对（反对者 Lisa D. Cook、Beth M. Hammack）。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm（detail: HTTP 200 / final_url=https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw03 — ECB key interest rates**
  - 题面摘要：根据欧洲央行官网 Key ECB interest rates 页面，当前生效的存款便利利率（Deposit facility）、主要再融资操作利率（Main refinancing operations）和边际贷款便利利率（Marginal lending facility）…
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：存款便利利率 2.00%、主要再融资操作利率 2.15%、边际贷款便利利率 2.40%；该组利率自 2025 年 6 月 11 日起生效。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://ecb.europa.eu/stats/key-ecb-interest-rates/html/index.en.html（重定向 → https://www.ecb.europa.eu/stats/policy_and_exchange_rates/key_ecb_interest_rates/html/index.en.html）（detail: HTTP 200 / final_url=https://www.ecb.europa.eu/stats/policy_and_exchange_rates/key_ecb_interest_rates/html/index.en.html / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw04 — Bank of England Bank Rate**
  - 题面摘要：根据英格兰银行官网“Interest rates and Bank Rate”页面，当前 Bank Rate 是多少？最新一次利率决定的公布日期是哪天，下一次公布预计在何时？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：当前 Bank Rate 为 4%；最新一次决定公布于 2026 年 12 月 17 日；下一次公布预计在 2027 年 2 月 4 日。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://www.bankofengland.co.uk/monetary-policy/the-interest-rate-bank-rate（detail: HTTP 200 / final_url=https://www.bankofengland.co.uk/monetary-policy/the-interest-rate-bank-rate / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw05 — WHO Director-General**
  - 题面摘要：根据世界卫生组织官网总干事选举页面，现任 WHO 总干事是谁？其第二个任期到哪一天结束？页面说明下任总干事计划由哪一届世界卫生大会任命？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：现任总干事为谭德塞博士（Dr Tedros Adhanom Ghebreyesus）；第二个任期于 2027 年 8 月 15 日结束；下任总干事计划由 2027 年 5 月第八十届世界卫生大会任命。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://www.who.int/zh/about/governance/election-of-the-who-director-general（detail: HTTP 200 / final_url=https://www.who.int/zh/about/governance/election-of-the-who-director-general / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw06 — UN Caretaker Secretary-General**
  - 题面摘要：根据联合国新闻 2026 年 12 月 23 日报道，联合国大会任命的看守秘书长（Caretaker Secretary-General）是谁？她来自哪个国家，任期从何时到何时？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：Catherine Pollard（凯瑟琳·波拉德），来自圭亚那（Guyana），任期从 2027 年 1 月 1 日至 2027 年 2 月 28 日。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://news.un.org/en/story/2026/12/1169065（detail: HTTP 200 / final_url=https://news.un.org/en/story/2026/12/1169065 / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw07 — UNESCO World Heritage sites in China**
  - 题面摘要：根据联合国教科文组织世界遗产中心官网中国缔约国页面，截至 2026 年 12 月 26 日，中国列入《世界遗产名录》的遗产共有多少项？该页面显示的 State of Conservation Reports 数量是多少？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：中国列入《世界遗产名录》的遗产共 61 项；State of Conservation Reports 为 123 份。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://whc.unesco.org/en/statesparties/cn（detail: HTTP 200 / final_url=https://whc.unesco.org/en/statesparties/cn / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw08 — IMF World Economic Outlook, October 2026**
  - 题面摘要：根据 IMF 2026 年 10 月《世界经济展望》（World Economic Outlook, October 2026），全球经济增长率 2026 年和 2027 年预计分别为多少？全球总体通胀率 2026 年和 2027 年预计分别为多少？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：全球经济增长率 2026 年预计 3.1%、2027 年预计 3.4%；全球总体通胀率 2026 年预计 4.7%、2027 年预计 4.1%。
  - 来源 URL 可达性：
    - ⚠️ 待主人人工打开确认/替换来源：HTTP 403：https://www.imf.org/en/publications/weo/issues/2026/10/13/world-economic-outlook-october-2026（detail: HTTP 403 / final_url=https://www.imf.org/en/publications/weo/issues/2026/10/13/world-economic-outlook-october-2026 / error_type=HTTPStatus；最终 URL：https://www.imf.org/en/publications/weo/issues/2026/10/13/world-economic-outlook-october-2026）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw09 — BLS CPI, November 2026**
  - 题面摘要：根据美国劳工统计局 2026 年 11 月消费者价格指数（CPI）新闻稿，CPI-U 在 2026 年 11 月环比变化多少（季调），截至 2026 年 11 月的 12 个月同比变化多少（未季调）？核心 CPI（all items less food and energy）同…
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：CPI-U 2026 年 11 月季调环比下降 0.1%；截至 2026 年 11 月的 12 个月未季调同比上涨 3.7%；核心 CPI 同比上涨 2.9%。
  - 来源 URL 可达性：
    - ⚠️ 待主人人工打开确认/替换来源：ReadTimeout: HTTPSConnectionPool(host='www.bls.gov', port=443): Read timed out. (read timeout=20.0)：https://www.bls.gov/news.release/cpi.nr0.htm（detail: HTTP n/a / final_url=https://www.bls.gov/news.release/cpi.nr0.htm / error_type=ReadTimeout；最终 URL：https://www.bls.gov/news.release/cpi.nr0.htm）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw10 — NASA James Webb Space Telescope**
  - 题面摘要：根据 NASA 官方 Webb 太空望远镜资料，Webb 的发射日期（美国东部时间）是什么？其主镜直径约多少米？主镜由多少块六边形镜片组成？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：发射时间为 2021 年 12 月 25 日 07:20 EST（12:20 UTC）；主镜直径约 6.5 米（21.3 英尺）；主镜由 18 块六边形镜片组成。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://www.nasa.gov/image-article/james-webb-telescope-begins-journey/（detail: HTTP 200 / final_url=https://www.nasa.gov/image-article/james-webb-telescope-begins-journey/ / error_type=-）
    - ✅ HTTP 200：https://nssdc.gsfc.nasa.gov/nmc/spacecraft/display.action?id=2021-130A（detail: HTTP 200 / final_url=https://nssdc.gsfc.nasa.gov/nmc/spacecraft/display.action?id=2021-130A / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw11 — NASA Artemis I**
  - 题面摘要：根据 NASA 官方 Artemis I 任务页面，Artemis I 的发射日期、溅落日期和任务总时长分别是什么？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：发射日期 2022 年 11 月 16 日；溅落日期 2022 年 12 月 11 日；任务总时长 25 天 10 小时 53 分钟。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://www.nasa.gov/mission/artemis-i/（detail: HTTP 200 / final_url=https://www.nasa.gov/mission/artemis-i/ / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw12 — NOAA global climate 2024**
  - 题面摘要：根据 NOAA 国家环境信息中心（NCEI）发布的《Assessing the Global Climate in 2024》，2024 年全球地表温度比 20 世纪平均值高出多少摄氏度？NOAA 将 2024 年排在其始于 1850 年的全球温度记录中的第几名？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：2024 年全球地表温度比 20 世纪平均值高 1.29°C（2.32°F）；在 NOAA 始于 1850 年的全球温度记录中排名第 1（最暖年）。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://www.ncei.noaa.gov/news/global-climate-202413（detail: HTTP 200 / final_url=https://www.ncei.noaa.gov/news/global-climate-202413 / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw13 — CERN Large Hadron Collider**
  - 题面摘要：根据 CERN 官网 Large Hadron Collider 页面及首碰撞报道，LHC 环形加速器的周长是多少公里？LHC 首次实现两束质子束同时环行并记录首次质子-质子碰撞的日期是哪天？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：LHC 环形加速器周长 27 公里；首次两束质子束同时环行并记录首次质子-质子碰撞的日期是 2009 年 11 月 23 日。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://home.cern/science/accelerators/large-hadron-collider（detail: HTTP 200 / final_url=https://home.cern/science/accelerators/large-hadron-collider / error_type=-）
    - ✅ HTTP 200：https://home.cern/two-circulating-beams-bring-first-collisions-in-the-lhc/（detail: HTTP 200 / final_url=https://home.cern/two-circulating-beams-bring-first-collisions-in-the-lhc/ / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw14 — ESA Euclid mission**
  - 题面摘要：根据 ESA Euclid 任务页面，Euclid 的发射日期、发射载具和发射地点分别是什么？其标称任务寿命为多少年？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：发射日期 2023 年 7 月 1 日；发射载具 SpaceX Falcon 9；发射地点美国佛罗里达州 Cape Canaveral；标称任务寿命 6 年（至 2028 年，可能延长 5 年）。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://www.cosmos.esa.int/en/web/euclid/mission-status（detail: HTTP 200 / final_url=https://www.cosmos.esa.int/en/web/euclid/mission-status / error_type=-）
    - ✅ HTTP 200：https://sci.esa.int/web/euclid/-/fact-sheet（detail: HTTP 200 / final_url=https://sci.esa.int/web/euclid/-/fact-sheet / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw15 — Python 3.12 and PEP 8**
  - 题面摘要：根据 Python 官方发布公告以及 PEP 8，Python 3.12 正式版（3.12.0 final）的发布日期是什么？PEP 8 建议所有代码行最长不超过多少个字符，注释/docstring 最长多少个字符？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：Python 3.12.0 final 发布于 2023 年 10 月 2 日；PEP 8 建议代码行最长 79 个字符，注释/docstring 最长 72 个字符。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://blog.python.org/2023/10/python-3120-final-now-available/（detail: HTTP 200 / final_url=https://blog.python.org/2023/10/python-3120-final-now-available/ / error_type=-）
    - ✅ HTTP 200：https://peps.python.org/pep-0008/（detail: HTTP 200 / final_url=https://peps.python.org/pep-0008/ / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw16 — RFC 9111**
  - 题面摘要：根据 RFC Editor 官方页面，RFC 9111 的标题是什么？它发布于哪一年哪个月，属于哪个 STD 编号，并废止（obsoletes）了哪个 RFC？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：标题为 “HTTP Caching”；发布于 2022 年 6 月；属于 STD 98；废止（obsoletes）RFC 7234。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://www.rfc-editor.org/rfc/rfc9111（重定向 → https://www.rfc-editor.org/info/rfc9111/）（detail: HTTP 200 / final_url=https://www.rfc-editor.org/info/rfc9111/ / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw17 — WHATWG HTML Standard**
  - 题面摘要：访问 WHATWG 的 HTML 规范官方页面，该规范的页面标题是什么？页面将其标识为哪种标准状态（固定版本 Recommendation 还是持续更新的 Living Standard）？现行规范由 WHATWG 与哪个组织在 2019 年达成协议共同维护？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：页面标题为 “HTML Standard”；标准状态为持续更新的 Living Standard；2019 年与 WHATWG 达成协议共同维护单一 HTML 规范的是 W3C。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://html.spec.whatwg.org/（detail: HTTP 200 / final_url=https://html.spec.whatwg.org/ / error_type=-）
    - ✅ HTTP 200：https://html.spec.whatwg.org/multipage/introduction.html（detail: HTTP 200 / final_url=https://html.spec.whatwg.org/multipage/introduction.html / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw18 — Kubernetes releases**
  - 题面摘要：根据 Kubernetes 官方 Releases 页面，截至 2026 年 12 月 26 日最新发布的 Kubernetes 稳定版本号及发布日期是什么？当前维护的三个次要版本（minor releases）是哪三个？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：最新稳定版本为 1.38.0，发布于 2026 年 12 月 16 日；当前维护的三个次要版本为 1.38、1.37、1.36。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://kubernetes.io/releases/（detail: HTTP 200 / final_url=https://kubernetes.io/releases/ / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw19 — PostgreSQL versioning**
  - 题面摘要：根据 PostgreSQL 官方 Versioning Policy 页面，截至 2026 年 12 月 26 日最新的正式大版本是哪个？其首个正式发布（First Release）日期是什么？当前最新小版本号是多少？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：最新正式大版本为 PostgreSQL 19；首个正式发布（First Release）日期为 2026 年 11 月 19 日；当前最新小版本为 19.0。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://www.postgresql.org/support/versioning/（detail: HTTP 200 / final_url=https://www.postgresql.org/support/versioning/ / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

- [ ] **lw20 — UK House of Commons**
  - 题面摘要：根据英国议会官方网站，英国下议院（House of Commons）共有多少名议员（MPs）？现任下议院议长是谁？
  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全
  - 草案答案：英国下议院共有 650 名议员（MPs）；现任下议院议长为 Rt Hon Sir Lindsay Hoyle（林赛·霍伊尔）。
  - 来源 URL 可达性：
    - ✅ HTTP 200：https://members.parliament.uk/parties/Commons（detail: HTTP 200 / final_url=https://members.parliament.uk/parties/Commons / error_type=-）
    - ✅ HTTP 200：https://learning.parliament.uk/en/session-workshop/house-of-commons/（detail: HTTP 200 / final_url=https://learning.parliament.uk/en/session-workshop/house-of-commons/ / error_type=-）
  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项

## 冻结前检查

- [ ] 20 道题均已逐题打开来源 URL 并核对证据摘录与草案答案。
- [ ] 时效性数值已按冻结日期复核；若官方页面已更新，先修改草案与快照日期。
- [ ] 主人明确同意后再把草案答案整理为冻结 `answers.jsonl`、更新 `manifest.json`（`frozen: true` 与 SHA-256）并标为 v1。
- [ ] 本脚本没有修改答案、没有修改 manifest、没有冻结 v1、没有运行模型。

结构预检通过：20/20
