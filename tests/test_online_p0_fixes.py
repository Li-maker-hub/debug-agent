"""Regression tests for online runner P0 fixes (no external network / no runner submission)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

AGENT_DIR = Path(__file__).resolve().parents[1]
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

import agent  # noqa: E402
from dsh import config as dsh_config  # noqa: E402
from dsh import fetching as dsh_fetching  # noqa: E402
from dsh import loop as dsh_loop  # noqa: E402
from dsh import skills as dsh_skills  # noqa: E402
from dsh import tools as dsh_tools  # noqa: E402
from dsh.config import settings as dsh_settings  # noqa: E402
from dsh.trace import TraceWriter  # noqa: E402


class _MockModelHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002 - BaseHTTPRequestHandler signature
        pass

    def do_GET(self):  # noqa: N802
        if self.path.rstrip("/").endswith("/models"):
            body = json.dumps({"data": [{"id": "mock-model"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        self.server.received_payloads.append(payload)  # type: ignore[attr-defined]
        body = json.dumps({
            "choices": [{
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "OK"},
            }],
            "usage": {"prompt_tokens": 20, "completion_tokens": 2, "total_tokens": 22},
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _start_mock_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockModelHandler)
    srv.received_payloads = []  # type: ignore[attr-defined]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


class ProcessExitTests(unittest.TestCase):
    def test_cli_subprocess_exits_despite_lingering_executor_threads(self):
        srv = _start_mock_server()
        try:
            port = srv.server_address[1]
            base_url = f"http://127.0.0.1:{port}"
            with tempfile.TemporaryDirectory() as td:
                runner_code = (
                    "import sys, runpy, time\n"
                    "from concurrent.futures import ThreadPoolExecutor\n"
                    "ex = ThreadPoolExecutor(max_workers=1)\n"
                    "ex.submit(time.sleep, 20.0)\n"  # non-daemon pool worker alive at exit
                    "sys.path.insert(0, sys.argv[1])\n"
                    "sys.argv = ['agent.py', '--baseurl', sys.argv[2], '--key', '0123456789abcdefKEY', "
                    "'prompt', 'Reply with OK']\n"
                    "runpy.run_module('agent', run_name='__main__')\n"
                )
                t0 = time.time()
                proc = subprocess.run(
                    [sys.executable, "-c", runner_code, str(AGENT_DIR), base_url],
                    cwd=td, capture_output=True, text=True, timeout=15,
                )
                wall = time.time() - t0
                # Without os._exit the process would wait ~20s for the pool worker.
                self.assertLess(wall, 10.0, f"process hung on exit ({wall:.2f}s): {proc.stderr[-1000:]}")
                self.assertEqual(proc.returncode, 0, proc.stderr[-1000:])
                lines = proc.stdout.strip().splitlines()
                self.assertEqual(lines[0], "<hb_result>")
                self.assertEqual(lines[-1], "</hb_result>")
                data = json.loads(lines[1])
                self.assertEqual(set(data.keys()), {"answer", "outputs", "trace"})
                self.assertEqual(data["answer"], "OK")
                self.assertTrue(Path(data["trace"]).is_file())
                # Model was called only through the supplied base_url.
                self.assertTrue(len(srv.received_payloads) >= 1)  # type: ignore[attr-defined]
        finally:
            srv.shutdown()
            srv.server_close()

    def test_inprocess_main_still_returns_int(self):
        buf = io.StringIO()
        fake_gate = {"ok": True, "reasons": [], "warnings": [], "submission_blocked": False}
        with tempfile.TemporaryDirectory() as td:
            tp = Path(td) / "agent_trace.jsonl"
            with mock.patch.object(
                sys, "argv",
                ["agent.py", "--baseurl", "http://unused", "--key", "0123456789abcdefKEY", "prompt", "hi"],
            ), mock.patch.object(
                dsh_loop, "run_agent",
                return_value=("ok", [{"path": "a.txt", "content": "v"}], tp, fake_gate),
            ), mock.patch.object(sys, "stdout", buf):
                rc = agent.main()
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue().splitlines()[1])
        self.assertEqual(payload["outputs"], [{"path": "a.txt", "content": "v"}])


class DownloadAndBatchTimeoutTests(unittest.TestCase):
    def test_read_response_total_wall_deadline_closes_connection(self):
        closed = []

        class FakeResp:
            status_code = 200
            url = "https://example.com/big.pdf"
            headers = {"content-type": "application/pdf"}

            def iter_content(self, _chunk_size):
                yield b"x" * 100
                yield b"y" * 100
                yield b"z" * 100

            def close(self):
                closed.append(True)

        # Simulate a server trickling data past the total wall budget.
        fake_times = iter([100.0, 100.5, 110.5, 111.0])
        with mock.patch.object(dsh_fetching, "is_private_host", return_value=False), \
                mock.patch.object(dsh_fetching.time, "time", side_effect=lambda: next(fake_times)):
            dl = dsh_fetching.FetchDownloader(Path("."), Path("./downloads"))
            fake_resp = FakeResp()
            dl.session = mock.Mock()
            dl.session.get.return_value = fake_resp
            import requests as _requests
            with self.assertRaises((_requests.exceptions.Timeout, TimeoutError)):
                dl.read_response("https://example.com/big.pdf", timeout=10.0)
        self.assertTrue(closed, "response connection must be closed on total wall timeout")

    def test_web_fetch_batch_returns_completed_urls_without_waiting_for_slow_one(self):
        stop_event = threading.Event()
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict(os.environ, {"HB_FETCH_BATCH_BUDGET_S": "0.5"}):
            ex = dsh_tools.ToolExecutor(Path(td))

            def fake_fetch(url, focus="", max_chars=0, post_data=None, headers=None):
                if "slow" in url:
                    stop_event.wait(8.0)
                    return f"URL: {url}\nHTTP: 200\nSaved: downloads/late.html\n\nlate"
                return f"URL: {url}\nHTTP: 200\nTitle: Fast\nSaved: downloads/fast.html\n\nFAST_CONTENT"

            with mock.patch.object(dsh_fetching.FetchService, "fetch_one", side_effect=fake_fetch):
                t0 = time.time()
                out = ex.web_fetch({"urls": ["https://fast.example/a", "https://slow.example/b"]})
                elapsed = time.time() - t0
            stop_event.set()
            ex.close()
        self.assertLess(elapsed, 4.0, f"batch fetch waited too long: {elapsed:.2f}s")
        self.assertIn("BATCH_SUMMARY ok=1/2 failed=1", out)
        self.assertIn("FAST_CONTENT", out)
        self.assertIn("FETCH FAILED (batch wall timeout", out)


class GateAndRescueTests(unittest.TestCase):
    def _make_prepared_loop(self, prompt: str, td: str) -> dsh_loop.AgentLoop:
        old = os.getcwd()
        os.chdir(td)
        try:
            with mock.patch.object(dsh_loop, "discover_model", return_value="mock-model"):
                loop = dsh_loop.AgentLoop("http://unused", "0123456789abcdefKEY", prompt)
                loop.prepare()
        finally:
            os.chdir(old)
        loop.state.hard_deadline = time.time() + 120.0
        loop.state.soft_deadline = time.time() + 90.0
        return loop

    def test_accepted_honest_abstention_triggers_zero_model_retries(self):
        # Non-numeric concise contract: model abstains and honest uncertainty is accepted.
        prompt = "某作品的原名是什么？请给出名称。"
        with tempfile.TemporaryDirectory() as td:
            loop = self._make_prepared_loop(prompt, td)
            st = loop.state
            st.answer = "无法确定"
            st.final_messages = [{"role": "system", "content": "finalize"}]
            st.finalizer_payload = {}
            st.needs_tool_round = False
            st.tool_round_done = False
            with mock.patch.object(dsh_loop, "call_model", side_effect=AssertionError("must not call")):
                loop._run_final_gate()
            self.assertTrue(st.gate_report["ok"], st.gate_report)
            self.assertEqual(st.answer, "无法确定")
            self.assertEqual(st.finalization_stats.get("gate_retry_calls", 0), 0)
            loop.state.trace.close()

    def test_gate_retry_budget_guard_skips_cascade_on_slow_platform(self):
        prompt = "计算 1+2，只输出数字。"
        with tempfile.TemporaryDirectory() as td:
            loop = self._make_prepared_loop(prompt, td)
            st = loop.state
            st.answer = "abc"
            st.final_messages = [{"role": "system", "content": "finalize"}]
            st.needs_tool_round = False
            st.tool_round_done = True
            # Simulate real 17s/round platform model calls and only 40s left (< 44s needed).
            st.llm_calls.extend([{"phase": "research", "elapsed_ms": 17000} for _ in range(3)])
            st.hard_deadline = time.time() + 40.0
            calls = []

            def fake_call(*args, **kwargs):
                calls.append(kwargs)
                return {"content": "3"}

            with mock.patch.object(dsh_loop, "call_model", side_effect=fake_call):
                loop._run_final_gate()
            self.assertEqual(st.finalization_stats.get("gate_retry_calls", 0), 0)
            self.assertEqual(calls, [])
            self.assertEqual(st.answer, "无法确定")
            self.assertEqual(st.gate_report["reasons"], ["fallback_abstain"])
            loop.state.trace.close()

    def test_refusal_rescue_rejects_file_inventory_meta_description(self):
        prompt = "# 密文任务\n请解密附件密文，只输出解密后的英文单词。"
        with tempfile.TemporaryDirectory() as td:
            loop = self._make_prepared_loop(prompt, td)
            st = loop.state
            st.answer = "无法确定"
            st.needs_tool_round = True
            st.tool_round_done = True
            st.memory.add_tool_result(
                "list_files", {},
                "downloads/2025120411000211G.jpg_bc5ae971.img (162 bytes)\n"
                "downloads/2025120411000212G.jpg_b7c08adb.img (162 bytes)",
            )
            self.assertGreater(st.memory.evidence_count(), 0)

            def fake_call(base_url, key, model, messages, **kwargs):
                eid = st.memory.evidence_report()[0]["id"]
                return {
                    "content": json.dumps({
                        "answer": "downloads 目录下有两个 162 字节的密文镜像文件：2025120411000211G.jpg_bc5ae971.img",
                        "evidence_ids": [eid],
                        "reason": "saw files",
                    }, ensure_ascii=False),
                    "usage": {"prompt_tokens": 10, "completion_tokens": 10},
                }

            # Pure directory listing evidence must NOT even trigger an LLM rescue call.
            with mock.patch.object(dsh_loop, "call_model", side_effect=AssertionError("must not call LLM on list_files-only evidence")):
                loop._run_refusal_rescue()
            report = st.gate_report["refusal_rescue"]
            self.assertFalse(report["triggered"])
            self.assertFalse(report["accepted"])
            self.assertEqual(report["reason"], "no_actionable_evidence")
            self.assertEqual(st.answer, "无法确定")

            # With genuine value-bearing evidence present, the meta-description guard still rejects it.
            st.memory.add_tool_result("run_python", {"code": "print('len=162')"}, "cipher bytes length = 162")
            with mock.patch.object(dsh_loop, "call_model", side_effect=fake_call):
                loop._run_refusal_rescue()
            report = st.gate_report["refusal_rescue"]
            self.assertTrue(report["triggered"])
            self.assertFalse(report["accepted"])
            self.assertEqual(report["reason"], "meta_description_not_answer")
            self.assertEqual(st.answer, "无法确定")
            loop.state.trace.close()

    def test_tool_required_nudge_capped_at_two_instead_of_burning_rounds(self):
        prompt = "请搜索网页查询 2024 年诺贝尔文学奖得主是谁？只输出姓名。"
        research_tool_calls = []

        def fake_call(base_url, key, model, messages, **kwargs):
            if kwargs.get("tools"):
                research_tool_calls.append(1)
            # Model stubbornly answers from memory without ever calling tools.
            return {"content": "韩江", "finish_reason": "stop"}

        with tempfile.TemporaryDirectory() as td:
            old = os.getcwd()
            os.chdir(td)
            try:
                dsh_settings.started = time.time()
                with mock.patch.object(dsh_loop, "discover_model", return_value="mock-model"), \
                        mock.patch.object(dsh_loop, "call_model", side_effect=fake_call):
                    dsh_loop.run_agent("http://unused", "0123456789abcdefKEY", prompt)
            finally:
                os.chdir(old)
        # Initial attempt + at most 2 tool-required nudges = 3 research calls (was 9+).
        self.assertEqual(len(research_tool_calls), 3, f"expected 3 research calls, got {len(research_tool_calls)}")

    def test_wrapup_step_does_not_execute_new_tools(self):
        prompt = "请解释一下这个原理。"
        executed_batches = []
        logs = []

        def fake_call(base_url, key, model, messages, **kwargs):
            if kwargs.get("tools"):
                idx = len(executed_batches) + 1
                return {
                    "content": "",
                    "tool_calls": [{
                        "id": f"call_{idx}",
                        "type": "function",
                        "function": {"name": "read_file", "arguments": json.dumps({"path": "notes.txt"})},
                    }],
                }
            return {"content": "自然现象结论", "finish_reason": "stop"}

        with tempfile.TemporaryDirectory() as td:
            old = os.getcwd()
            os.chdir(td)
            try:
                dsh_settings.started = time.time()

                def fake_exec_tools(executor, tcalls, deadline=None):
                    executed_batches.append(tcalls)
                    return [
                        (tc, dsh_tools.ToolResult(name="read_file", content="file notes content\n", ok=True), 1)
                        for tc in tcalls
                    ]

                with mock.patch.object(dsh_settings, "max_rounds", 2), \
                        mock.patch.object(dsh_settings, "max_web_rounds", 4), \
                        mock.patch.object(dsh_loop, "discover_model", return_value="mock-model"), \
                        mock.patch.object(dsh_loop, "log", side_effect=lambda m, *a, **k: logs.append(str(m))), \
                        mock.patch.object(dsh_loop, "call_model", side_effect=fake_call), \
                        mock.patch("dsh.phases.research.execute_tool_calls", side_effect=fake_exec_tools):
                    dsh_loop.run_agent("http://unused", "0123456789abcdefKEY", prompt)
            finally:
                os.chdir(old)
        self.assertTrue(any("allowing 1 wrap-up step" in line for line in logs), logs[-10:])
        self.assertTrue(any("wrap-up step requested tools; skipped" in line for line in logs), logs[-10:])
        self.assertEqual(len(executed_batches), 2, "wrap-up step must not execute another tool batch")


class SandboxAttachmentAndRedactionTests(unittest.TestCase):
    def test_python_scan_ignores_unrelated_leftover_py_but_blocks_imported_helper(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "leftover_from_other_task.py").write_text("import requests\n", encoding="utf-8")
            with mock.patch.object(dsh_settings, "strict_sandbox", True):
                ex = dsh_tools.ToolExecutor(root)
                out = ex.run_python({"code": "print(6 * 7)"})
                self.assertIn("42", out, out)
                self.assertNotIn("workspace Python files", out)

                (root / "search3.py").write_text("import requests\ndef run(): return 1\n", encoding="utf-8")
                blocked = ex.run_python({"code": "import search3\nprint(search3.run())"})
                self.assertIn("strict sandbox blocks workspace Python files", blocked)
                self.assertIn("search3.py", blocked)
            ex.close()

    def test_attachment_block_pinned_and_shared_downloads_flagged(self):
        prompt = (
            "# 密文任务\n\n请解密下面的密文：A & B\n\n"
            "[附件 1](https://oss.example.com/cipher.img?Expires=123&Signature=abc)\n"
            "[附件 2](https://oss.example.com/photo.png)"
        )
        items = dsh_skills.extract_task_attachments(prompt)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["kind"], "file")
        self.assertEqual(items[1]["kind"], "image")
        block = dsh_skills.attachment_prompt_block(prompt)
        self.assertIn("[附件 1]", block)
        self.assertIn("Signature=abc", block)
        self.assertIn("'rb'", block)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "downloads").mkdir()
            (root / "downloads" / "from_other_task.html").write_text("<html>old</html>", encoding="utf-8")
            old = os.getcwd()
            os.chdir(root)
            try:
                with mock.patch.object(dsh_loop, "discover_model", return_value="mock-model"):
                    loop = dsh_loop.AgentLoop("http://unused", "0123456789abcdefKEY", prompt)
                    loop.prepare()
            finally:
                os.chdir(old)
            st = loop.state
            self.assertIn("Task attachments", st.base_system_prompt)
            self.assertTrue(any("earlier runs" in c for c in st.memory.constraints), st.memory.constraints)
            loop.state.trace.close()

    def test_trace_and_result_redact_keys_without_short_key_word_mangling(self):
        secret = "sk-live-supersecret-987654321"
        self.assertEqual(dsh_config.redact_sensitive("unknown ok", "k"), "unknown ok")
        old_key = dsh_settings.debug_key
        dsh_settings.debug_key = secret
        try:
            with tempfile.TemporaryDirectory() as td:
                tp = Path(td) / "agent_trace.jsonl"
                tw = TraceWriter(tp)
                tw.add("user", content=f"Bearer {secret}")
                tw.add("tool", name="web_fetch", arguments={"headers": {"token": "tok_abcdef123456"}}, result="ok")
                tw.close()
                text = tp.read_text(encoding="utf-8")
                self.assertNotIn(secret, text)
                self.assertNotIn("tok_abcdef123456", text)
        finally:
            dsh_settings.debug_key = old_key

        out = io.StringIO()
        gate = {"ok": True, "reasons": [], "warnings": [], "submission_blocked": False}
        with tempfile.TemporaryDirectory() as td:
            tp = Path(td) / "t.jsonl"
            with mock.patch.object(
                sys, "argv",
                ["agent.py", "--baseurl", "http://unused", "--key", secret, "prompt", "hi"],
            ), mock.patch.object(
                agent.dsh_loop, "run_agent",
                return_value=(f"answer uses {secret}", [{"path": "r.txt", "content": f"tok={secret}"}], tp, gate),
            ), mock.patch.object(sys, "stdout", out):
                rc = agent.main()
        self.assertEqual(rc, 0)
        self.assertNotIn(secret, out.getvalue())


if __name__ == "__main__":
    unittest.main()
