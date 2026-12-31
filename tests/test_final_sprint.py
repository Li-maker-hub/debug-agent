"""Deterministic regression tests for the Final-2025 generalization sprint.

Covers:
- single-attempt sandbox timeouts and remaining-budget clamping;
- local saved-file hint on web_fetch/crawl timeout wrappers;
- retrieval-question round floor for short prompts;
- ciphers verify_plaintext_candidate and two-pass multi-layer analyze_blob;
- updated playbook verbatim delivery and key guidance.
"""

from __future__ import annotations

import base64
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from dsh import decision as dsh_decision  # noqa: E402
from dsh import sandbox as dsh_sandbox  # noqa: E402
from dsh import tools as dsh_tools  # noqa: E402
from dsh.phases import research as dsh_research  # noqa: E402

_CRYPTO_DIR = AGENT_DIR / "skills" / "crypto_cipher"
if str(_CRYPTO_DIR) not in sys.path:
    sys.path.insert(0, str(_CRYPTO_DIR))
import ciphers as C  # noqa: E402


def _b64(s: str) -> str:
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


def _caesar_enc(s: str, k: int) -> str:
    out = []
    for ch in s:
        if "A" <= ch <= "Z":
            out.append(chr((ord(ch) - 65 + k) % 26 + 65))
        elif "a" <= ch <= "z":
            out.append(chr((ord(ch) - 97 + k) % 26 + 97))
        else:
            out.append(ch)
    return "".join(out)


class SandboxBudgetTests(unittest.TestCase):
    def test_hard_deadline_clamps_timeout(self):
        with tempfile.TemporaryDirectory() as td:
            ex = dsh_tools.ToolExecutor(Path(td))
            ex.sandbox.hard_deadline = time.time() + 35.0
            seen = []

            def fake_run(cmd, **kwargs):
                seen.append(kwargs.get("timeout"))
                return 0, b"ok", b""

            with mock.patch.object(dsh_sandbox, "run_subprocess_bounded", side_effect=fake_run):
                out = ex.run_python({"code": "print(1)"})
            self.assertTrue(seen and seen[0] <= 25, seen)
            self.assertEqual(out.strip(), "ok")

    def test_low_budget_refuses_without_spawning_process(self):
        with tempfile.TemporaryDirectory() as td:
            ex = dsh_tools.ToolExecutor(Path(td))
            ex.sandbox.hard_deadline = time.time() + 5.0
            with mock.patch.object(dsh_sandbox, "run_subprocess_bounded") as mrun:
                out_py = ex.run_python({"code": "print(1)"})
                out_cmd = ex.run_command({"command": "echo hi"})
            self.assertIn("insufficient remaining task budget", out_py)
            self.assertIn("insufficient remaining task budget", out_cmd)
            self.assertEqual(mrun.call_count, 0)

    def test_loop_sets_sandbox_hard_deadline_attr(self):
        # Sandbox exposes hard_deadline slot used by loop.run.
        with tempfile.TemporaryDirectory() as td:
            ex = dsh_tools.ToolExecutor(Path(td))
            self.assertTrue(hasattr(ex.sandbox, "hard_deadline"))


class WebTimeoutAndDecisionTests(unittest.TestCase):
    def test_web_fetch_timeout_mentions_local_saved_files(self):
        with tempfile.TemporaryDirectory() as td:
            ex = dsh_tools.ToolExecutor(Path(td))
            tcalls = [{
                "id": "c1",
                "type": "function",
                "function": {"name": "web_fetch", "arguments": '{"url": "http://example.invalid/a.pdf"}'},
            }]
            with mock.patch.object(
                dsh_research, "run_with_hard_timeout",
                side_effect=TimeoutError("tool web_fetch exceeded wall-clock timeout 45.0s"),
            ):
                results = dsh_research.execute_tool_calls(ex, tcalls, deadline=time.time() + 120)
            content = results[0][1].content
            self.assertFalse(results[0][1].ok)
            self.assertIn("TOOL ERROR:", content)
            self.assertIn("list_files", content)
            self.assertIn("pymupdf", content)

    def test_short_retrieval_prompt_gets_round_floor(self):
        with tempfile.TemporaryDirectory() as td:
            q = "Who was the Navy pilot honored in the 1975 celebration at China Lake?"
            scored = dsh_decision.DecisionRecorder(q, Path(td) / "d.json").score_task()
            self.assertEqual(scored["label"], "simple")
            self.assertGreaterEqual(scored["budgets"]["max_rounds"], 12)
            self.assertGreaterEqual(scored["budgets"]["max_web_rounds"], 10)
            plain = dsh_decision.DecisionRecorder("计算 1+1", Path(td) / "d2.json").score_task()
            self.assertEqual(plain["budgets"]["max_rounds"], 9)


class VerifiedCipherTests(unittest.TestCase):
    def test_verify_candidate_filters_false_positives_and_residual_b64(self):
        good = "The meeting will be held on Tuesday morning in the main conference room."
        inner_b64 = _b64(good)  # only one layer of double-base64 decoded
        self.assertFalse(C.verify_plaintext_candidate(inner_b64)["verified"])
        self.assertTrue(C.verify_plaintext_candidate(good)["verified"])
        b_repr = C.verify_plaintext_candidate(repr(good.encode("utf-8")))
        self.assertTrue(b_repr["verified"])
        self.assertEqual(b_repr["clean_text"], good)
        # Wrong-shift Caesar output contains spaces; must NOT be misclassified as base64 token.
        wrong = "Qli wigvix tewwasvh jsv xshec mw wyrjpsaiv erh xli qiixmrk w"
        v_wrong = C.verify_plaintext_candidate(wrong)
        self.assertFalse(v_wrong["verified"])
        self.assertIn("weak English fit", v_wrong["reason"])
        fl = C.verify_plaintext_candidate("Here is your flag{abc_12345} value")
        self.assertTrue(fl["verified"])
        self.assertEqual(fl.get("extracted"), "flag{abc_12345}")

    def test_analyze_blob_multilayer_chains_and_speed(self):
        msg = "The secret flag for the autumn competition is silver river seven."
        cn = "密码是向日葵，请在今天晚上九点前提交系统。"
        light_cases = {
            "single_b64": (_b64(msg), msg),
            "double_b64": (_b64(_b64(msg)), msg),
            "triple_b64": (_b64(_b64(_b64(msg))), msg),
            "b64_to_hex": (_b64(msg).encode("ascii").hex(), msg),
            "hex_to_b64": (_b64(msg.encode("utf-8").hex()), msg),
            "cn_b64": (_b64(cn), cn),
        }
        for name, (payload, expected) in light_cases.items():
            with self.subTest(case=name):
                t0 = time.time()
                res = C.analyze_blob(payload, max_candidates=8)
                elapsed = time.time() - t0
                self.assertIn(expected, res["top_verified"])
                self.assertGreaterEqual(res["verified_count"], 1)
                self.assertLess(elapsed, 1.5, f"{name} took too long: {elapsed:.2f}s")
        # Caesar wrapped in base64 requires classical cracking (slower but verified).
        res_c = C.analyze_blob(_b64(_caesar_enc(msg, 5)), max_candidates=8)
        self.assertIn(msg, res_c["top_verified"])

    def test_ciphers_exports_verify_function(self):
        self.assertTrue(callable(getattr(C, "verify_plaintext_candidate", None)))


class PlaybookSprintContractTests(unittest.TestCase):
    def test_playbooks_deliver_verbatim_with_new_rules(self):
        with tempfile.TemporaryDirectory() as td:
            ex = dsh_tools.ToolExecutor(Path(td))
            expected_terms = {
                "crypto_cipher": ["top_verified", "verify_plaintext_candidate", "pdf_unlock", "禁止手写 RC4", "不支持 bcrypt"],
                "web_research": ["post_data", "pymupdf", "load_tables", "url_pattern", "list_files"],
                "list_aggregation": ["load_tables", "post_data", "题面给出总条数但实际统计明显偏少时必须继续抓取"],
                "attachment_clues": ["pymupdf", "load_tables", "NOT a valid image"],
            }
            for name, terms in expected_terms.items():
                with self.subTest(skill=name):
                    raw = (AGENT_DIR / "skills" / name / "playbook.md").read_text(encoding="utf-8").strip()
                    got = ex.use_skill({"name": name})
                    self.assertEqual(raw, got)
                    for term in terms:
                        self.assertIn(term, got)


if __name__ == "__main__":
    unittest.main()
