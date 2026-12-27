# Answer audit: hard_v1

- generated_at: 20261227_102043
- n: 42
- verdicts: ok=35 / suspect=2 / unverifiable=5
- suspect_ids: h_t05, h_k04
- unverifiable_ids: h_t03, h_c01, h_r03, h_f02, h_f03

| id | category | label | answer | verdict | reason |
|---|---|---|---|---|---|
| h_w01 | web | hard | `14.69` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[47.9, 44.068, 14.6893, 14.4, 14.69, 47.9]) |
| h_w02 | web | hard | `78900` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[70300.0, 78900.0, 70300.0, 78900.0]) |
| h_w03 | web | hard | `1984 ACC-0731` | **ok** | all answer tokens appear in draft derivation (no contradiction found) |
| h_w04 | web | hard | `10:48` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h_w05 | web | hard | `172→156` | **ok** | all answer tokens appear in draft derivation (no contradiction found) |
| h_w06 | web | hard | `33.20` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[33.9, 32.7, 33.2]) |
| h_w07 | web | hard | `5` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[3.0, 2.0, 3.0, 2.0, 5.0]) |
| h_t01 | table | hard | `19019.08` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[19019.08, 19019.08]) |
| h_t02 | table | hard | `44.44` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[44.44, 44.44]) |
| h_t03 | table | hard | `94.85` | **unverifiable** | numeric answer not reproduced by simple draft arithmetic |
| h_t04 | table | hard | `570.38` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[400.0, 472.0, 507.0, 570.38, 16.0, 400.0]) |
| h_t05 | table | hard | `14.25` | **suspect** | table recompute mismatch: manager=陈岚 building=B1 2022=1674 2023=1734 yoy=3.58 vs answer=14.25 |
| h_t06 | table | hard | `5.30` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[5.3]) |
| h_t07 | table | hard | `A` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h_c01 | code | hard | `7.40` | **unverifiable** | numeric answer not reproduced by simple draft arithmetic |
| h_c02 | code | hard | `1` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[1.0]) |
| h_c03 | code | hard | `8` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[2.0, 8.0, 2.0, 8.0, 2.0, 8.0]) |
| h_c04 | code | hard | `85.20` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[85.2, 85.2, 85.2]) |
| h_c05 | code | hard | `a,d,e\|None` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h_c06 | code | hard | `6:21` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h_c07 | code | hard | `41` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[41.0]) |
| h_r01 | reasoning | hard | `30.86` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[1.1667, 30.86, 1.1667, 30.86]) |
| h_r02 | reasoning | hard | `26.65` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[0.2665406427221172, 26.6541, 26.65, 0.0282, 26.6541]) |
| h_r03 | reasoning | hard | `8` | **unverifiable** | numeric answer not reproduced by simple draft arithmetic |
| h_r04 | reasoning | hard | `24` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[48.0, 24.0, 48.0, 24.0]) |
| h_r05 | reasoning | hard | `5.33` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[0.1388888888888889, 0.5555555555555556, 5.333333333333333, 5.33, 5.0, 5.0]) |
| h_r06 | reasoning | hard | `08:48` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h_r07 | reasoning | hard | `丁` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h_k01 | crypto | hard | `LANTERN HILL SEVEN` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h_k02 | crypto | hard | `SILVER BRIDGE NINE` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h_k03 | crypto | hard | `HARBOR KEY BLUE` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h_k04 | crypto | hard | `SILVER RIVER GATE` | **suspect** | text contradiction: derivation says reverse each word, but answer 'SILVER RIVER GATE' equals pre-reversal 'SILVER RIVER GATE' (reverse_words='REVLIS REVIR ETAG') |
| h_k05 | crypto | hard | `EAST TOWER NINE` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h_k06 | crypto | hard | `TIGER MOON` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h_k07 | crypto | hard | `NORTH GATE` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h_f01 | file | hard | `E104,E207,E310,E450,E999` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h_f02 | file | hard | `5481.00` | **unverifiable** | numeric answer not reproduced by simple draft arithmetic |
| h_f03 | file | hard | `6` | **unverifiable** | numeric answer not reproduced by simple draft arithmetic |
| h_f04 | file | hard | `47.00` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[47.0, 47.0]) |
| h_f05 | file | hard | `8` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[8.0, 8.0]) |
| h_f06 | file | hard | `/api/v2/orders 16` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h_f07 | file | hard | `60.25` | **ok** | numeric answer matches rounded arithmetic/arrow result in draft (targets=[60.25, 60.25]) |
