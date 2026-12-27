# Web search provider probe (zero-token, 2026-12-27)

Purpose: check whether the real-internet **search path** works at all, without spending any
LLM tokens. This is a reachability probe, **not** an internet task-accuracy score —
`evals/live_web/` remains draft/unrun and its task success rate stays **N/A**.

Method: call `dsh.providers` directly (`baidu_search`, `bing_search`, `so360_search`,
`toutiao_search`, `wikipedia_search`) with two representative queries taken from the
live_web draft topics (no model call, 0 tokens):

- `zh_lw01`: 国务院办公厅关于2026年部分节假日安排的通知
- `en_lw02`: FOMC statement October 28 2026 target range federal funds rate

Raw data: `web_provider_probe_20261227.json`.

## Result (run 2, persisted)

| provider | zh_lw01 (n / s) | en_lw02 (n / s) | notes |
|---|---|---|---|
| baidu | 3 / 1.87s | 7 / 1.94s | top hits are the official pages: `gov.cn/.../content_7047090.htm`, `federalreserve.gov/.../monetary20261028a.htm` |
| bing | 0 / 1.22s | 0 / 1.21s | empty results |
| so360 | 0 / 1.20s | 0 / 1.19s | empty results |
| toutiao | 0 / 1.03s | 0 / 0.99s | run 1 returned 6/6 (zh snippet was the full notice text; en results were noise e.g. "Cathay Bank") → unstable, 6 → 0 |
| wikipedia | 0 / 8.06s | 0 / 8.04s | 8s timeout, unreachable |

`_PROVIDER_STATE` after the run: `baidu_ok=2, baidu_fail=0, baidu_last_captcha=False`.

## Reading

1. **The network is not the blocker.** Baidu works and returns the exact official pages
   that live_web tasks ask about (including the FOMC statement URL used as lw02's source).
   live_web was not run because the evaluation API balance ran out (HTTP 402, 2026-12-27),
   not because search is unavailable.
2. **Provider redundancy is thin.** Of five providers only Baidu is stable; bing/so360 return
   empty, Wikipedia times out, Toutiao is unstable (6→0 between two runs, noisy on English).
   A real live-web run would therefore lean on a single provider — a single point of failure.
3. **What this does not show.** It says nothing about multi-hop retrieval accuracy, page
   fetching under anti-bot walls, answer formatting from web evidence, or end-to-end task
   success. Those remain **N/A** until the live_web set is frozen and run with a funded key.
