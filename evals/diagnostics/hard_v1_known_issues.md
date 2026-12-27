# hard-v1 known issues（非冻结评分依据）

> 本文件仅记录 `evals/hard/` 的已知题面/GT 争议，**不修改冻结卷、不改变冻结评分口径**。
> 审计工具：`scripts/answer_audit.py`；自动报告见 `evals/diagnostics/answer_audit_hard_v1_*.{md,json}`。

## suspect（自动复算/文本矛盾检出）

1. **h_t05**（table, numeric tol=0.05）
   - 冻结答案：`14.25`
   - 文件事实：`data/roster.csv` 中 `陈岚` 对应楼宇 `B1`；`data/meters.csv` 剔除 `estimated` 后 B1 2022 合计 `1674`、2023 合计 `1734`。
   - 按 `data/README.md` 公式 `(1734-1674)/1674*100 = 3.58`，与冻结 `14.25`（draft 误写“陈岚→B2，2022=1495，2023=1708”）矛盾。
   - 结论：GT 疑错，复核前不在 A/B/错题归因中作为可靠真值使用。

2. **h_k04**（crypto, exact）
   - 冻结答案：`SILVER RIVER GATE`
   - draft 同时写“列换位 key=DARK 加密 SILVER RIVER GATE→IRETSEVAVIGLRRE…逆向解密后逐词反转得 SILVER RIVER GATE”；若按题面“逐词反转”，反转结果应为 `ETAG REVIR REVILS`，与所给答案相同于“反转前明文”，操作语义自相矛盾。
   - 结论：GT/题面存在歧义，复核前不作为可靠真值使用。

## unverifiable（人工复核项，非 suspect）

- 自动脚本无法由简单算式完全复算的少量数值/文本条目以 `unverifiable` 列出，详见对应 JSON 报告的 `unverifiable_ids`，不纳入 suspect 口径。

## 硬约束

- `evals/hard/` 冻结文件保持不变；本文件与 `answer_audit` 报告仅作诊断记录。