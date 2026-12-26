import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

AGENT_DIR = Path(__file__).resolve().parents[1]
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from dsh import memory as dsh_memory  # noqa: E402
from dsh.agent_contract import derive_output_contract  # noqa: E402
from dsh.memory import WorkingMemory  # noqa: E402

REQUIRED_KEYS = {
    "id", "kind", "source", "url", "quote",
    "supports_fields", "observed_at", "status",
}


class EvidenceStoreUnitTests(unittest.TestCase):
    def test_long_quote_keeps_key_sentence_and_is_capped_1200(self):
        q = "请计算总金额并核对说明。"
        mem = WorkingMemory(q, derive_output_contract(q))
        noise = "\n".join(f"普通记录行 {i}: " + ("abc " * 20) for i in range(25))
        body = noise + "\n关键结论：总计金额为 98765 元，已核对两处来源。\n" + ("尾部说明 " * 30)
        self.assertGreater(len(body), 800)
        with mock.patch.dict(os.environ, {"HB_EVIDENCE_STORE": "1"}):
            mem.add_tool_result("read_file", {"path": "data/ledger.txt"}, body)
        self.assertEqual(mem.evidence_count(), 1)
        entry = mem.evidence_store_entries()[0]
        self.assertTrue(REQUIRED_KEYS.issubset(entry.keys()), entry.keys())
        self.assertGreater(len(entry["quote"]), 800)
        self.assertLessEqual(len(entry["quote"]), 1200)
        self.assertIn("关键结论：总计金额为 98765 元", entry["quote"])
        self.assertEqual(entry["source"], "data/ledger.txt")
        self.assertEqual(entry["status"], "ok")
        self.assertIn("url", entry)
        self.assertIn(entry["quote"], mem.read_evidence(entry["id"]) or "")

    def test_ids_stable_unique_across_replace_and_trim(self):
        q = "某数值是多少？"
        mem = WorkingMemory(q, derive_output_contract(q), max_items=3)
        with mock.patch.dict(os.environ, {"HB_EVIDENCE_STORE": "1"}):
            mem.add_tool_result("run_python", {"code": "print(1)"}, "结果 A=1")
            mem.add_tool_result("run_python", {"code": "print(2)"}, "结果 B=2")
            mem.add_tool_result("run_python", {"code": "print(3)"}, "结果 C=3")
            self.assertEqual([e["id"] for e in mem.evidence_store_entries()], ["E1", "E2", "E3"])
            # Exact duplicate call replaces the slot but keeps its stable id.
            mem.add_tool_result("run_python", {"code": "print(2)"}, "结果 B=22")
            self.assertEqual([e["id"] for e in mem.evidence_store_entries()], ["E1", "E2", "E3"])
            self.assertIn("22", mem.read_evidence("E2"))
            # Adding a fourth entry trims oldest but IDs stay monotonic/unique.
            mem.add_tool_result("run_python", {"code": "print(4)"}, "结果 D=4")
        ids = [e["id"] for e in mem.evidence_store_entries()]
        self.assertEqual(ids, ["E2", "E3", "E4"])
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIsNone(mem.read_evidence("E1"))
        self.assertIn("结果 D=4", mem.read_evidence("E4"))

    def test_digest_keeps_index_and_latest_within_budget(self):
        q = "统计 2024 年通知并计算总数。"
        mem = WorkingMemory(q, derive_output_contract(q))
        with mock.patch.dict(os.environ, {"HB_EVIDENCE_STORE": "1"}):
            for i in range(1, 6):
                mem.add_tool_result(
                    "read_file", {"path": f"data/file{i}.txt"},
                    f"file{i} 内容 " + ("说明文字 " * 80) + f" 关键行-{i}: 数值 {i * 100}",
                )
            digest = mem.digest(max_chars=4000, max_tokens=1800)
            self.assertIn("Evidence index", digest)
            for i in range(1, 6):
                self.assertIn(f"E{i}", digest)
                self.assertIn(f"data/file{i}.txt", digest)
            self.assertIn("Latest complete", digest)
            self.assertIn("关键行-5", digest)
            self.assertIn("关键行-4", digest)
            self.assertLessEqual(len(digest), 4000)
            self.assertLessEqual(dsh_memory.estimate_tokens(digest), 1800)
            tight = mem.digest(max_chars=1200, max_tokens=500)
            self.assertLessEqual(len(tight), 1200)
            self.assertLessEqual(dsh_memory.estimate_tokens(tight), 500)
            self.assertIn("Status:", tight)

    def test_evidence_store_file_and_env_switch(self):
        q = "读取文件并回答。"
        mem = WorkingMemory(q, derive_output_contract(q))
        with mock.patch.dict(os.environ, {"HB_EVIDENCE_STORE": "1"}):
            mem.add_tool_result("web_fetch", {"url": "https://example.com/a"}, "URL: https://example.com/a\nHTTP: 200\n正文 123")
            payload = mem.evidence_store_payload()
            self.assertEqual(payload["version"], 1)
            self.assertEqual(payload["total"], 1)
            entry = payload["entries"][0]
            self.assertTrue(REQUIRED_KEYS.issubset(entry.keys()))
            self.assertEqual(entry["url"], "https://example.com/a")
            self.assertEqual(entry["status"], "ok")
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "evidence_store.json"
            mem.save_evidence_store(path)
            loaded = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["entries"][0]["id"], entry["id"])
        with mock.patch.dict(os.environ, {"HB_EVIDENCE_STORE": "0"}):
            old = WorkingMemory(q, derive_output_contract(q))
            self.assertFalse(dsh_memory.evidence_store_enabled())
            old.add_tool_result("read_file", {"path": "a.txt"}, "正文 " + "x" * 900)
            self.assertNotIn("Evidence index", old.digest(max_chars=4000))
            self.assertFalse(old.evidence_store_enabled())


if __name__ == "__main__":
    unittest.main()