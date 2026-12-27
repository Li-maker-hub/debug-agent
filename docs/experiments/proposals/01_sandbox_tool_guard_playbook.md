# Skill: Programming / Coding Harness Tasks

## when_to_use
Use when the task asks for code, a function/algorithm, fixing a program, or a computed result requiring scripted execution.

## steps
1. Inspect before coding. Call `list_files` and `read_file` on provided files/tests. Identify the required language/version, entry point, input/output format, constraints, and sample tests. If the task is pure stdin/stdout without files, restate the input/output contract in one line before coding.
2. Plan briefly, then implement. Choose the simplest correct algorithm first; check time/space complexity against constraints. For large limits, prefer binary search / two pointers / prefix sums / DP / graph traversals over brute force. Handle edge cases explicitly: empty input, single element, duplicates, negatives, max values, overflow. For algorithm-heavy puzzles, load `use_skill('algorithm_puzzles')` before solving.
3. Write code to a file with `write_file` (keep original structure, function names, and naming when modifying existing code). For one-off calculations `run_python` is fine; for multi-line programs prefer a `.py`/`.cpp` file and run it.
   - Existing repo / bug-fix tasks: follow this edit loop: (a) read `README.md` and every source/test file involved; (b) run the failing test command first (`run_command` or `run_python` with unittest/pytest) and copy the exact failure; (c) locate the minimal defective function(s); (d) edit with `apply_patch` instead of rewriting whole files — use `path`+`old`+`new` for a small fragment, `dry_run=true` to preview, or a unified diff via `patch` for multi-hunk/multi-file changes; a conflict returns an error and writes nothing, so re-read the file and retry with exact context; (e) re-run the full test suite until green; (f) run the program's entry point and verify the requested output/format. Never modify test assertions or README rules to make tests pass; only change necessary source code.
4. Run tests with `run_command` or `run_python`:
   - Compile/run sample inputs and compare output exactly (including trailing spaces/newlines).
   - Add 3–6 edge tests and a small random brute-force comparator for algorithmic tasks when feasible.
   - If the task asks for a final answer rather than code, compute it with your script and return just the requested value.
5. Debug systematically. Read the full stderr/traceback or diff output; reproduce the smallest failing case; fix one bug per iteration; re-run samples and edge cases. Do not rewrite everything blindly.
6. Environment notes: `run_python` runs locally with the workspace Python; use portable Python or available compilers as allowed by the task. In strict mode, `run_python` has no network access and both `subprocess` and `multiprocessing` are blocked (no child processes/pools); use threads or pure-Python/NumPy computation, and use `web_search`/`web_fetch`/`crawl` for web access. `run_command` accepts one plain command without shell chaining or parent paths; use `run_python` for multi-step logic or file writing.
7. Final answer: obey the question's exact requested format. If it asks for code, return the complete code without Markdown fences or extra explanation; if it asks for an output/value, return only that value. Before finishing, re-run the final version once after the last edit.
8. When a sandboxed command or tool call fails, do not copy the error text as the answer; instead switch to a minimal standard-library Python script under the workspace, keep paths relative, avoid disallowed shell/network operations, and rerun to confirm the saved output before answering.

## completion_criteria
The program or script runs successfully on the provided samples and edge cases, the final answer matches the exact requested format, and any requested file artifact exists and was produced by the final code.

## exit_criteria
Stop once the tested result is ready and verified. If the environment lacks a required compiler/runtime or the input is incomplete, use a permitted alternative or report the concrete blocker honestly.

## anti_patterns
- Do not write or edit code without inspecting the workspace and input contract first.
- Do not leave a file unexecuted or claim tests passed without running them.
- Do not rewrite the whole program blindly or add unrequested dependencies.
- Do not paste sandbox/permission/tool error messages as the final answer, and do not retry the same blocked command unchanged; simplify to a safe standalone computation instead.
