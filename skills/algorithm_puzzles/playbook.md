# Skill: Algorithm Puzzles

## when_to_use
Use when a task asks for an algorithmic solution, graph/shortest-path result, combinatorial optimization, heavy search, or a computed answer that needs a verified program.

## steps
1. Inspect the input scale and structural properties first: value ranges, ordering or monotone edges, small weights, chains/DAG parts, duplicates, and the time budget. Pick an algorithm that fits the available tool timeout; prefer the straightforward algorithm named or implied by the prompt before speculative optimizations.
2. For graph problems with negative edges, inspect the negative-edge subgraph first. If there is a complete `v -> v+1` chain from `S` to `T` (for example a check prints `full chain True` or a chain sum), compute that `S -> T` chain sum once and use it as a candidate answer only after confirming it is consistent with the prompt's stated constraints. 实现结果与题面矛盾时，先检查输入解析（边方向/权重重排/重复边/整数溢出），不得忽略矛盾；也不得用诊断中间值（reduced-edge weight、min/max bound）替代链和。
3. Otherwise run a proper shortest-path algorithm (Johnson potentials / SPFA / Bellman-Ford) and reconstruct the `S -> T` path to verify the total weight. Never answer with an intermediate or partial value (timeout, manual cutoff, non-converged loop, or a failed cycle guard).
4. For brute-force or heavy computation, first run a short 1–2 second pilot to measure iterations per second, estimate total time from the task's stated scale, then decide whether to run once (using the tool timeout) or split into chunks whose progress is saved to a workspace file and resumed. Never impose an arbitrary low loop cap below the task's stated or pilot-estimated scale; let the tool timeout be the stop condition, and on timeout resume from saved progress or shrink the chunk range instead of switching blindly to an untested approach.
5. Write the solver to a workspace file when the task asks for code or a durable script, execute it, and add concrete tests or a small brute-force comparator for edge cases. If a required `solve.py`/`answer.txt`-style output is requested, actually run the script and verify the output file before answering; never just write an unrun script at the last round.
6. When printing a long result, verify its length first and output the complete requested value or write it to a workspace file; do not copy a truncated preview.

## completion_criteria
The requested algorithm or value is computed by executed code, the solver output is verified against the prompt's stated constraints and sample/edge cases, and any required output file exists and contains the complete result.

## exit_criteria
Answer as soon as the algorithm result is verified and fits the requested output format. If the input is genuinely under-specified or the solver proves no valid result exists, report that honestly instead of guessing.

## anti_patterns
- Do not hand-wave a graph answer or return a diagnostic intermediate value (reduced-edge weight, min/max bound); if executed output conflicts with the prompt's stated constraints, diagnose input parsing (edge direction, weight reordering, duplicate edges, integer overflow) instead of bypassing the check.
- Do not hard-code an arbitrary iteration cutoff far below the task's stated scale, and do not answer from a timed-out or non-converged run.
- Do not leave a required script unexecuted or submit a sliced preview of a long result.