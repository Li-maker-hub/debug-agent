# Online-budget profile on hard-v2 subset (P0-3)

- date: 2026-12-27
- provider: official DeepSeek API (`https://api.deepseek.com`), `deepseek-flash`, `--parallel 1`
- subset: `evals/hard2_ab/subset.json` (12 tasks: 6 categories × 2, 6 hard + 6 medium; downgraded from 20)
- config: G4 defaults (`HB_PLAN=1 HB_VERIFY=1 HB_REFLECTION=1 HB_SAMPLES=1 HB_MODEL_ROUTING=0`) plus
  `HB_MAX_ROUNDS=9 HB_MAX_WEB_ROUNDS=9 HB_SOFT_DEADLINE=75 HB_HARD_DEADLINE=100`
  (simulating an online 17s/round × 9 rounds ≈ 153s budget constraint)
- probe: `h2_k03` passed 1/1 (6 rounds, 35,174 tokens, 17.6s) before the full run
- full run: `evals/hard2_ab_runs/20261227_103153` (n=12, 1 run)

## Comparison: wide-budget G4 vs online profile

| Group | Budget | Success | web | table | code | reasoning | crypto | file | Avg rounds | Avg tokens | Total tokens | Avg elapsed | Wall |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| G4 wide (`20261227_102421`) | default rounds/deadlines | **91.67% (11/12)** | 50% | 100% | 100% | 100% | 100% | 100% | 11.667 | 103,129.1 | 1,237,549 | 32.436s | 389.5s |
| Online profile (`20261227_103153`) | 9 rounds / 9 web / 75s soft / 100s hard | **83.33% (10/12)** | 50% | 100% | 50% | 100% | 100% | 100% | 10.583 | 89,916.6 | 1,078,999 | 32.492s | 390.2s |
| Delta | — | **−8.34pt** | 0 | 0 | −50pt | 0 | 0 | 0 | −9.3% | −12.8% | −12.8% | +0.17% | +0.18% |

Signals:

- Online profile: Plan 12/12 (model 9 / fallback 3); Verify 12 (revise 8 / pass 3 / invalid 1);
  Reflection 4 tasks / 6 attempts; `corrected_used=0`; samples 0; routing 0.
- Wide G4: Plan 12/12 (model 8 / fallback 4); Verify 12 (revise 10 / pass 2);
  Reflection 1 task / 1 attempt; `corrected_used=0`; samples 0; routing 0.
- Health (online profile): timeouts 0 / format_errors 0 / crashes 0.
- Failure categories (online profile): `model_refusal=2` (`h2_w03`, `h2_c01`); wide G4: `retrieval_miss=1` (`h2_w01`).
- Citations (online profile): cited 12/12 = 100%, average coverage 31.97%.

## Conclusion

Hard-v2 subset online-budget waterline is about **83.3%** (10/12, small n=12 sample).
Tightening the budget dropped success by 8.34pt (2 refusals) even though token usage fell 12.8%;
this indicates the difficulty includes a non-transferable compute/budget component, so wide-budget
scores must not be extrapolated online. The 100s hard deadline did not trigger timeouts in this run
because the official API was much faster per round than the online 17s/round assumption; under a real
17s/round × 9 ≈ 153s online profile, the 100s hard wall would trigger first and timeout rate would be
higher than observed here. Local/official-API elapsed times are not extrapolatable to the online proxy.