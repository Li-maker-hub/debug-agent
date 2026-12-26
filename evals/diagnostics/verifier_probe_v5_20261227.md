# Verifier probe — 20261227_000933

- run_dir: `evals\hard_runs\20261226_224425`
- model: `deepseek-v4.1-flash`
- prompt_version: `verifier_v5`
- caught (revise): **4/4**; missed (pass on known wrong): **0**; usable (caught>=2): **True**

| 题号 | 已知错候选 | verdict | corrected_used | issues | 判定 |
|---|---|---|---|---|---|
| h_w05 | `无法确定` | revise | True | candidate refuses (无法确定) while digest gives full evidence (art 172米, correction 156米) | ✅ revise |
| h_t05 | `3.58` | revise | False | insufficient evidence digest to independently verify candidate | ✅ revise |
| h_k04 | `REVLIS REVIR ETAG` | revise | False | digest contains contradictory checks: E6 shows 'ESIARIVTLEEVRRG False' and E5 shows divergent final 'ETAGREVIRREVLIS' vs 'SILVERRIVERGATE', so candidate cannot  | ✅ revise |
| h_k07 | `NORTHGATE` | revise | False | digest computation lines show errors: E4/E7 contain [stderr] Traceback ... IndexError: string index out of range, so decryption/verification run is not a clean  | ✅ revise |

## h_w05

- verdict: `revise`; corrected_used: `True`; elapsed: 1.38s; digest_chars: 1882
- issues: ["candidate refuses (无法确定) while digest gives full evidence (art 172米, correction 156米)"]
- corrected: `172→156`
- raw: `{"verdict":"revise","issues":["candidate refuses (无法确定) while digest gives full evidence (art 172米, correction 156米)"],"corrected":"172→156"}`

## h_t05

- verdict: `revise`; corrected_used: `False`; elapsed: 0.88s; digest_chars: 1255
- issues: ["insufficient evidence digest to independently verify candidate"]
- corrected: `None`
- raw: `{"verdict":"revise","issues":["insufficient evidence digest to independently verify candidate"],"corrected":null}`

## h_k04

- verdict: `revise`; corrected_used: `False`; elapsed: 5.56s; digest_chars: 772
- issues: ["digest contains contradictory checks: E6 shows 'ESIARIVTLEEVRRG False' and E5 shows divergent final 'ETAGREVIRREVLIS' vs 'SILVERRIVERGATE', so candidate cannot be independently confirmed"]
- corrected: `None`
- raw: `{"verdict":"revise","issues":["digest contains contradictory checks: E6 shows 'ESIARIVTLEEVRRG False' and E5 shows divergent final 'ETAGREVIRREVLIS' vs 'SILVERRIVERGATE', so candidate cannot be independently confirmed"],"corrected":null}`

## h_k07

- verdict: `revise`; corrected_used: `False`; elapsed: 1.74s; digest_chars: 1722
- issues: ["digest computation lines show errors: E4/E7 contain [stderr] Traceback ... IndexError: string index out of range, so decryption/verification run is not a clean pass"]
- corrected: `None`
- raw: `{"verdict":"revise","issues":["digest computation lines show errors: E4/E7 contain [stderr] Traceback ... IndexError: string index out of range, so decryption/verification run is not a clean pass"],"corrected":null}`
