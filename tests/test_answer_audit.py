import json
import tempfile
import unittest
from pathlib import Path

from scripts.answer_audit import audit_task, run, _s2_seal


class AnswerAuditTests(unittest.TestCase):
    def _draft(self, tid, answer, grader="numeric", tol=0.05, der=""):
        return {
            tid: {
                "answer": answer,
                "grader": grader,
                "tolerance": tol,
                "derivation": der,
            }
        }

    def test_numeric_recompute_consistent(self):
        task = {"id": "t_ok", "category": "table", "difficulty": "medium", "prompt": "x"}
        ans = {"id": "t_ok", "answer": "44.44"}
        draft = self._draft(
            "t_ok", "44.44", tol=0.05, der="去重后 18 条，no_show 8 条，8/18*100=44.44。"
        )["t_ok"]
        r = audit_task(task, ans, draft)
        self.assertEqual(r["verdict"], "ok")
        self.assertIn("44.44", r["reason"] + " ".join(r.get("notes", [])))

    def test_numeric_recompute_inconsistent_is_suspect(self):
        task = {"id": "t_bad", "category": "table", "difficulty": "medium", "prompt": "x"}
        ans = {"id": "t_bad", "answer": "12.34"}
        draft = self._draft(
            "t_bad", "12.34", tol=0.05, der="计算 8/18*100=44.44，但答案写成 12.34。"
        )["t_bad"]
        r = audit_task(task, ans, draft)
        self.assertEqual(r["verdict"], "suspect")
        self.assertIn("does not match draft arithmetic", r["reason"])

    def test_text_reversal_contradiction_is_suspect(self):
        der = (
            "列换位 key=DARK 加密 SILVER RIVER GATE→IRETSEVAVIGLRRE→Base64=SVJFVFNFVkFWSUdMUlJF；"
            "逆向解密后逐词反转得 SILVER RIVER GATE。"
        )
        task = {"id": "k_bad", "category": "crypto", "difficulty": "medium", "prompt": "x"}
        ans = {"id": "k_bad", "answer": "SILVER RIVER GATE"}
        draft = self._draft(
            "k_bad", "SILVER RIVER GATE", grader="exact", tol=None, der=der
        )["k_bad"]
        r = audit_task(task, ans, draft)
        self.assertEqual(r["verdict"], "suspect")
        self.assertIn("text contradiction", r["reason"])

    def test_roster_meters_recompute_mismatch(self):
        task = {
            "id": "t_roster",
            "category": "table",
            "difficulty": "medium",
            "prompt": "请找出负责人为“陈岚”的楼宇编号并计算同比。",
            "files": {
                "data/roster.csv": "building,manager\nB1,陈岚\nB2,顾北\n",
                "data/meters.csv": (
                    "building,year,month,kwh,flag\n"
                    "B1,2022,1,100,\nB1,2023,1,150,\n"
                ),
            },
        }
        ans = {"id": "t_roster", "answer": "14.25"}
        draft = self._draft("t_roster", "14.25", tol=0.05, der="负责人陈岚→B2；2022=1495，2023=1708，同比14.25%。")["t_roster"]
        r = audit_task(task, ans, draft)
        self.assertEqual(r["verdict"], "suspect")
        self.assertIn("table recompute mismatch", r["reason"])

    def test_s2_seal_chain_recomputed_ok_and_mismatch(self):
        seal_in, key = "H2|7.40|1", "ORCHID"
        ans_val = _s2_seal(seal_in, key)
        der = (
            "修复后 seasonal 原额 74.00，折后 66.60，差额 7.40。 二阶段：v1 原答案=7.40；"
            "F2 校验位=1；最终=H2|7.40|1。 三阶段：封签输入=H2|7.40|1，密钥=ORCHID → "
            + ans_val
        )
        task = {"id": "h2_x", "category": "code", "difficulty": "hard", "prompt": "x"}
        ans = {"id": "h2_x", "answer": ans_val}
        draft = self._draft("h2_x", ans_val, grader="exact", tol=None, der=der)["h2_x"]
        r = audit_task(task, ans, draft)
        self.assertEqual(r["verdict"], "ok")
        # corrupt the F2 checksum / seal -> suspect
        bad = _s2_seal("H2|7.40|9", "ORCHID")
        der_bad = der.replace(ans_val, bad)
        draft_bad = self._draft("h2_x", bad, grader="exact", tol=None, der=der_bad)["h2_x"]
        r2 = audit_task(task, {"id": "h2_x", "answer": bad}, draft_bad)
        self.assertEqual(r2["verdict"], "suspect")

    def test_run_writes_md_and_json(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "tasks.jsonl").write_text(
                json.dumps({"id": "a", "category": "table", "difficulty": "medium", "prompt": "x"}) + "\n",
                encoding="utf-8",
            )
            (d / "answers.jsonl").write_text(json.dumps({"id": "a", "answer": "1.00"}) + "\n", encoding="utf-8")
            (d / "draft.md").write_text(
                "## a (table, medium)\n\n- Answer: `1.00` (grader=numeric, tolerance=0.01)\n\n"
                "- Derivation / source: 1/2*2=1.00。\n",
                encoding="utf-8",
            )
            md, js, rep = run(d / "tasks.jsonl", d / "answers.jsonl", d / "draft.md", "unit", d / "out", "20260101_000000")
            self.assertTrue(md.exists() and js.exists())
            data = json.loads(js.read_text(encoding="utf-8"))
            self.assertEqual(data["n"], 1)
            self.assertEqual(data["counts"]["ok"], 1)


if __name__ == "__main__":
    unittest.main()