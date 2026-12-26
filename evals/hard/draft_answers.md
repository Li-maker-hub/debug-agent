# hard-v1 draft answers & derivations

> 草稿依据：每题给出可复算答案、推导与来源文件/URL；冻结后不再修改。

## h_w01 (web)

- Answer: `14.69` (grader=numeric, tolerance=0.01)

- Derivation / source: 北岬原始 12.5,18.4,21.0；勘误 18.4→14.4；和=47.9；×0.92=44.068；平均=14.6893→14.69。来源：north_log.html、notices.html、north_calib.html。

## h_w02 (web)

- Answer: `78900` (grader=numeric, tolerance=0.01)

- Derivation / source: 二期 base 42000+18500+9800=70300；+CO-3 8600=78900；不含暂列金6000；CO-4属一期、CO-5作废。

## h_w03 (web)

- Answer: `1984 ACC-0731` (grader=exact, tolerance=None)

- Derivation / source: ACC-0512 实际入库 1991（剔除）；ACC-0731 1984 D；ACC-0719 1985 D；最早为 ACC-0731。来源：prov_a/prov_b/notes。

## h_w04 (web)

- Answer: `10:48` (grader=exact, tolerance=None)

- Derivation / source: R101停运；R105改09:17发10:02到；换乘8分钟→B205 10:10发10:48到；B201 09:15已赶不上。

## h_w05 (web)

- Answer: `172→156` (grader=exact, tolerance=None)

- Derivation / source: article_bridge 原值172；corrections 1978-03-14 更正156；315期无关。

## h_w06 (web)

- Answer: `33.20` (grader=numeric, tolerance=0.01)

- Derivation / source: B-07 原始 33.1,34.5→33.9,33.8；减 0.4 得 32.7,33.5,33.4；均值 33.2。

## h_w07 (web)

- Answer: `5` (grader=numeric, tolerance=0.01)

- Derivation / source: M7: f2(1452,是), f4(1456,是), f5(补注1453,是)=3；M9: f2(1450,是), f3(1457,是)=2；合计5。f1/f3/f4(1449)等不符。

## h_t01 (table)

- Answer: `19019.08` (grader=numeric, tolerance=0.02)

- Derivation / source: 按规则逐单净额=(units-returned)*price*fx，合计 19019.0800→19019.08。

## h_t02 (table)

- Answer: `44.44` (grader=numeric, tolerance=0.05)

- Derivation / source: 去重后儿科3月 completed/no_show 共 18 条，no_show 8 条，8/18*100=44.44。

## h_t03 (table)

- Answer: `94.85` (grader=numeric, tolerance=0.02)

- Derivation / source: 逐人计算后最高为 S17(许十七) 总评 94.85。

## h_t04 (table)

- Answer: `570.38` (grader=numeric, tolerance=0.05)

- Derivation / source: SHP-103 Z2 25kg→16/kg=400；dangerous×1.18=472；remote+35=507；fuel×1.125=570.38。

## h_t05 (table)

- Answer: `14.25` (grader=numeric, tolerance=0.05)

- Derivation / source: 负责人陈岚→B2；剔除 estimated 后 2022=1495，2023=1708，同比 14.25%。

## h_t06 (table)

- Answer: `5.30` (grader=numeric, tolerance=0.05)

- Derivation / source: 按规则逐条：[('L01', 2.0), ('L02', 0.2), ('L03', 0.0), ('L04', 0.0), ('L05', 0.8), ('L06', 0.0), ('L07', 2.2), ('L08', 0.1)]，合计 5.30。

## h_t07 (table)

- Answer: `A` (grader=exact, tolerance=None)

- Derivation / source: 统计 [('A', 8, 3, 8), ('B', 9, 1, 7), ('C', 5, 0, 3), ('D', 10, 2, 7), ('E', 4, -5, 3), ('F', 5, -1, 8)]；按积分/净胜球/进球排序后完整名次 ['D', 'B', 'A', 'C', 'F', 'E']，第3=A。

## h_c01 (code)

- Answer: `7.40` (grader=exact, tolerance=None)

- Derivation / source: 修复为不原地修改 dict；seasonal 原额 74.00，折后 66.60，差额 7.40。

## h_c02 (code)

- Answer: `1` (grader=exact, tolerance=None)

- Derivation / source: 半开区间口径下冲突对数按 max(start)<min(end) 逐对统计为 1（相邻接续不算）。

## h_c03 (code)

- Answer: `8` (grader=exact, tolerance=None)

- Derivation / source: 有向边最短路 S→B→A→C→T = 2+1+2+3=8（或 S→B→A→T=2+1+5=8）；双向化会得到其他错误值。

## h_c04 (code)

- Answer: `85.20` (grader=exact, tolerance=None)

- Derivation / source: 加权均值=Σ(score*weight)/Σweight=85.2000→85.20。

## h_c05 (code)

- Answer: `a,d,e|None` (grader=exact, tolerance=None)

- Derivation / source: 按 LRU 刷新语义模拟操作序列，最终键顺序 a,d,e，'b' 已淘汰故 get('b')=None → a,d,e|None。

## h_c06 (code)

- Answer: `6:21` (grader=exact, tolerance=None)

- Derivation / source: 共享子树在两个父分支各展开一次：叶子 6 个，和 2+3+4+3+4+5=21 → 6:21。

## h_c07 (code)

- Answer: `41` (grader=exact, tolerance=None)

- Derivation / source: 正确求值：14,20,5,2，总和 41.0→41。

## h_r01 (reasoning)

- Answer: `30.86` (grader=numeric, tolerance=0.05)

- Derivation / source: 去程 0.5000h + 返程 0.3333h + 停 0.3333h = 1.1667h；总路程 36km；36/1.1667=30.86 km/h。

## h_r02 (reasoning)

- Answer: `26.65` (grader=numeric, tolerance=0.05)

- Derivation / source: PPV = (0.03*0.94)/(0.03*0.94 + 0.97*0.08) = 0.0282/0.1058 = 26.6541% → 26.65。

## h_r03 (reasoning)

- Answer: `8` (grader=numeric, tolerance=0.01)

- Derivation / source: 2024-02-01 起每3天排班日期：['2024-02-01', '2024-02-04', '2024-02-07', '2024-02-10', '2024-02-13', '2024-02-16', '2024-02-19', '2024-02-22', '2024-02-25', '2024-02-28']；剔除星期日(2/4,2/11,2/18,2/25)后实际 8 天。

## h_r04 (reasoning)

- Answer: `24` (grader=numeric, tolerance=0.01)

- Derivation / source: 固定A位置：总圆排列120；C,D相邻48；A,B相邻48；两者都相邻24；满足=48-24=24。穷举校验 `24`。

## h_r05 (reasoning)

- Answer: `5.33` (grader=numeric, tolerance=0.02)

- Derivation / source: 合作效率 1/12+1/18=5/36；4天完成20/36=5/9；剩余4/9；甲需 (4/9)*12=16/3=5.33天。

## h_r06 (reasoning)

- Answer: `08:48` (grader=exact, tolerance=None)

- Derivation / source: 令 06:00 为 t=0：t≡0(mod12), t≡6(mod18), t≡8(mod20)；解 t=168 分钟→08:48，代回 A第15班、B第10班、C第9班；240分钟内唯一。

## h_r07 (reasoning)

- Answer: `丁` (grader=exact, tolerance=None)

- Derivation / source: 穷举得唯一解 {'甲': '周三', '乙': '周一', '丙': '周二', '丁': '周四'}，周四为 丁。

## h_k01 (crypto)

- Answer: `LANTERN HILL SEVEN` (grader=exact, tolerance=None)

- Derivation / source: 正向：LANTERN HILL SEVEN→rail3→ROT13→Base64=WVJWUk5HRVVZRklBQUFZUg==；逆向还原 LANTERN HILL SEVEN。

## h_k02 (crypto)

- Answer: `SILVER BRIDGE NINE` (grader=exact, tolerance=None)

- Derivation / source: 1914 位和=15；明文 SILVER BRIDGE NINE 凯撒+18 后 Base32=JNAUITSXJIQFISSBKZMVOICGIFDFO===；逆向还原 SILVER BRIDGE NINE。

## h_k03 (crypto)

- Answer: `HARBOR KEY BLUE` (grader=exact, tolerance=None)

- Derivation / source: HARBOR KEY BLUE→Base64=SEFSQk9SIEtFWSBCTFVF→8bit 零宽序列嵌入 page.html；按 200B=0/200C=1 解码还原。

## h_k04 (crypto)

- Answer: `SILVER RIVER GATE` (grader=exact, tolerance=None)

- Derivation / source: 列换位 key=DARK 加密 SILVER RIVER GATE→IRETSEVAVIGLRRE→Base64=SVJFVFNFVkFWSUdMUlJF；逆向解密后逐词反转得 SILVER RIVER GATE。

## h_k05 (crypto)

- Answer: `EAST TOWER NINE` (grader=exact, tolerance=None)

- Derivation / source: EAST TOWER NINE→凯撒+3=HDVW WRZHU QLQH→摩斯 SIG=.... -.. ...- .-- / .-- .-. --.. .... ..- / --.- .-.. --.- ....；逆向解码并-3得 EAST TOWER NINE。

## h_k06 (crypto)

- Answer: `TIGER MOON` (grader=exact, tolerance=None)

- Derivation / source: TIGER MOON→凯撒+5=YNLJW RTTS→Bacon 26位二进制=BBAAA ABBAB ABABB ABAAB BABBA BAAAB BAABB BAABB BAABA；逆向解码-5得 TIGER MOON。

## h_k07 (crypto)

- Answer: `NORTH GATE` (grader=exact, tolerance=None)

- Derivation / source: 密钥 MONARCHY 的 Playfair 加密 NORTH GATE→ANDZYFRSIU；逆规则解密还原 NORTH GATE。

## h_f01 (file)

- Answer: `E104,E207,E310,E450,E999` (grader=exact, tolerance=None)

- Derivation / source: 去重筛选后符合条件的 code 集合 ['E104', 'E207', 'E310', 'E450', 'E999'] → E104,E207,E310,E450,E999。

## h_f02 (file)

- Answer: `5481.00` (grader=numeric, tolerance=0.02)

- Derivation / source: 去重后有效发票合计 6051.00，范围内 credits -570.00，净额 5481.00。

## h_f03 (file)

- Answer: `6` (grader=numeric, tolerance=0.01)

- Derivation / source: 逐服务检查违规集合：{'svc-gamma': ['audit', 'port_conflict'], 'svc-delta': ['retention'], 'svc-india': ['retention'], 'svc-kilo': ['audit'], 'svc-template': ['audit', 'retention', 'port_conflict'], 'svc-alpha': ['port_conflict']}；违规服务 ['svc-alpha', 'svc-delta', 'svc-gamma', 'svc-india', 'svc-kilo', 'svc-template']，共 6 台。

## h_f04 (file)

- Answer: `47.00` (grader=numeric, tolerance=0.02)

- Derivation / source: 汇总有效 S2 读数 23 个，排序中位数=47.0。

## h_f05 (file)

- Answer: `8` (grader=numeric, tolerance=0.01)

- Derivation / source: 递归计数未完成且 P1+@chen：team-a 2 + sub 2 + team-b 3 + archive 2 = 8。

## h_f06 (file)

- Answer: `/api/v2/orders 16` (grader=exact, tolerance=None)

- Derivation / source: 200 且 /api/v2/ 非 health 计数 {'/api/v2/orders': 16, '/api/v2/users': 3}；最多为 /api/v2/orders 16。

## h_f07 (file)

- Answer: `60.25` (grader=numeric, tolerance=0.02)

- Derivation / source: 符合 active+license+直接依赖的包求和=60.25。
