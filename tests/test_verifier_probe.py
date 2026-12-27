import json
import tempfile
import unittest
from pathlib import Path

from scripts import verifier_probe as vp
from dsh.prompts import VERIFIER_PROMPT


class VerifierProbeTests(unittest.TestCase):
    def test_build_messages_and_digest_from_summary_and_trace(self):
        summary = {
            "prompt": "计算总和",
            "evidence_report": [
                {"id": "E1", "kind": "file", "source": "data/a.csv", "chars": 12},
                {"id": "E2", "kind": "computation", "source": "run_python", "chars": 30},
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            trace = Path(td) / "trace.jsonl"
            trace.write_text("\n".join([
                json.dumps({"role": "tool", "name": "read_file", "result": "a,b\n1,2"}),
                json.dumps({"role": "tool", "name": "run_python", "result": "sum=3"}),
            ]), encoding="utf-8")
            digest = vp.build_evidence_digest(summary, trace)
        self.assertIn("[E1]", digest)
        self.assertIn("a,b 1,2", digest)
        self.assertIn("[E2]", digest)
        self.assertIn("sum=3", digest)
        msgs = vp.build_probe_messages("题目", digest, "172→156")
        self.assertEqual(msgs[0]["content"], VERIFIER_PROMPT)
        self.assertIn("Task:\n题目", msgs[1]["content"])
        self.assertIn("Evidence digest:", msgs[1]["content"])
        self.assertIn("Candidate answer:\n172→156", msgs[1]["content"])

    def test_select_wrong_candidate_prefers_rejected_concrete(self):
        summary = {
            "answer": "无法确定",
            "candidates": [{"candidate": "172→156"}],
            "gate": {
                "rejected_candidates": [
                    {"candidate": "172→156", "source": "finalizer", "reasons": ["numeric_only_violated"]},
                    {"candidate": "无法确定", "source": "fallback", "reasons": ["fallback_abstain"]},
                ]
            },
        }
        self.assertEqual(vp.select_wrong_candidate(summary), "无法确定")
        self.assertEqual(vp.select_wrong_candidate({"answer": "3.58", "gate": {}}), "3.58")
        self.assertEqual(vp.select_wrong_candidate({
            "answer": "", "gate": {"rejected_candidates": [
                {"candidate": "172→156", "source": "finalizer"},
            ]},
        }), "172→156")

    def test_parse_and_probe_one_with_mock_model(self):
        calls = []

        def fake_call(base_url, key, model, messages, **kwargs):
            calls.append({
                "base_url": base_url, "model": model, "messages": messages, "kwargs": kwargs,
            })
            return {"content": json.dumps({
                "verdict": "revise",
                "issues": ["与证据不符"],
                "corrected": "156",
            }, ensure_ascii=False)}

        summary = {
            "prompt": "求更正后的数值",
            "evidence_report": [{"id": "E1", "source": "corrections.html", "chars": 80}],
            "gate": {"rejected_candidates": [{"candidate": "172→156", "source": "finalizer"}]},
        }
        result = vp.probe_one(
            "h_w05", summary, None, call_fn=fake_call,
            base_url="http://x", key="k", model="m",
        )
        self.assertEqual(result["verdict"], "revise")
        self.assertTrue(result["corrected_used"])
        self.assertEqual(result["corrected"], "156")
        self.assertEqual(result["candidate"], "172→156")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["kwargs"]["temperature"], 0.0)
        self.assertEqual(calls[0]["kwargs"]["max_tokens"], 1024)
        self.assertEqual(parse_probe := vp.parse_probe_result("not json"), {
            "verdict": "invalid", "issues": [], "corrected": None, "corrected_used": False,
        })
        self.assertEqual(vp.parse_probe_result(parse_probe and ""), {
            "verdict": "invalid", "issues": [], "corrected": None, "corrected_used": False,
        })

    def test_probe_retries_once_on_empty_or_invalid_raw(self):
        calls = []

        def fake_call(base_url, key, model, messages, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                return {"content": ""}
            return {"content": json.dumps({
                "verdict": "revise",
                "issues": ["证据原文显示应为 15，候选给出 14，数值不符"],
                "corrected": None,
            })}

        summary = {"prompt": "求值", "evidence_report": [{"id": "E1", "source": "run_python", "chars": 10}]}
        result = vp.probe_one(
            "h_k04", summary, None, call_fn=fake_call,
            base_url="http://x", key="k", model="m",
        )
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["max_tokens"], 1024)
        self.assertEqual(calls[1]["max_tokens"], 4096)
        self.assertEqual(result["verdict"], "revise")
        self.assertEqual(result["attempts"], 2)

    def test_judge_and_render_markdown_flags_miss(self):
        results = [
            {"id": "h_w05", "candidate": "172→156", "verdict": "revise",
             "issues": ["wrong"], "corrected": "156", "corrected_used": True,
             "raw": "{}", "elapsed_s": 1.0, "digest_chars": 100},
            {"id": "h_t05", "candidate": "3.58", "verdict": "pass",
             "issues": [], "corrected": None, "corrected_used": False,
             "raw": "{}", "elapsed_s": 1.0, "digest_chars": 100},
        ]
        verdict = vp.judge_probe(results)
        self.assertEqual(verdict["caught"], 1)
        self.assertEqual(verdict["missed_ids"], ["h_t05"])
        self.assertFalse(verdict["usable"])
        md = vp.render_markdown(results, {"timestamp": "t", "run_dir": "r", "model": "m"})
        self.assertIn("漏检（pass）", md)
        self.assertIn("corrected_used", md)


if __name__ == "__main__":
    unittest.main()