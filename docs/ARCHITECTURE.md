# Architecture and operating model

This document describes the current unified command-line agent after Phase 5 and
Phase 6 refactors. The public entry points stay `agent.py`, `dsh.loop.AgentLoop`
and `dsh.loop.run_agent`; Phase 6 splits only move implementation code into
phase mixins and contract submodules and keep compatibility re-exports.

## Request flow: Plan -> Execute -> Verify -> Gate

```text
agent.py CLI (fixed 6-arg protocol, base_url/key/prompt from runner)
  |
  v
AgentLoop.prepare()
  - DecisionRecorder.score_task()        -> complexity label + budgets
  - discover_model() + model_route()     -> active model (HB_MODEL_ROUTING off by default)
  - derive_output_contract()             -> deterministic OutputContract fallback
  - WorkingMemory / evidence digest      -> evidence store + skill index
  |
  v
Plan
  --resolve_output_contract() -> optional model contract call (CONTRACT_PROMPT)
  --maybe_build_plan()        -> HB_PLAN medium/hard, PLAN_PROMPT or deterministic fallback
                               -> numeric guardrail -> plan_block injected into prompt
  |
  v
Execute (research loop, bounded rounds / soft+hard deadlines)
  --run_step()
      -> _call_llm() with tool schemas
      -> DSML recovery + parse_tool_arguments
      -> execute_tool_calls(): web_search/fetch, browser, run_python (strict sandbox),
         run_command/read/list/apply_patch ...
      -> append tool messages, trim/compress/collapse old outputs
      -> WorkingMemory evidence store, coverage feedback, tool-failure hints
      -> direct answer or candidate collection
  |
  v
Finalize
  --submit_gate(): output contract, validate_answer, citations/evidence overlap,
                   uncertainty handling; finalizer structured JSON with
                   FINALIZER_PROMPT / compact or length retry fallback
  --finalize()  -> pending images/fallback answer resolution
  |
  v
Verify
  --run_verify_phase(): HB_VERIFY, medium/hard or warnings/gate-retry triggers
      -> VERIFIER_PROMPT (verifier_v6)
      -> apply_verify_guard(): revise only with validated corrected OR direct
         evidence/task contradiction; insufficient evidence -> pass + warning;
         revise without corrected keeps candidate and skips reflection
      -> optional _reflection_after_verify() only when a real revise is actionable
  |
  v
Refusal rescue (after verify, before gate)
  --run_refusal_rescue(): HB_REFUSAL_RESCUE default on; only if candidate is a pure
      abstention AND evidence_count() > 0; one tool-less call
      (max_tokens=2048, timeout<=20s, temperature=0, tool_choice=none,
       thinking disabled, budget<6s -> skipped_budget)
      -> strict JSON {answer, evidence_ids, reason}
      -> accept only if validate_answer(allow_uncertain=False) passes, answer is not
         a refusal, and evidence IDs exist; else keep original refusal
      -> gate_report.refusal_rescue={triggered, accepted, rescued_answer, reason}
  |
  v
Gate
  --run_final_gate(): final validation/retry/fallback and citation/evidence
     coverage report; HB_RESULT three-line output contract
  |
  v
_copy_debug_artifacts() + _collect_outputs() -> trace/summary/evidence_store
```

## `dsh/` module map (after T16/T17)

| Module | Responsibility |
|---|---|
| `agent.py` | Thin CLI facade; parses runner arguments and prints `<hb_result>` fields. |
| `dsh/loop.py` | Public `AgentLoop` (core `prepare`/`run`/debug copy/outputs) + `run_agent` Best-of-N coordinator; re-exports `RunState` and tool helpers for compatibility. |
| `dsh/state.py` | `RunState` dataclass and `_new_finalization_stats` / `_new_gate_report` defaults. |
| `dsh/phases/plan.py` | `PlanPhaseMixin`: output contract resolution, plan building, candidate warnings, round-cap extension. |
| `dsh/phases/research.py` | `ResearchPhaseMixin` + DSML parsing, tool-call execution, output compression/collapse/trim helpers. |
| `dsh/phases/finalize.py` | `FinalizePhaseMixin`: gate submission, finalizer calls/fallbacks, finalization stats, pending images. |
| `dsh/phases/verify.py` | `VerifyPhaseMixin`: verifier v6 call/guard and reflection path. |
| `dsh/phases/gate.py` | `GatePhaseMixin`: refusal rescue (post-verify/pre-gate), final gate retry, unresolved fallbacks, finish gate. |
| `dsh/agent_contract.py` | Compatibility re-export layer for the original public contract API. |
| `dsh/output_contract.py` | `OutputContract`, `derive_output_contract`, `contract_needs_model`, `normalize_cjk_variants`. |
| `dsh/answer_gate.py` | `validate_answer`, numeric/arrow checks, `answer_evidence_overlap`, JSON schema and task-constraint helpers. |
| `dsh/uncertainty.py` | `classify_uncertainty_state`, `evidence_supports_uncertainty`, placeholder/refusal helpers. |
| `dsh/tool_result.py` | `classify_tool_result`, `failure_statuses_are_source_only`, model/finalizer payload parsers, `task_requires_tool`. |
| `dsh/contract_text.py` | Shared format/numeric/arrow regex helpers, `is_numeric_like`, CJK translation table, `split_requested_fields`. |
| `dsh/plan_verify.py` | Pure planner/verifier/reflection/sample/routing decision helpers and env switches. |
| `dsh/answer.py` | Answer cleaning, citations/extraction, evidence overlap helper, fallback and tool-error checks. |
| `dsh/memory.py` | Working memory, evidence store, coverage/digest reports. |
| `dsh/decision.py` | Task scoring, budgets, `DecisionRecorder`, round-cap evidence extension. |
| `dsh/model.py` | OpenAI-compatible model calls, timeout/budget handling, telemetry, sanitized errors. |
| `dsh/prompts.py` | System/planner/verifier/finalizer/contract prompt templates. |
| `dsh/skills.py` | Skill registry, prompt index, on-demand playbook loading and lint-friendly skill metadata. |
| `dsh/tools.py`, `dsh/workspace.py`, `dsh/sandbox.py`, `dsh/fetching.py`, `dsh/browser.py`, `dsh/net.py`, `dsh/providers.py` | Tool executor and safety boundaries (strict sandbox audit hook, path/SSRF checks, fetch providers, browser, patch). |
| `dsh/trace.py`, `dsh/config.py`, `dsh/textutil.py` | Trace writer, env-backed Settings/logging, text utilities. |

## `HB_*` switch table

| Switch | Default | Effect | Fallback / disable |
|---|---|---|---|
| `HB_MODEL` | `deepseek-v4.1-flash` | Active model passed to runner (`HB_PROMPT` can replace prompt). | Runner argument/model list decides; `HB_MODEL_SMALL`/`HB_MODEL_LARGE` default to base model. |
| `HB_MODEL_ROUTING` | `0` | Enable per-difficulty model/budget routing (hard gets bonuses). | `0` keeps base model; bonus envs `HB_ROUTED_HARD_TIME_BONUS=20`, `HB_ROUTED_HARD_ROUND_BONUS=2`. |
| `HB_PLAN` | unset (medium/hard on) | Explicit `1/0` forces planner on/off; unset enables for medium/hard with deterministic fallback. | `HB_PLAN=0`; planner failures fall back to `fallback` plan. |
| `HB_VERIFY` | `1` | Enable verifier phase for medium/hard/warnings/gate-retry. | `HB_VERIFY=0` disables globally. |
| `HB_VERIFY_REVISE_GUARD` | `1` | v6 guard: revise only with validated `corrected` or direct evidence/task contradiction; evidence-insufficient -> pass+warning; no-corrected revise skips reflection. | `0` restores legacy fail-closed revise/reflection behavior. |
| `HB_REFLECTION` | `1` | Enable reflection after actionable verify revise. | `HB_REFLECTION=0`; `HB_REFLECTION_MAX_ATTEMPTS` default 2 (clamped 1-2). |
| `HB_SAMPLES` | unset (hard 3, others 1) | Override Best-of-N sample count (clamped 1-5). | Unset uses hard=3/other=1; `HB_SAMPLES=1` disables multi-sample. |
| `HB_SAMPLES_SCOPE` | `all` | Scope of an explicit `HB_SAMPLES` override: `all` keeps historical behavior (all tasks); `hard` applies the override only to hard tasks, others stay 1 (G5 hard-only = 6×3 + 6×1 = 24 slots). | Unset/`all` legacy; with `HB_SAMPLES` unset scope has no effect (hard 3 / others 1). |
| `HB_REFUSAL_RESCUE` | `1` | Post-verify/pre-gate refusal rescue: one tool-less call when candidate is a pure refusal placeholder and evidence exists; accepts only validated non-refusal answer with valid evidence IDs. | `HB_REFUSAL_RESCUE=0` skips rescue (records reason `disabled`) and keeps original candidate. |
| `HB_EVIDENCE_STORE` | `1` | Structured evidence store with IDs/fields and `evidence_store.json`. | `0` restores legacy digest/no-store behavior. |
| `HB_CITATIONS` | `1` | Automatic/direct-path evidence citations. | `0` disables automatic citation injection. |
| `HB_CITE_RECALL` | `1` | Relaxed evidence matching (key-token >=60% with >=2 tokens, numeric/URL hit, conservative aggregates). | `0` restores strict all-token boundary matching. |
| `HB_MAX_ROUNDS` / `HB_MAX_WEB_ROUNDS` | `16` / `16` | Base round caps before task budgets/route bonuses. | Lower via env; task budgets clamp effective caps. |
| `HB_SOFT_DEADLINE` / `HB_HARD_DEADLINE` | `125` / `166` s | Soft wrap-up deadline / hard wall clock budget from process start. | Env override; route hard task may add time bonus. |
| `HB_STRICT_SANDBOX` | `1` | Local `.py` scan + audit hook path restriction for `run_python`. | `HB_STRICT_SANDBOX=0` disables strict hook; `HB_ALLOW_EXTERNAL_PATHS=1` allows external paths. |
| `HB_BROWSER` / `HB_BROWSER_EXECUTABLE` | `1` / unset | Playwright headless browser tool; optional executable path; missing package degrades gracefully. | `HB_BROWSER=0` disables tool. |
| `HB_BROWSER_FALLBACK` | `1` | `web_fetch` browser fallback on HTTP 403/412/451 or short JS-shell HTML: renders via `BrowserService.open`, marks `fallback=browser`, max 2/task, skips if remaining <15s, reuses protocol allowlist + `is_private_host`; failures preserve original error. | `HB_BROWSER_FALLBACK=0` disables fallback. |
| `HB_SEARCH_DISABLE_PROVIDERS` | empty | Comma-separated search provider plugins to skip in fanout (`skill_search`/`plugin_search_jobs`). | Unset enables all trusted/available providers. |
| `HB_PROVIDER_COOLDOWN_S` | `100` | Generic provider health cooldown after >=2 consecutive failures or captcha (clamped 5-600s); cooled providers are skipped in primary/round-2 fanout. | Env override; health resets per fetch provider state. |
| `HB_SEARCH_QUERY_DEGRADE` / `HB_QUERY_DEGRADE` | `1` | Empty or low-relevance (<2 lexical hits) `web_search` retries once with simplified query (strip quotes/punctuation; <=24 CJK chars or <=6 words). | `0` disables the single degraded retry. |
| `SEARXNG_URL` / `BRAVE_API_KEY` / `TAVILY_API_KEY` | unset | Optional search provider config: SearXNG comma-separated instance override (default 3 public instances + 120s failure cooldown); Brave/Tavily keys enable optional providers, missing keys skip without requests/errors/retries. | Unset search keys mean optional providers are gracefully skipped; SearXNG defaults to public instance list. |
| `HB_APPLY_PATCH` | `1` | Workspace `apply_patch` tool (dry-run/atomic rollback). | `HB_APPLY_PATCH=0` disables. |
| `HB_SKILLS_DIR` / `HB_PROVIDER_ALLOWLIST` / `HB_ALLOW_UNTRUSTED_PROVIDER_PLUGINS` | built-in skills / empty / `0` | Skill directory, provider allowlist, untrusted provider plugin gate. | Defaults restrict to trusted registry; explicit env required for plugins. |
| `HB_AGENT_DEBUG_DIR` / `HB_AGENT_LOG` | unset | Copy trace/summary/evidence store to debug dir; agent log path. | Unset writes only standard run trace path. |
| `HB_ASSET_BASE_URL` / `HB_SANDBOX_SITE_PACKAGES` | empty | Asset downloads and extra sandbox import paths. | Empty means local/no extra site-packages. |

## Search / fetch pipeline (T1-T5)

- `web_search` fans out available providers (core `baidu`, `bing`, `so360`, `toutiao`, `wikipedia` plus trusted plugin providers `searxng_search`, `seznam_search`, `duckduckgo_search`, `bing_news_rss`, `google_news_rss`, optional `brave_search`/`tavily_search` when their API key env exists), skipping cooled/disabled/missing-key sources. Health records `ok/fail/empty/captcha/timeout`; `merge_search_results` deduplicates canonical URLs, annotates multi-source `sources` while keeping `source`, and ranks by lexical relevance plus official-domain authority bonus. If merged results are empty or have <2 lexical hits, round-2 fallbacks run and then one simplified-query retry may run.
- `web_fetch` checks private-host/protocol rules first, then HTTP status. On 403/412/451 (after `_check_fetch_status`) or a 200 short script-dominated shell (`__NEXT_DATA__`/`ytInitialData`/`window.__INITIAL_STATE__`/`<script`), it may call the existing headless browser renderer under `HB_BROWSER_FALLBACK`; output keeps the standard `URL/HTTP/Title/Saved/Full length` format plus `fallback=browser reason=...`, is truncated by `max_chars`, and falls back to the original error when browser is unavailable or rendering fails.

## Cost and budget model (measured, not extrapolated)

All model runs below use the official DeepSeek API `deepseek-flash` with
`--parallel 1`; local/official API latency is **not** extrapolated to online serving.

| Suite / config | n | Success | avg rounds | Avg tokens / total tokens | Avg elapsed (official API) |
|---|---:|---:|---:|---:|---:|
| heldout-v2 (after proposal 02, `20261227_121550`) | 120 | 118/120 = 98.33% | 3.60 | 11,310.4 / 1,357,246 | 4.152s |
| heldout-v2 P1-1 regression repeat 1 (`20261227_140935`) | 120 | 117/120 = 97.50% | 3.525 | 11,173.5 / 1,340,823 | 4.302s |
| heldout-v2 P1-1 regression repeat 2 (`20261227_142225`) | 120 | 117/120 = 97.50% | 3.5 | 10,978.7 / 1,317,442 | 3.719s |
| OOD (after proposal 02, `20261227_122456`) | 36 | 36/36 = 100% | 3.694 | 11,852.8 / 426,699 | 4.551s |
| OOD P1-1 regression (`20261227_141933`) | 36 | 36/36 = 100% | 3.75 | 12,095.6 / 435,440 | 4.515s |
| hard-v2 calibration 1 (G1 draft) | 42 | 38/42 = 90.48% | 8.86 | 52,139.5 / 2,189,860 | 22.79s |
| hard-v2 calibration 2 (frozen) | 42 | 37/42 = 88.10% | 19.62 | 174,103.3 / 7,312,338 | 52.51s |
| hard2_ab G1 baseline | 12 | 12/12 = 100% | 13.333 | 108,459.3 / 1,301,512 | 25.999s |
| hard2_ab G4 v6 (calibrated) | 12 | 10/12 = 83.33% | 12.833 | 115,424.6 / 1,385,095 | 31.214s |
| hard2_ab G4 v7 (calibrated + refusal rescue) | 12 | 11/12 = 91.67% | 13.417 | 118,474.2 / 1,421,691 | 30.692s |
| hard2_ab online tight profile | 12 | 10/12 = 83.33% | 10.583 | 89,916.6 / 1,078,999 | 32.492s |
| hard2_ab G5 Best-of-N=3 (hard-only, `HB_SAMPLES_SCOPE=hard`) | 12 (6 hard×3 + 6 medium×1 = 24 slots) | 11/12 = 91.67% (hard 6/6, medium 5/6) | 11.0 | 95,776.2 / 1,149,314 | 64.788s (wall 777.7s; hard 99.865s ≈ 3.1× G4 v7) |

G5 note: explicit `HB_SAMPLES=3` with `HB_SAMPLES_SCOPE=hard` enables 3 samples only on the 6 hard tasks and keeps the 6 medium tasks at 1 (24 slots; `samples_total=18` counts only the 6×3 multi-sample tasks). Full run `evals/hard2_ab_runs/20261227_135533` completed without 402. History: the earlier run `20261227_123218` set explicit `HB_SAMPLES=3` without `HB_SAMPLES_SCOPE` (legacy `all` scope), so all 12 tasks got 3 samples (36 slots) and the last 3 tasks hit HTTP 402; that partial run is kept only as history. Latest model regression runs: see README score table. Official/local API latency is not extrapolated to online serving.

Budget levers: round caps + soft/hard deadlines + task complexity budgets + planner
numeric guardrail + evidence compression; token costs are dominated by long
research/finalizer traces on hard-v2 (avg 174k tokens per task in calibration 2).

## Evaluation suites

| Suite | Frozen? | Size | Notes |
|---|---|---:|---|
| `evals/heldout/` | yes | 120 | heldout-v2; manifest checked in `check.ps1`. |
| `evals/ood/` | yes | 36 | out-of-distribution; manifest checked. |
| `evals/hard/` | yes | 42 | hard-v1; GT known issues documented in `evals/diagnostics/hard_v1_known_issues.md` (2 suspects `h_t05`, `h_k04`), not silently changed. |
| `evals/hard2/` | yes | 42 | hard-v2; 1 audit suspect `h2_k04`; do not edit frozen files (hard-v3 if ever needed). |
| `evals/hard2_ab/` | read-only subset | 12 | 6 categories × 2, 6 hard + 6 medium; used for calibration A/B, G4/G5/online profile. |
| `evals/diagnostics/` | reports | — | audit, failure miner, verifier revise audit/probe, online profile, known issues. |
| `evals/live_web/` | **draft (not frozen)** | drafted | Human verification pending; remains draft until owner signs off. |

## Known limitations

- Strict sandbox is a local Python audit-hook/blacklist guard for accidental
  misuse, not a container security boundary; true isolation needs containers or
  restricted users.
- Local OCR (`skills/attachment_clues/rec.onnx`) requires the release asset and
  onnxruntime; optional PDF table extraction prefers pdfplumber and falls back to
  pypdf coordinate clustering or a plain-text hint.
- Historical logs/scores from internal experiment directories are not shipped
  verbatim; only committed diagnostics and reports are reproducible.
- Official API latency is much faster than an online 17s/round profile; online
  tight-budget conclusions must be re-measured in the target serving environment.
- hard-v1/hard-v2 have small known GT suspects; do not treat a single suspect
  miss as a model regression without reading the audit reports.