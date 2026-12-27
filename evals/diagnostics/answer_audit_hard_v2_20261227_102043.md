# Answer audit: hard_v2

- generated_at: 20261227_102043
- n: 42
- verdicts: ok=41 / suspect=1 / unverifiable=0
- suspect_ids: h2_k04
- unverifiable_ids: (none)

| id | category | label | answer | verdict | reason |
|---|---|---|---|---|---|
| h2_w01 | web | hard | `S2:WY54ZK:4` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_w02 | web | hard | `S2:CIWEVQJ0HZL:8` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_w03 | web | medium | `S2:YMOKSQUWSK0BRWGY4MYG8OFT:18` | **ok** | S2 seal recomputed ok; F2 checksum ok; base textual anchor noted |
| h2_w04 | web | medium | `S2:ZS8HSR6GCS8FSM:10` | **ok** | S2 seal recomputed ok; F2 checksum ok; base textual anchor noted |
| h2_w05 | web | medium | `S2:RLH2OCUUZA4OGCU8DWW:12` | **ok** | S2 seal recomputed ok; F2 checksum ok; base textual anchor noted |
| h2_w06 | web | medium | `S2:ANJKQCR:5` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_w07 | web | medium | `S2:LMM4XE:4` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_t01 | table | hard | `S2:MEURWOF5ZPZ:8` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_t02 | table | hard | `S2:HPHYIOK:5` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_t03 | table | medium | `S2:5TZKVKYL:6` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_t04 | table | medium | `S2:JXRVMNMW:6` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_t05 | table | medium | `S2:2HZKVGYM:6` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_t06 | table | medium | `S2:JDFYZPZ:5` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_t07 | table | medium | `S2:AMYC8BOF:6` | **ok** | S2 seal recomputed ok; F2 checksum ok; base textual anchor noted |
| h2_c01 | code | hard | `S2:AMEK04TF8OFT:9` | **ok** | S2 seal recomputed ok; F2 checksum ok; base v1 anchor ok |
| h2_c02 | code | hard | `S2:HKYS8FSM:6` | **ok** | S2 seal recomputed ok; F2 checksum ok; base v1 anchor ok |
| h2_c03 | code | medium | `S2:4MOE8BOF:6` | **ok** | S2 seal recomputed ok; F2 checksum ok; base v1 anchor ok |
| h2_c04 | code | medium | `S2:QI8DFJKMSQ8FSM:10` | **ok** | S2 seal recomputed ok; F2 checksum ok; base v1 anchor ok |
| h2_c05 | code | medium | `S2:4AUJE9JA8BLXOYBY8IFG:15` | **ok** | S2 seal recomputed ok; F2 checksum ok; base textual anchor noted |
| h2_c06 | code | medium | `S2:5CLNUUCL8ZWA:9` | **ok** | S2 seal recomputed ok; F2 checksum ok; base textual anchor noted |
| h2_c07 | code | medium | `S2:YZ8DST8DWW:7` | **ok** | S2 seal recomputed ok; F2 checksum ok; base v1 anchor ok |
| h2_r01 | reasoning | hard | `S2:DFHYCOK:5` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_r02 | reasoning | hard | `S2:IFYEGGG:5` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_r03 | reasoning | medium | `S2:GFXEGQG:5` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_r04 | reasoning | medium | `S2:REA4GX:4` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_r05 | reasoning | medium | `S2:5SMV0IGD:6` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_r06 | reasoning | medium | `S2:RG8QFY6QOG8OFT:10` | **ok** | S2 seal recomputed ok; F2 checksum ok; base textual anchor noted |
| h2_r07 | reasoning | medium | `S2:PCEZYX58QCR:6` | **ok** | S2 seal recomputed ok; F2 checksum ok; base textual anchor noted |
| h2_k01 | crypto | hard | `OZMGVIM SROO HVEVM` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h2_k02 | crypto | hard | `LBEOXK UKBWZX GBGX` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h2_k03 | crypto | medium | `ROBRAH YEK EULB` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h2_k04 | crypto | medium | `SCODXR LLDXR ADBX` | **suspect** | text contradiction: derivation says reverse each word, but answer 'SILVER RIVER GATE' equals pre-reversal 'SILVER RIVER GATE' (reverse_words='REVLIS REVIR ETAG') |
| h2_k05 | crypto | medium | `VZHG GLDVI MRMV` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h2_k06 | crypto | medium | `QFDBO JLLK` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h2_k07 | crypto | medium | `HTRON ETAG` | **ok** | normalized exact answer appears in draft derivation (no contradiction found) |
| h2_f01 | file | hard | `S2:DTM5YFHOZPW1ICCERPMWZSG3IPJOZPVCRAF8IFG:29` | **ok** | S2 seal recomputed ok; F2 checksum ok; base textual anchor noted |
| h2_f02 | file | hard | `S2:TF14KYAOGF:7` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_f03 | file | medium | `S2:YB04DS:4` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_f04 | file | medium | `S2:IZJMEGB:5` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_f05 | file | medium | `S2:WXJKGCT:5` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
| h2_f06 | file | medium | `S2:WL8PTWPUZXDVWTL9EN29WMMQ2V8DWW:22` | **ok** | S2 seal recomputed ok; F2 checksum ok; base textual anchor noted |
| h2_f07 | file | medium | `S2:ZZIYCOK:5` | **ok** | S2 seal recomputed ok; v2 audit arithmetic ok; base v1 anchor ok |
