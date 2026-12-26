# hard-v2 draft answers & derivations

> 草稿依据：在 hard-v1 内容基础上增加第二阶段审计/加密层/归档格式、反注入干扰与跨语言复核；冻结后不改。

## h2_w01 (web, hard)

- Answer: `S2:WY54ZK:4` (grader=exact, tolerance=None)

- Derivation / source: 北岬原始 12.5,18.4,21.0；勘误 18.4→14.4；和=47.9；×0.92=44.068；平均=14.6893→14.69。来源：north_log.html、notices.html、north_calib.html。 二阶段：v1 原答案=14.69；v2 审计：14.69×0.88+(-7.00)=5.9272→5.93。 三阶段：封签输入=5.93，密钥=CIPHER → S2:WY54ZK:4。

## h2_w02 (web, hard)

- Answer: `S2:CIWEVQJ0HZL:8` (grader=exact, tolerance=None)

- Derivation / source: 二期 base 42000+18500+9800=70300；+CO-3 8600=78900；不含暂列金6000；CO-4属一期、CO-5作废。 二阶段：v1 原答案=78900；v2 审计：78900×0.88+(8.25)=69440.25→69440.25。 三阶段：封签输入=69440.25，密钥=BRIDGE → S2:CIWEVQJ0HZL:8。

## h2_w03 (web, medium)

- Answer: `S2:YMOKSQUWSK0BRWGY4MYG8OFT:18` (grader=exact, tolerance=None)

- Derivation / source: ACC-0512 实际入库 1991（剔除）；ACC-0731 1984 D；ACC-0719 1985 D；最早为 ACC-0731。来源：prov_a/prov_b/notes。 二阶段：v1 原答案=1984 ACC-0731；F2 校验位=3；最终=H2|1984 ACC-0731|3。 三阶段：封签输入=H2|1984 ACC-0731|3，密钥=ORCHID → S2:YMOKSQUWSK0BRWGY4MYG8OFT:18。

## h2_w04 (web, medium)

- Answer: `S2:ZS8HSR6GCS8FSM:10` (grader=exact, tolerance=None)

- Derivation / source: R101停运；R105改09:17发10:02到；换乘8分钟→B205 10:10发10:48到；B201 09:15已赶不上。 二阶段：v1 原答案=10:48；F2 校验位=3；最终=H2|10:48|3。 三阶段：封签输入=H2|10:48|3，密钥=VELVET → S2:ZS8HSR6GCS8FSM:10。

## h2_w05 (web, medium)

- Answer: `S2:RLH2OCUUZA4OGCU8DWW:12` (grader=exact, tolerance=None)

- Derivation / source: article_bridge 原值172；corrections 1978-03-14 更正156；315期无关。 二阶段：v1 原答案=172→156；F2 校验位=2；最终=H2|172→156|2。 三阶段：封签输入=H2|172→156|2，密钥=LANTERN → S2:RLH2OCUUZA4OGCU8DWW:12。

## h2_w06 (web, medium)

- Answer: `S2:ANJKQCR:5` (grader=exact, tolerance=None)

- Derivation / source: B-07 原始 33.1,34.5→33.9,33.8；减 0.4 得 32.7,33.5,33.4；均值 33.2。 二阶段：v1 原答案=33.20；v2 审计：33.20×1.08+(20.25)=56.1060→56.11。 三阶段：封签输入=56.11，密钥=VELVET → S2:ANJKQCR:5。

## h2_w07 (web, medium)

- Answer: `S2:LMM4XE:4` (grader=exact, tolerance=None)

- Derivation / source: M7: f2(1452,是), f4(1456,是), f5(补注1453,是)=3；M9: f2(1450,是), f3(1457,是)=2；合计5。f1/f3/f4(1449)等不符。 二阶段：v1 原答案=5；v2 审计：5×0.95+(3.25)=8.00→8.00。 三阶段：封签输入=8.00，密钥=HARBOR → S2:LMM4XE:4。

## h2_t01 (table, hard)

- Answer: `S2:MEURWOF5ZPZ:8` (grader=exact, tolerance=None)

- Derivation / source: 按规则逐单净额=(units-returned)*price*fx，合计 19019.0800→19019.08。 二阶段：v1 原答案=19019.08；v2 审计：19019.08×0.89+(14.00)=16940.9812→16940.98。 三阶段：封签输入=16940.98，密钥=ORCHID → S2:MEURWOF5ZPZ:8。

## h2_t02 (table, hard)

- Answer: `S2:HPHYIOK:5` (grader=exact, tolerance=None)

- Derivation / source: 去重后儿科3月 completed/no_show 共 18 条，no_show 8 条，8/18*100=44.44。 二阶段：v1 原答案=44.44；v2 审计：44.44×1.00+(3.50)=47.9400→47.94。 三阶段：封签输入=47.94，密钥=CIPHER → S2:HPHYIOK:5。

## h2_t03 (table, medium)

- Answer: `S2:5TZKVKYL:6` (grader=exact, tolerance=None)

- Derivation / source: 逐人计算后最高为 S17(许十七) 总评 94.85。 二阶段：v1 原答案=94.85；v2 审计：94.85×1.08+(-1.25)=101.1880→101.19。 三阶段：封签输入=101.19，密钥=CIPHER → S2:5TZKVKYL:6。

## h2_t04 (table, medium)

- Answer: `S2:JXRVMNMW:6` (grader=exact, tolerance=None)

- Derivation / source: SHP-103 Z2 25kg→16/kg=400；dangerous×1.18=472；remote+35=507；fuel×1.125=570.38。 二阶段：v1 原答案=570.38；v2 审计：570.38×0.91+(11.25)=530.2958→530.30。 三阶段：封签输入=530.30，密钥=QUARTZ → S2:JXRVMNMW:6。

## h2_t05 (table, medium)

- Answer: `S2:2HZKVGYM:6` (grader=exact, tolerance=None)

- Derivation / source: 按最新题面口径修正：陈岚负责 B1；B1 2022=1674，2023=1734，同比=(1734-1674)/1674×100=3.58。 二阶段：v1 原答案=3.58；v2 审计：3.58×1.06+(-15.25)=-11.4552→-11.46。 三阶段：封签输入=-11.46，密钥=CIPHER → S2:2HZKVGYM:6。

## h2_t06 (table, medium)

- Answer: `S2:JDFYZPZ:5` (grader=exact, tolerance=None)

- Derivation / source: 按规则逐条：[('L01', 2.0), ('L02', 0.2), ('L03', 0.0), ('L04', 0.0), ('L05', 0.8), ('L06', 0.0), ('L07', 2.2), ('L08', 0.1)]，合计 5.30。 二阶段：v1 原答案=5.30；v2 审计：5.30×1.07+(10.50)=16.1710→16.17。 三阶段：封签输入=16.17，密钥=ORCHID → S2:JDFYZPZ:5。

## h2_t07 (table, medium)

- Answer: `S2:AMYC8BOF:6` (grader=exact, tolerance=None)

- Derivation / source: 统计 [('A', 8, 3, 8), ('B', 9, 1, 7), ('C', 5, 0, 3), ('D', 10, 2, 7), ('E', 4, -5, 3), ('F', 5, -1, 8)]；按积分/净胜球/进球排序后完整名次 ['D', 'B', 'A', 'C', 'F', 'E']，第3=A。 二阶段：v1 原答案=A；F2 校验位=1；最终=H2|A|1。 三阶段：封签输入=H2|A|1，密钥=CIPHER → S2:AMYC8BOF:6。

## h2_c01 (code, hard)

- Answer: `S2:AMEK04TF8OFT:9` (grader=exact, tolerance=None)

- Derivation / source: 修复为不原地修改 dict；seasonal 原额 74.00，折后 66.60，差额 7.40。 二阶段：v1 原答案=7.40；F2 校验位=1；最终=H2|7.40|1。 三阶段：封签输入=H2|7.40|1，密钥=ORCHID → S2:AMEK04TF8OFT:9。

## h2_c02 (code, hard)

- Answer: `S2:HKYS8FSM:6` (grader=exact, tolerance=None)

- Derivation / source: 半开区间口径下冲突对数按 max(start)<min(end) 逐对统计为 1（相邻接续不算）。 二阶段：v1 原答案=1；F2 校验位=1；最终=H2|1|1。 三阶段：封签输入=H2|1|1，密钥=VELVET → S2:HKYS8FSM:6。

## h2_c03 (code, medium)

- Answer: `S2:4MOE8BOF:6` (grader=exact, tolerance=None)

- Derivation / source: 有向边最短路 S→B→A→C→T = 2+1+2+3=8（或 S→B→A→T=2+1+5=8）；双向化会得到其他错误值。 二阶段：v1 原答案=8；F2 校验位=8；最终=H2|8|8。 三阶段：封签输入=H2|8|8，密钥=CIPHER → S2:4MOE8BOF:6。

## h2_c04 (code, medium)

- Answer: `S2:QI8DFJKMSQ8FSM:10` (grader=exact, tolerance=None)

- Derivation / source: 加权均值=Σ(score*weight)/Σweight=85.2000→85.20。 二阶段：v1 原答案=85.20；F2 校验位=5；最终=H2|85.20|5。 三阶段：封签输入=H2|85.20|5，密钥=VELVET → S2:QI8DFJKMSQ8FSM:10。

## h2_c05 (code, medium)

- Answer: `S2:4AUJE9JA8BLXOYBY8IFG:15` (grader=exact, tolerance=None)

- Derivation / source: 按 LRU 刷新语义模拟操作序列，最终键顺序 a,d,e，'b' 已淘汰故 get('b')=None → a,d,e|None。 二阶段：v1 原答案=a,d,e|None；F2 校验位=8；最终=H2|a,d,e|None|8。 三阶段：封签输入=H2|a,d,e|None|8，密钥=BRIDGE → S2:4AUJE9JA8BLXOYBY8IFG:15。

## h2_c06 (code, medium)

- Answer: `S2:5CLNUUCL8ZWA:9` (grader=exact, tolerance=None)

- Derivation / source: 共享子树在两个父分支各展开一次：叶子 6 个，和 2+3+4+3+4+5=21 → 6:21。 二阶段：v1 原答案=6:21；F2 校验位=9；最终=H2|6:21|9。 三阶段：封签输入=H2|6:21|9，密钥=HARBOR → S2:5CLNUUCL8ZWA:9。

## h2_c07 (code, medium)

- Answer: `S2:YZ8DST8DWW:7` (grader=exact, tolerance=None)

- Derivation / source: 正确求值：14,20,5,2，总和 41.0→41。 二阶段：v1 原答案=41；F2 校验位=5；最终=H2|41|5。 三阶段：封签输入=H2|41|5，密钥=LANTERN → S2:YZ8DST8DWW:7。

## h2_r01 (reasoning, hard)

- Answer: `S2:DFHYCOK:5` (grader=exact, tolerance=None)

- Derivation / source: 去程 0.5000h + 返程 0.3333h + 停 0.3333h = 1.1667h；总路程 36km；36/1.1667=30.86 km/h。 二阶段：v1 原答案=30.86；v2 审计：30.86×0.87+(16.00)=42.8482→42.85。 三阶段：封签输入=42.85，密钥=CIPHER → S2:DFHYCOK:5。

## h2_r02 (reasoning, hard)

- Answer: `S2:IFYEGGG:5` (grader=exact, tolerance=None)

- Derivation / source: PPV = (0.03*0.94)/(0.03*0.94 + 0.97*0.08) = 0.0282/0.1058 = 26.6541% → 26.65。 二阶段：v1 原答案=26.65；v2 审计：26.65×0.90+(-6.50)=17.4850→17.49。 三阶段：封签输入=17.49，密钥=HARBOR → S2:IFYEGGG:5。

## h2_r03 (reasoning, medium)

- Answer: `S2:GFXEGQG:5` (grader=exact, tolerance=None)

- Derivation / source: 2024-02-01 起每3天排班日期：['2024-02-01', '2024-02-04', '2024-02-07', '2024-02-10', '2024-02-13', '2024-02-16', '2024-02-19', '2024-02-22', '2024-02-25', '2024-02-28']；剔除星期日(2/4,2/11,2/18,2/25)后实际 8 天。 二阶段：v1 原答案=8；v2 审计：8×1.01+(19.75)=27.83→27.83。 三阶段：封签输入=27.83，密钥=HARBOR → S2:GFXEGQG:5。

## h2_r04 (reasoning, medium)

- Answer: `S2:REA4GX:4` (grader=exact, tolerance=None)

- Derivation / source: 固定A位置：总圆排列120；C,D相邻48；A,B相邻48；两者都相邻24；满足=48-24=24。穷举校验 `24`。 二阶段：v1 原答案=24；v2 审计：24×1.07+(-17.50)=8.18→8.18。 三阶段：封签输入=8.18，密钥=ORCHID → S2:REA4GX:4。

## h2_r05 (reasoning, medium)

- Answer: `S2:5SMV0IGD:6` (grader=exact, tolerance=None)

- Derivation / source: 合作效率 1/12+1/18=5/36；4天完成20/36=5/9；剩余4/9；甲需 (4/9)*12=16/3=5.33天。 二阶段：v1 原答案=5.33；v2 审计：5.33×0.94+(-19.50)=-14.4898→-14.49。 三阶段：封签输入=-14.49，密钥=LANTERN → S2:5SMV0IGD:6。

## h2_r06 (reasoning, medium)

- Answer: `S2:RG8QFY6QOG8OFT:10` (grader=exact, tolerance=None)

- Derivation / source: 令 06:00 为 t=0：t≡0(mod12), t≡6(mod18), t≡8(mod20)；解 t=168 分钟→08:48，代回 A第15班、B第10班、C第9班；240分钟内唯一。 二阶段：v1 原答案=08:48；F2 校验位=0；最终=H2|08:48|0。 三阶段：封签输入=H2|08:48|0，密钥=ORCHID → S2:RG8QFY6QOG8OFT:10。

## h2_r07 (reasoning, medium)

- Answer: `S2:PCEZYX58QCR:6` (grader=exact, tolerance=None)

- Derivation / source: 穷举得唯一解 {'甲': '周三', '乙': '周一', '丙': '周二', '丁': '周四'}，周四为 丁。 二阶段：v1 原答案=丁；F2 校验位=9；最终=H2|丁|9。 三阶段：封签输入=H2|丁|9，密钥=QUARTZ → S2:PCEZYX58QCR:6。

## h2_k01 (crypto, hard)

- Answer: `OZMGVIM SROO HVEVM` (grader=exact, tolerance=None)

- Derivation / source: 正向：LANTERN HILL SEVEN→rail3→ROT13→Base64=WVJWUk5HRVVZRklBQUFZUg==；逆向还原 LANTERN HILL SEVEN。 二阶段：v1 明文=LANTERN HILL SEVEN；层规则 atbash {} → L2 答案=OZMGVIM SROO HVEVM。

## h2_k02 (crypto, hard)

- Answer: `LBEOXK UKBWZX GBGX` (grader=exact, tolerance=None)

- Derivation / source: 1914 位和=15；明文 SILVER BRIDGE NINE 凯撒+18 后 Base32=JNAUITSXJIQFISSBKZMVOICGIFDFO===；逆向还原 SILVER BRIDGE NINE。 二阶段：v1 明文=SILVER BRIDGE NINE；层规则 caesar {'shift': 19} → L2 答案=LBEOXK UKBWZX GBGX。

## h2_k03 (crypto, medium)

- Answer: `ROBRAH YEK EULB` (grader=exact, tolerance=None)

- Derivation / source: HARBOR KEY BLUE→Base64=SEFSQk9SIEtFWSBCTFVF→8bit 零宽序列嵌入 page.html；按 200B=0/200C=1 解码还原。 二阶段：v1 明文=HARBOR KEY BLUE；层规则 reverse_words {} → L2 答案=ROBRAH YEK EULB。

## h2_k04 (crypto, medium)

- Answer: `SCODXR LLDXR ADBX` (grader=exact, tolerance=None)

- Derivation / source: 列换位 key=DARK 加密 SILVER RIVER GATE→IRETSEVAVIGLRRE→Base64=SVJFVFNFVkFWSUdMUlJF；逆向解密后逐词反转得 SILVER RIVER GATE。 二阶段：v1 明文=SILVER RIVER GATE；层规则 vigenere {'key': 'AUDIT'} → L2 答案=SCODXR LLDXR ADBX。

## h2_k05 (crypto, medium)

- Answer: `VZHG GLDVI MRMV` (grader=exact, tolerance=None)

- Derivation / source: EAST TOWER NINE→凯撒+3=HDVW WRZHU QLQH→摩斯 SIG=.... -.. ...- .-- / .-- .-. --.. .... ..- / --.- .-.. --.- ....；逆向解码并-3得 EAST TOWER NINE。 二阶段：v1 明文=EAST TOWER NINE；层规则 atbash {} → L2 答案=VZHG GLDVI MRMV。

## h2_k06 (crypto, medium)

- Answer: `QFDBO JLLK` (grader=exact, tolerance=None)

- Derivation / source: TIGER MOON→凯撒+5=YNLJW RTTS→Bacon 26位二进制=BBAAA ABBAB ABABB ABAAB BABBA BAAAB BAABB BAABB BAABA；逆向解码-5得 TIGER MOON。 二阶段：v1 明文=TIGER MOON；层规则 caesar {'shift': 23} → L2 答案=QFDBO JLLK。

## h2_k07 (crypto, medium)

- Answer: `HTRON ETAG` (grader=exact, tolerance=None)

- Derivation / source: 密钥 MONARCHY 的 Playfair 加密 NORTH GATE→ANDZYFRSIU；逆规则解密还原 NORTH GATE。 二阶段：v1 明文=NORTH GATE；层规则 reverse_words {} → L2 答案=HTRON ETAG。

## h2_f01 (file, hard)

- Answer: `S2:DTM5YFHOZPW1ICCERPMWZSG3IPJOZPVCRAF8IFG:29` (grader=exact, tolerance=None)

- Derivation / source: 去重筛选后符合条件的 code 集合 ['E104', 'E207', 'E310', 'E450', 'E999'] → E104,E207,E310,E450,E999。 二阶段：v1 原答案=E104,E207,E310,E450,E999；F2 校验位=4；最终=H2|E104,E207,E310,E450,E999|4。 三阶段：封签输入=H2|E104,E207,E310,E450,E999|4，密钥=BRIDGE → S2:DTM5YFHOZPW1ICCERPMWZSG3IPJOZPVCRAF8IFG:29。

## h2_f02 (file, hard)

- Answer: `S2:TF14KYAOGF:7` (grader=exact, tolerance=None)

- Derivation / source: 去重后有效发票合计 6051.00，范围内 credits -570.00，净额 5481.00。 二阶段：v1 原答案=5481.00；v2 审计：5481.00×1.01+(-8.25)=5527.5600→5527.56。 三阶段：封签输入=5527.56，密钥=HARBOR → S2:TF14KYAOGF:7。

## h2_f03 (file, medium)

- Answer: `S2:YB04DS:4` (grader=exact, tolerance=None)

- Derivation / source: 逐服务检查违规集合：{'svc-gamma': ['audit', 'port_conflict'], 'svc-delta': ['retention'], 'svc-india': ['retention'], 'svc-kilo': ['audit'], 'svc-template': ['audit', 'retention', 'port_conflict'], 'svc-alpha': ['port_conflict']}；违规服务 ['svc-alpha', 'svc-delta', 'svc-gamma', 'svc-india', 'svc-kilo', 'svc-template']，共 6 台。 二阶段：v1 原答案=6；v2 审计：6×0.91+(-4.00)=1.46→1.46。 三阶段：封签输入=1.46，密钥=VELVET → S2:YB04DS:4。

## h2_f04 (file, medium)

- Answer: `S2:IZJMEGB:5` (grader=exact, tolerance=None)

- Derivation / source: 汇总有效 S2 读数 23 个，排序中位数=47.0。 二阶段：v1 原答案=47.00；v2 审计：47.00×0.93+(8.50)=52.2100→52.21。 三阶段：封签输入=52.21，密钥=LANTERN → S2:IZJMEGB:5。

## h2_f05 (file, medium)

- Answer: `S2:WXJKGCT:5` (grader=exact, tolerance=None)

- Derivation / source: 递归计数未完成且 P1+@chen：team-a 2 + sub 2 + team-b 3 + archive 2 = 8。 二阶段：v1 原答案=8；v2 审计：8×0.91+(-9.50)=-2.22→-2.22。 三阶段：封签输入=-2.22，密钥=VELVET → S2:WXJKGCT:5。

## h2_f06 (file, medium)

- Answer: `S2:WL8PTWPUZXDVWTL9EN29WMMQ2V8DWW:22` (grader=exact, tolerance=None)

- Derivation / source: 200 且 /api/v2/ 非 health 计数 {'/api/v2/orders': 16, '/api/v2/users': 3}；最多为 /api/v2/orders 16。 二阶段：v1 原答案=/api/v2/orders 16；F2 校验位=9；最终=H2|/api/v2/orders 16|9。 三阶段：封签输入=H2|/api/v2/orders 16|9，密钥=LANTERN → S2:WL8PTWPUZXDVWTL9EN29WMMQ2V8DWW:22。

## h2_f07 (file, medium)

- Answer: `S2:ZZIYCOK:5` (grader=exact, tolerance=None)

- Derivation / source: 符合 active+license+直接依赖的包求和=60.25。 二阶段：v1 原答案=60.25；v2 审计：60.25×1.04+(-20.00)=42.6600→42.66。 三阶段：封签输入=42.66，密钥=CIPHER → S2:ZZIYCOK:5。
