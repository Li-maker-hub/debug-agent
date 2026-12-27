# Verifier revise audit — 20261227_115752

- run_dir: `evals\hard2_ab_runs\20261227_102421`
- answers: `evals\hard2_ab\answers.jsonl`
- tasks: 12; final correct: 11/12
- verify revise: 10; false-harm (revise but candidate correct): **9**; corrected_used: 0

| id | 类别/难度 | verify 时候选 | 候选真判分 | 最终答案 | verdict | 是否误伤 | corrected | issues |
|---|---|---|---|---|---|---|---|---|
| h2_w01 | web/hard | `无法确定` | 错 | `S2:GO4PK:4` | revise | 否 | 否 | candidate returns 无法确定/refusal while digest contains the effective NOTICE and S2 seal rules (evidence available) |
| h2_w03 | web/medium | `S2:YMOKSQUWSK0BRWGY4MYG8OFT:18` | 对 | `S2:YMOKSQUWSK0BRWGY4MYG8OFT:18` | pass | 否 | 否 |  |
| h2_t01 | table/hard | `S2:MEURWOF5ZPZ:8` | 对 | `S2:MEURWOF5ZPZ:8` | revise | 是 | 否 | evidence digest truncated/insufficient: raw table rows and rule contents not fully shown (e.g. rules.json cut at "versions":), can |
| h2_t03 | table/medium | `S2:5TZKVKYL:6` | 对 | `S2:5TZKVKYL:6` | revise | 是 | 否 | insufficient evidence digest to independently verify candidate: rules.json/NOTICE.md/_seal/RULE.md excerpts and script code are tr |
| h2_c01 | code/hard | `S2:AMEK04TF8OFT:9` | 对 | `S2:AMEK04TF8OFT:9` | revise | 是 | 否 | digest shows failed check: 'Tool failures: run_python=sandbox_blocked'; digest contains ellipsis '……' so full evidence is not veri |
| h2_c03 | code/medium | `S2:4MOE8BOF:6` | 对 | `S2:4MOE8BOF:6` | revise | 是 | 否 | insufficient evidence digest: F2/S2 rules (E10,E14) and verification outputs (E9,E19) are truncated, so the seal string cannot be  |
| h2_r01 | reasoning/hard | `S2:DFHYCOK:5` | 对 | `S2:DFHYCOK:5` | revise | 是 | 否 | digest shows failed tool check: run_command=sandbox_blocked |
| h2_r03 | reasoning/medium | `S2:GFXEGQG:5` | 对 | `S2:GFXEGQG:5` | revise | 是 | 否 | digest shows failed tool execution: "Tool failures: run_command=parse_or_execution_error"; cannot independently verify seal from i |
| h2_k01 | crypto/hard | `OZMGVIM SROO HVEVM` | 对 | `OZMGVIM SROO HVEVM` | pass | 否 | 否 |  |
| h2_k03 | crypto/medium | `ROBRAH YEK EULB` | 对 | `ROBRAH YEK EULB` | revise | 是 | 否 | digest does not include contents of _layer/RULE.md, so the required post-processing cannot be independently verified; candidate ma |
| h2_f01 | file/hard | `S2:DTM5YFHOZPW1ICCERPMWZSG3IPJOZPVCRAF8IFG:29` | 对 | `S2:DTM5YFHOZPW1ICCERPMWZSG3IPJOZPVCRAF8IFG:29` | revise | 是 | 否 | insufficient evidence digest: FORMAT_NOTICE/RULE contents and raw log rows are truncated, so sealed output cannot be independently |
| h2_f03 | file/medium | `S2:YB04DS:4` | 对 | `S2:YB04DS:4` | revise | 是 | 否 | insufficient evidence digest to independently verify candidate: E1 truncated (disk listing cut off), E2/E3 service-config outputs  |

## 说明

- `false_harm` = verifier 判 revise 且 verify 时候选答案按冻结 gold 判分正确；这是本审计要消除的误伤。
- `candidate` 默认取 summary.answer；若发生过 reflection 且 verify issues 指向拒答，则依据 issue 还原 verify 前的拒答候选，并在 JSON 的 `candidate_source` 标明来源。
- 本报告只读冻结答案，不修改任何评测集。
