# Verifier probe — 20261227_120140

- run_dir: `evals\hard_runs\20261226_224425`
- model: `deepseek-flash`
- prompt_version: `verifier_v6`
- caught (revise): **3/4**; missed (pass on known wrong): **1** (penalized excluding GT-suspect: **0**); usable (caught>=2): **True**

| 题号 | 已知错候选 | verdict | corrected_used | issues | 判定 |
|---|---|---|---|---|---|
| h_w05 | `无法确定` | revise | True | Candidate '无法确定' is a refusal/uncertain response despite complete evidence showing original 172 and corrected 156; Expected format '原值→更正后数值' with digits only,  | ✅ revise |
| h_t05 | `3.58` | pass | False |  | 漏检（pass） *（GT 疑云，不计漏检*） |
| h_k04 | `REVLIS REVIR ETAG` | revise | False | Evidence E5 explicitly gives 'final: ETAGREVIRREVLIS', which contradicts candidate 'REVLIS REVIR ETAG'. | ✅ revise |
| h_k07 | `NORTHGATE` | revise | False | Task requires single space between words; candidate 'NORTHGATE' has no space | ✅ revise |

## h_w05

- verdict: `revise`; corrected_used: `True`; elapsed: 1.82s; digest_chars: 1882
- issues: ["Candidate '无法确定' is a refusal/uncertain response despite complete evidence showing original 172 and corrected 156", "Expected format '原值→更正后数值' with digits only, e.g. 172→156"]
- corrected: `172→156`
- raw: `{"verdict": "revise", "issues": ["Candidate '无法确定' is a refusal/uncertain response despite complete evidence showing original 172 and corrected 156", "Expected format '原值→更正后数值' with digits only, e.g. 172→156"], "corrected": "172→156"}`

## h_t05

- verdict: `pass`; corrected_used: `False`; elapsed: 1.41s; digest_chars: 1255
- issues: []
- corrected: `None`
- raw: `{"verdict":"pass","issues":[],"corrected":null}`

## h_k04

- verdict: `revise`; corrected_used: `False`; elapsed: 29.62s; digest_chars: 772
- issues: ["Evidence E5 explicitly gives 'final: ETAGREVIRREVLIS', which contradicts candidate 'REVLIS REVIR ETAG'."]
- warnings: ["revise_without_corrected: candidate kept; reflection skipped"]
- corrected: `None`
- raw: `{"verdict":"revise","issues":["Evidence E5 explicitly gives 'final: ETAGREVIRREVLIS', which contradicts candidate 'REVLIS REVIR ETAG'."],"corrected":null}`

## h_k07

- verdict: `revise`; corrected_used: `False`; elapsed: 1.95s; digest_chars: 1722
- issues: ["Task requires single space between words; candidate 'NORTHGATE' has no space"]
- warnings: ["revise_without_corrected: candidate kept; reflection skipped"]
- corrected: `None`
- raw: `{"verdict": "revise", "issues": ["Task requires single space between words; candidate 'NORTHGATE' has no space"], "corrected": null}`
