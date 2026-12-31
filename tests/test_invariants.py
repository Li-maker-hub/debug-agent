"""Phase 0 contract invariants for the bench runner interface.

These tests pin the CLI, stdout envelope, trace file, and skill registry
contracts described in the refactor plan so later refactors cannot silently
change them.
"""

import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

AGENT_DIR = Path(__file__).resolve().parents[1]
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

import agent  # noqa: E402
from dsh import loop as dsh_loop, model as dsh_model, skills as dsh_skills  # noqa: E402
from dsh.trace import TraceWriter  # noqa: E402


class ParseArgsInvariantTests(unittest.TestCase):
    def test_space_separated_prompt_form(self):
        self.assertEqual(
            dsh_model.parse_args(["--baseurl", "http://x", "--key", "k", "prompt", "hi"]),
            ("http://x", "k", "hi"),
        )

    def test_equals_form(self):
        self.assertEqual(
            dsh_model.parse_args(["--baseurl=http://x", "--key=k", "--prompt=hi"]),
            ("http://x", "k", "hi"),
        )

    def test_trailing_bare_prompt_form(self):
        self.assertEqual(
            dsh_model.parse_args(["--baseurl", "http://x", "--key", "k", "hi"]),
            ("http://x", "k", "hi"),
        )

    def test_env_prompt_form(self):
        with mock.patch.dict(os.environ, {"HB_PROMPT": "hi"}, clear=False):
            self.assertEqual(
                dsh_model.parse_args(["--baseurl", "http://x", "--key", "k"]),
                ("http://x", "k", "hi"),
            )

    def test_alias_flags_form(self):
        self.assertEqual(
            dsh_model.parse_args(["--base-url=y", "--key", "k", "--task", "hello world"]),
            ("y", "k", "hello world"),
        )
        self.assertEqual(
            dsh_model.parse_args(["--baseurl=z", "--key=k", "--input=hello"]),
            ("z", "k", "hello"),
        )


class StdoutEnvelopeInvariantTests(unittest.TestCase):
    def test_main_without_args_returns_2_and_usage_on_stderr(self):
        out = io.StringIO()
        err = io.StringIO()
        with mock.patch.object(sys, "argv", ["agent.py"]), \
                mock.patch.object(sys, "stdin", io.StringIO("")), \
                mock.patch.object(sys, "stdout", out), \
                mock.patch.object(sys, "stderr", err), \
                mock.patch.dict(os.environ, {"HB_PROMPT": ""}, clear=False):
            rc = agent.main()
        self.assertEqual(rc, 2)
        self.assertIn("usage: agent", err.getvalue())

    def test_main_mocked_run_agent_prints_one_hb_result_json_block(self):
        out = io.StringIO()
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as td:
            trace_path = Path(td) / "agent_trace.jsonl"
            gate = {
                "ok": True, "reasons": [], "warnings": [],
                "model_unavailable": False, "submission_blocked": False,
            }
            with mock.patch.object(
                sys, "argv",
                ["agent.py", "--baseurl", "http://unused", "--key", "k", "prompt", "hi"],
            ), mock.patch.object(
                dsh_loop, "run_agent",
                return_value=("42", [{"path": "result.txt"}], trace_path, gate),
            ), mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
                rc = agent.main()
        self.assertEqual(rc, 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0], "<hb_result>")
        self.assertEqual(lines[2], "</hb_result>")
        data = json.loads(lines[1])
        self.assertEqual(set(data.keys()), {"answer", "outputs", "trace"})
        self.assertEqual(data["answer"], "42")
        self.assertEqual(data["outputs"], [{"path": "result.txt"}])
        self.assertEqual(data["trace"], str(trace_path.resolve()))

    def test_main_catches_fatal_exception_and_still_prints_envelope(self):
        out = io.StringIO()
        err = io.StringIO()
        old = os.getcwd()
        with tempfile.TemporaryDirectory() as td:
            os.chdir(td)
            try:
                with mock.patch.object(
                    sys, "argv",
                    ["agent.py", "--baseurl", "http://unused", "--key", "k", "prompt", "hi"],
                ), mock.patch.object(dsh_loop, "run_agent", side_effect=RuntimeError("boom")), \
                        mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
                    rc = agent.main()
                # Trace must NOT pollute task cwd; envelope's trace path is authoritative.
                self.assertFalse((Path(td) / "agent_trace.jsonl").exists())
            finally:
                os.chdir(old)
        self.assertEqual(rc, 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0], "<hb_result>")
        self.assertEqual(lines[2], "</hb_result>")
        data = json.loads(lines[1])
        self.assertEqual(set(data.keys()), {"answer", "outputs", "trace"})
        trace_file = Path(data["trace"])
        self.assertTrue(trace_file.is_absolute() and trace_file.is_file())
        try:
            trace_file.unlink(missing_ok=True)
        except OSError:
            pass
        self.assertIn("FATAL", err.getvalue())
        self.assertIn("submission_gate_failed", err.getvalue())


class TraceWriterInvariantTests(unittest.TestCase):
    def test_trace_fields_are_monotonic_and_end_time_not_before_time(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "agent_trace.jsonl"
            tw = TraceWriter(path)
            tw.add("user", content="hi")
            tw.add("assistant", content="working", end_time=1)
            time.sleep(0.005)
            tw.add("tool", name="run_python", arguments={"code": "print(1)"}, end_time=1)
            tw.close()
            records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual([r["seq"] for r in records], [0, 1, 2])
        for record in records:
            for key in ("seq", "turn", "time", "role"):
                self.assertIn(key, record)
            if "end_time" in record:
                self.assertGreaterEqual(record["end_time"], record["time"])
        times = [r["time"] for r in records]
        self.assertEqual(times, sorted(times))
        self.assertEqual(records[0]["role"], "user")
        self.assertEqual(records[1]["role"], "assistant")
        self.assertEqual(records[2]["role"], "tool")

    def test_phase_events_are_split_from_runner_trace(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "agent_trace.jsonl"
            tw = TraceWriter(path)
            tw.add("user", content="hi")
            tw.add("plan", source="model")
            tw.add("assistant", content="working")
            tw.add("verify", verdict="pass")
            tw.add("reflection", accepted=True)
            tw.add("refusal_rescue", triggered=False)
            tw.add("tool", name="run_python", arguments={}, result="1")
            tw.close()
            main = [
                json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            events = [
                json.loads(line) for line in tw.events_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        self.assertEqual([r["role"] for r in main], ["user", "assistant", "tool"])
        self.assertEqual([r["seq"] for r in main], [0, 1, 2])
        self.assertEqual([r["role"] for r in events], ["plan", "verify", "reflection", "refusal_rescue"])
        self.assertEqual([r["seq"] for r in events], [0, 1, 2, 3])


class LoadSkillsInvariantTests(unittest.TestCase):
    def test_builtin_registry_shape_and_playbook_text(self):
        registry = dsh_skills.load_skills()
        self.assertIsInstance(registry, dict)
        self.assertEqual(set(registry.keys()), {"playbooks", "providers"})
        self.assertIsInstance(registry["playbooks"], dict)
        self.assertIsInstance(registry["providers"], dict)
        self.assertGreater(len(registry["playbooks"]), 0)
        for name, meta in registry["playbooks"].items():
            self.assertIn("text", meta, name)
            self.assertIsInstance(meta["text"], str)

    def test_untrusted_provider_is_skipped_and_playbook_text_loaded(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad = root / "bad_provider"
            bad.mkdir()
            (bad / "provider.py").write_text(
                "def search(query, max_results=5, timeout=5):\n    return []\n",
                encoding="utf-8",
            )
            (bad / "skill.json").write_text(json.dumps({
                "name": "bad_provider",
                "type": "provider",
                "trusted": False,
                "entrypoint": "provider.py:search",
                "description": "must not load",
            }), encoding="utf-8")
            good = root / "good_playbook"
            good.mkdir()
            (good / "playbook.md").write_text("Do the thing.", encoding="utf-8")
            (good / "skill.json").write_text(json.dumps({
                "name": "good_playbook",
                "type": "playbook",
                "description": "sample",
                "prompt": "playbook.md",
            }), encoding="utf-8")
            with mock.patch.object(dsh_skills, "SKILLS_DIR", root), \
                    mock.patch.dict(os.environ, {
                        "HB_PROVIDER_ALLOWLIST": "",
                        "HB_ALLOW_UNTRUSTED_PROVIDER_PLUGINS": "0",
                    }, clear=False):
                registry = dsh_skills.load_skills()
        self.assertIn("good_playbook", registry["playbooks"])
        self.assertEqual(registry["playbooks"]["good_playbook"].get("text"), "Do the thing.")
        self.assertNotIn("bad_provider", registry["providers"])


class BaselineFixtureTests(unittest.TestCase):
    def test_minimal_mock_loop_fixture_shape(self):
        fixture_path = Path(__file__).resolve().parent / "fixtures" / "minimal_loop_trace.json"
        self.assertTrue(fixture_path.is_file(), fixture_path)
        data = json.loads(fixture_path.read_text(encoding="utf-8"))
        self.assertEqual(data.get("case"), "minimal_mock_loop")
        self.assertEqual(data.get("result_keys"), ["answer", "outputs", "trace"])
        self.assertIsInstance(data.get("answer"), str)
        events = data.get("trace_events") or []
        self.assertGreaterEqual(len(events), 2)
        for event in events:
            for key in ("seq", "turn", "role"):
                self.assertIn(key, event)
            self.assertGreaterEqual(event.get("time", 0), 0)
            if "end_time" in event:
                self.assertGreaterEqual(event["end_time"], event["time"])


if __name__ == "__main__":
    unittest.main()