# Skill: Programming / Coding Harness Tasks

Use when the task asks for code, a function/algorithm, fixing a program, or a computed result requiring scripted execution.

1. **Inspect before coding.** Call `list_files` and `read_file` on provided files/tests. Identify the required language/version, entry point, input/output format, constraints, and sample tests. If the task is pure stdin/stdout without files, restate the input/output contract in one line before coding.
2. **Plan aloud (briefly) then implement.** Choose the simplest correct algorithm first; check time/space complexity against constraints. For large limits, prefer binary search / two pointers / prefix sums / DP / graph traversals over brute force. Handle edge cases explicitly: empty input, single element, duplicates, negatives, max values, overflow.
3. **Write code to a file with `write_file`** (keep the original structure, function names and naming when modifying existing code). For one-off calculations `run_python` is fine; for multi-line programs prefer a `.py`/`.cpp` file and run it.
4. **Run tests with `run_command`** (compiles/runs any command in the workspace, up to 30 s) or `run_python`:
   - Compile/run sample inputs and compare output **exactly** (including trailing spaces/newlines).
   - Add 3–6 edge tests and a small random brute-force comparator for algorithmic tasks when feasible.
   - If the task asks for a final answer rather than code, compute it with your script and return just the requested value.
5. **Debug systematically.** Read the full stderr/traceback or diff output; reproduce the smallest failing case; fix ONE bug per iteration; re-run samples + edge cases. Do not rewrite everything blindly.
6. **Environment notes:** Python 3.12 (`run_python`), with `sympy`, `numpy`, `PIL` available; `node` available. If a compiler (`g++`, `javac`) is missing, check with `run_command "where g++"` and use Python/Node or adapt as the task allows.
7. **Final answer:** obey the question's exact requested format. If it asks for code, return the complete code without markdown fences or extra explanation; if it asks for an output/value, return only that value. Before finishing, re-run the final version once after the last edit.