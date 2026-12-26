"""Tests for evals/run_heldout.py helpers without external network calls."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
EVALS_DIR = REPO_ROOT / "evals"
for p in (EVALS_DIR, EVALS_DIR.parent / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import replay_model as rm_model  # noqa: E402
import run_heldout as rh  # noqa: E402


class RunHeldoutHelperTests(unittest.TestCase):
    def test_parse_hb_result_valid_and_invalid(self):
        stdout = 'log line\n<hb_result>\n{"answer": "42", "outputs": [], "trace": "t.jsonl"}\n</hb_result>\n'
        data, err = rh.parse_hb_result(stdout)
        self.assertEqual(err, "")
        self.assertEqual(data["answer"], "42")
        self.assertIsNone(rh.parse_hb_result("no envelope")[0])
        self.assertIsNone(rh.parse_hb_result("<hb_result>{bad json}</hb_result>")[0])
        self.assertIsNone(rh.parse_hb_result("<hb_result>[]</hb_result>")[0])

    def test_workspace_files_and_reject_escape(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            rh.write_workspace_files(ws, {"site/a/index.html": "<p>ok</p>", "data.csv": "a,b\n1,2\n"})
            self.assertEqual((ws / "site" / "a" / "index.html").read_text(encoding="utf-8"), "<p>ok</p>")
            self.assertTrue((ws / "data.csv").is_file())
            with self.assertRaises(ValueError):
                rh.write_workspace_files(ws, {"../escape.txt": "bad"})
            with self.assertRaises(ValueError):
                rh.write_workspace_files(ws, {str(ws / "abs.txt"): "bad"})

    def test_trace_rounds_and_debug_telemetry(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            trace = root / "agent_trace.jsonl"
            trace.write_text(
                "\n".join([
                    json.dumps({"role": "user", "content": "q"}),
                    json.dumps({"role": "assistant", "content": "a1"}),
                    json.dumps({"role": "tool", "content": "t"}),
                    json.dumps({"role": "assistant", "content": "a2"}),
                ]),
                encoding="utf-8",
            )
            self.assertEqual(rh.count_assistant_rounds(trace), 2)
            self.assertIsNone(rh.count_assistant_rounds(root / "missing.jsonl"))

            debug = root / "debug"
            debug.mkdir()
            (debug / "summary_100000_abcdef.json").write_text(
                json.dumps({
                    "llm_calls": [
                        {"phase": "research", "prompt_tokens": 100, "completion_tokens": 20},
                        {"phase": "contract", "prompt_tokens": 50, "completion_tokens": 5},
                    ],
                    "contract_source": "model",
                    "gate": {"ok": True, "used_fallback": False, "submission_blocked": False, "reasons": []},
                }),
                encoding="utf-8",
            )
            tele = rh.read_debug_telemetry(debug)
            self.assertEqual(tele["tokens"], 175)
            self.assertEqual(tele["contract_source"], "model")
            self.assertEqual(tele["model_calls"], 2)
            self.assertEqual(tele["contract_calls"], 1)
            self.assertEqual(tele["gate"]["ok"], True)
            self.assertIsNotNone(tele["summary_file"])

            missing = rh.read_debug_telemetry(root / "no-debug")
            self.assertIsNone(missing["tokens"])
            self.assertIsNone(missing["contract_source"])
            self.assertIsNone(missing["contract_calls"])
            self.assertIsNone(missing["model_calls"])
            self.assertIsNone(missing["gate"])

    def test_mask_base_url_and_task_selection(self):
        self.assertEqual(
            rh.mask_base_url("https://user:pass@example.test:8443/v1?api_key=secret#frag"),
            "https://example.test:8443/v1",
        )
        tasks = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
        self.assertEqual([t["id"] for t in rh.select_tasks(tasks, "c,a")], ["a", "c"])
        self.assertEqual([t["id"] for t in rh.select_tasks(tasks, None, 2)], ["a", "b"])

    def test_run_one_task_with_replay_model(self):
        responses = [{
            "content": "hello",
            "usage": {"prompt_tokens": 12, "completion_tokens": 2, "total_tokens": 14},
        }]
        task = {
            "id": "smoke_1",
            "category": "reasoning",
            "prompt": "Reply with the word hello.",
            "files": {"notes/info.txt": "unused fixture\n"},
        }
        with tempfile.TemporaryDirectory() as td:
            run_dir = Path(td) / "run"
            with rm_model.ReplayModelServer(responses) as server:
                result = rh.run_one_task(
                    task,
                    base_url=server.base_url,
                    api_key="test-key",
                    model="mock-model",
                    run_dir=run_dir,
                    timeout_s=45.0,
                )
            self.assertEqual(result["id"], "smoke_1")
            self.assertEqual(result["category"], "reasoning")
            self.assertTrue(result["hb_result_valid"], result.get("error"))
            self.assertEqual(result["answer"], "hello")
            self.assertFalse(result["timed_out"])
            self.assertEqual(result["exit_code"], 0)
            self.assertIsInstance(result["rounds"], int)
            self.assertGreaterEqual(result["rounds"], 1)
            self.assertEqual(result["tokens"], 14)
            self.assertEqual(result["contract_calls"], 0)
            self.assertEqual(result["model_calls"], 1)
            self.assertIsInstance(result["gate"], dict)
            self.assertTrue((run_dir / "raw" / "smoke_1" / "result.json").is_file())
            row = rh.prediction_row(result)
            self.assertEqual(
                set(row),
                {
                    "id", "category", "answer", "rounds", "tokens", "elapsed_s",
                    "exit_code", "timed_out", "hb_result_valid", "gate", "contract_source",
                    "contract_calls", "model_calls",
                },
            )


    def test_main_writes_predictions_meta_and_metrics(self):
            responses = [{
                "content": "hello",
                "usage": {"prompt_tokens": 12, "completion_tokens": 2, "total_tokens": 14},
            }]
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                tasks_path = root / "tasks.jsonl"
                answers_path = root / "answers.jsonl"
                tasks_path.write_text(
                    json.dumps({
                        "id": "main_smoke",
                        "category": "reasoning",
                        "prompt": "Reply with the word hello.",
                        "files": {"sub/readme.txt": "ok"},
                    }) + "\n",
                    encoding="utf-8",
                )
                answers_path.write_text(
                    json.dumps({
                        "id": "main_smoke",
                        "category": "reasoning",
                        "answer": "hello",
                        "grader": "exact",
                    }) + "\n",
                    encoding="utf-8",
                )
                runs_root = root / "runs"
                stdout = io.StringIO()
                with rm_model.ReplayModelServer(responses) as server, contextlib.redirect_stdout(stdout):
                    base_url = server.base_url
                    rc = rh.main([
                        "--tasks", str(tasks_path),
                        "--answers", str(answers_path),
                        "--runs-root", str(runs_root),
                        "--base-url", base_url,
                        "--api-key", "test-key",
                        "--model", "mock-model",
                        "--parallel", "1",
                        "--limit", "1",
                        "--timeout", "45",
                    ])
                self.assertEqual(rc, 0, stdout.getvalue())
                run_dirs = list(runs_root.iterdir())
                self.assertEqual(len(run_dirs), 1)
                run_dir = run_dirs[0]
                self.assertTrue((run_dir / "predictions.jsonl").is_file())
                self.assertTrue((run_dir / "metrics.json").is_file())
                self.assertTrue((run_dir / "run_meta.json").is_file())
                self.assertTrue((run_dir / "raw" / "main_smoke" / "result.json").is_file())
                meta = json.loads((run_dir / "run_meta.json").read_text(encoding="utf-8"))
                self.assertEqual(meta["model"], "mock-model")
                self.assertEqual(meta["parallel"], 1)
                self.assertEqual(meta["total"], 1)
                self.assertEqual(meta["baseurl"], base_url)
                metrics = json.loads((run_dir / "metrics.json").read_text(encoding="utf-8"))
                self.assertEqual(metrics["primary"]["task_successes"], 1)
                self.assertEqual(metrics["by_category"]["reasoning"]["n"], 1)
                self.assertIn("## Category summary", stdout.getvalue())
                predictions = [
                    json.loads(line)
                    for line in (run_dir / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                self.assertEqual(len(predictions), 1)
                self.assertEqual(predictions[0]["answer"], "hello")
                self.assertEqual(predictions[0]["category"], "reasoning")


if __name__ == "__main__":
    unittest.main()
