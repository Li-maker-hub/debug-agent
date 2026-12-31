"""Deterministic regression tests for the 2026-12-31 online-loss fixes.

Covers (no runner login/submission, no external API calls):
- Fetch contract: unresolved 3xx never saved nor banned domain-wide, fake images
  rejected by PIL, raw binary bytes preserved, atomic .part publishing.
- CWD hygiene: trace/events and .hb_run_*.py outside task cwd, trace signed-URL
  omission, leftover labels in list_files.
- Gate contract: concrete candidate never replaced by abstention fallback.
- Refusal rescue: skips listing-only evidence, priority prompt wording.
- Outputs contract: run_python outputs collected with short text summaries.
- use_skill: anti_patterns/exit sections preserved, section slicing, repeat cache.
- OCR: single-line title, wide short label, single colored line, CJK lines and
  noise/shape negative cases.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import dsh.loop as dsh_loop
from dsh import fetching as dsh_fetching
from dsh.config import settings as dsh_settings
from dsh.prompts import REFUSAL_RESCUE_PROMPT
from dsh.tools import ToolExecutor


REPO_ROOT = Path(__file__).resolve().parents[1]
OCR_PATH = REPO_ROOT / "skills" / "attachment_clues" / "ocr.py"


def _load_ocr_module():
    spec = importlib.util.spec_from_file_location("dsh_test_ocr", str(OCR_PATH))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _font(size: int, cjk: bool = False):
    from PIL import ImageFont
    cands = (
        ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"]
        if cjk else
        ["C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/calibri.ttf"]
    )
    for c in cands:
        if os.path.exists(c):
            return ImageFont.truetype(c, size)
    return ImageFont.load_default()


class FetchContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        buf = io.BytesIO()
        from PIL import Image
        Image.new("RGB", (12, 8), (255, 0, 0)).save(buf, format="PNG")
        cls.png_bytes = buf.getvalue()
        cls.cipher_bytes = bytes(range(256)) * 2

        outer = cls

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                p = self.path.split("?", 1)[0]
                if p == "/loop301":
                    self.send_response(301)
                    self.send_header("Location", "/loop301")
                    self.end_headers()
                    self.wfile.write(b"redirect")
                elif p == "/noloc":
                    self.send_response(301)
                    self.end_headers()
                    self.wfile.write(b"nginx 301 Moved Permanently")
                elif p == "/fake.jpg":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.end_headers()
                    self.wfile.write(b"<html><body>301 Moved Permanently</body></html>")
                elif p == "/real_as_jpg.jpg":
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.end_headers()
                    self.wfile.write(outer.png_bytes)
                elif p == "/cipher.img":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.end_headers()
                    self.wfile.write(outer.cipher_bytes)
                elif p == "/ok.txt":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.end_headers()
                    self.wfile.write("正常文本内容".encode("utf-8"))
                else:
                    self.send_response(404)
                    self.end_headers()

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_unresolved_301_saves_nothing_and_does_not_ban_host(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(dsh_fetching, "is_private_host", return_value=False):
            ex = ToolExecutor(Path(td))
            try:
                out1 = ex.fetch_one(self.base + "/loop301", "", 4000)
                out2 = ex.fetch_one(self.base + "/noloc", "", 4000)
                self.assertTrue(out1.startswith("FETCH FAILED (unresolved redirect)"), out1)
                self.assertTrue(out2.startswith("FETCH FAILED (unresolved redirect)"), out2)
                self.assertIn("missing Location header", out2)
                # Same domain must still be usable for healthy attachment URLs!
                out3 = ex.fetch_one(self.base + "/ok.txt", "", 4000)
                self.assertIn("正常文本内容", out3, out3)
            finally:
                ex.close()
            dl = Path(td) / "downloads"
            saved = list(dl.iterdir()) if dl.exists() else []
            names = [p.name for p in saved]
            self.assertEqual(len(names), 1, names)
            self.assertTrue(names[0].endswith(".txt"), names)
            self.assertFalse(any(n.endswith(".part") or n.endswith(".img") for n in names))

    def test_fake_image_html_body_not_saved_and_valid_image_verified(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(dsh_fetching, "is_private_host", return_value=False):
            ex = ToolExecutor(Path(td))
            try:
                bad = ex.fetch_one(self.base + "/fake.jpg", "", 4000)
                good = ex.fetch_one(self.base + "/real_as_jpg.jpg", "", 4000)
                self.assertIn("NOT a valid image", bad)
                self.assertIn("ERROR", bad)
                self.assertNotIn("Image binary saved", bad)
                self.assertIn("Image size: 12x8", good, good)
                self.assertIn("Image binary saved", good)
            finally:
                ex.close()
            dl = Path(td) / "downloads"
            files = [p for p in dl.iterdir() if p.is_file()] if dl.exists() else []
            self.assertEqual(len(files), 1, files)
            # Stored with true decoded format (.png) even though URL said .jpg
            self.assertTrue(files[0].name.endswith(".png"), files)
            self.assertEqual(files[0].read_bytes(), self.png_bytes)

    def test_binary_ciphertext_saved_raw_without_mojibake(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(dsh_fetching, "is_private_host", return_value=False):
            ex = ToolExecutor(Path(td))
            try:
                out = ex.fetch_one(self.base + "/cipher.img", "", 4000)
                self.assertIn("kind=binary", out, out)
                self.assertIn("'rb'", out)
                self.assertIn("open(", out)
            finally:
                ex.close()
            dl = Path(td) / "downloads"
            imgs = list(dl.glob("*.img"))
            self.assertEqual(len(imgs), 1, list(dl.iterdir()))
            self.assertEqual(imgs[0].read_bytes(), self.cipher_bytes)
            self.assertFalse(list(dl.glob("*.part")))

    def test_atomic_save_download_writes_via_part_rename(self):
        with tempfile.TemporaryDirectory() as td:
            dl = dsh_fetching.FetchDownloader(Path(td), Path(td) / "downloads")
            rel = dl.save_download("https://example.com/a.bin", b"\x00\x01\x02", ".bin")
            self.assertTrue(rel.endswith(".bin"))
            self.assertEqual((Path(td) / rel).read_bytes(), b"\x00\x01\x02")
            self.assertEqual(list((Path(td) / "downloads").glob("*.part")), [])


class CwdHygieneAndTraceTests(unittest.TestCase):
    def test_trace_outside_cwd_and_python_sees_no_internal_or_temp_scripts(self):
        with tempfile.TemporaryDirectory() as td:
            old = os.getcwd()
            loop = None
            try:
                os.chdir(td)
                loop = dsh_loop.AgentLoop("http://unused", "testkey123456", "测试附件\n[附件 1](https://oss.example.com/a.img?Expires=123&Signature=abcdef)")
                loop.state.trace.add("plan", content="internal phase note")
                st = loop.state
                self.assertFalse((Path(td) / "agent_trace.jsonl").exists())
                self.assertFalse((Path(td) / "agent_events.jsonl").exists())
                self.assertTrue(st.trace_path.is_absolute())
                self.assertNotEqual(Path(td), st.trace_path.parent)

                code = (
                    "import os; "
                    "fs = os.listdir('.'); "
                    "print('HB_FILES=', [f for f in fs if f.startswith('.hb_run_')]); "
                    "print('TRACE_FILES=', [f for f in fs if 'agent_trace' in f or 'agent_events' in f])"
                )
                with mock.patch.object(dsh_settings, "strict_sandbox", True):
                    out = st.executor.run_python({"code": code})
                self.assertIn("HB_FILES= []", out, out)
                self.assertIn("TRACE_FILES= []", out, out)
            finally:
                if loop is not None:
                    loop.state.trace.close()
                    loop.state.executor.close()
                os.chdir(old)

    def test_trace_omits_signed_urls_but_model_keeps_full_prompt(self):
        prompt = "# 密文任务\n请解密密文\n[附件 1](https://oss.example.com/cipher.img?Expires=999&Signature=secret123)"
        with tempfile.TemporaryDirectory() as td:
            old = os.getcwd()
            loop = None
            try:
                os.chdir(td)
                with mock.patch.object(dsh_loop, "discover_model", return_value="mock-model"):
                    loop = dsh_loop.AgentLoop("http://unused", "testkey123456", prompt)
                    loop.prepare()
                st = loop.state
                self.assertEqual(st.messages[-1]["content"], prompt)
                st.trace.close()
                raw_trace = st.trace_path.read_text(encoding="utf-8")
                self.assertIn("[附件 1]", raw_trace)
                self.assertNotIn("Signature=", raw_trace)
                self.assertNotIn("Expires=", raw_trace)
                self.assertNotIn("secret123", raw_trace)
                self.assertFalse((Path(td) / "agent_trace.jsonl").exists())
            finally:
                if loop is not None:
                    loop.state.trace.close()
                    loop.state.executor.close()
                os.chdir(old)

    def test_list_files_tags_only_genuinely_old_leftovers(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_file = root / "stale_cipher.txt"
            old_file.write_text("old", encoding="utf-8")
            past = time.time() - 600
            os.utime(old_file, (past, past))
            (root / "agent_trace.jsonl").write_text("{}", encoding="utf-8")
            (root / "half.part").write_text("part", encoding="utf-8")
            ex = ToolExecutor(root)  # created AFTER stale file
            try:
                (root / "fresh.txt").write_text("new", encoding="utf-8")
                out = ex.list_files({})
                self.assertNotIn("agent_trace.jsonl", out)
                self.assertNotIn("half.part", out)
                self.assertIn("stale_cipher.txt (3 bytes) [leftover", out)
                self.assertIn("fresh.txt (3 bytes)", out)
                self.assertNotIn("fresh.txt (3 bytes) [leftover", out)
            finally:
                ex.close()


class GateAndRescueContractTests(unittest.TestCase):
    def test_run_agent_never_replaces_concrete_model_answer_with_abstention(self):
        for prompt, candidate in (
            ("2024 年诺贝尔文学奖得主是谁？只输出姓名。", "韩江"),
            ("请计算表达式结果并只输出数字", "987654"),
        ):
            dsh_settings.started = time.time()

            def fake_call(base_url, key, model, messages, **kwargs):
                if kwargs.get("tools"):
                    return {"content": candidate, "finish_reason": "stop"}
                # Finalizer / structured fallback also keeps the candidate.
                return {
                    "content": json.dumps({"answer": candidate, "evidence_ids": [], "reason": "direct"}, ensure_ascii=False),
                    "finish_reason": "stop",
                }

            with tempfile.TemporaryDirectory() as td:
                old = os.getcwd()
                try:
                    os.chdir(td)
                    with mock.patch.object(dsh_loop, "discover_model", return_value="mock-model"), \
                            mock.patch.object(dsh_loop, "call_model", side_effect=fake_call):
                        answer, outputs, trace_path, gate = dsh_loop.run_agent(
                            "http://unused", "0123456789abcdefKEY", prompt,
                        )
                    self.assertEqual(answer, candidate, f"gate overwritten candidate: {gate}")
                    # Final trace is published into workspace only after the run ends.
                    self.assertTrue(Path(trace_path).is_file())
                    self.assertEqual(Path(trace_path), (Path(td) / "agent_trace.jsonl").resolve())
                    self.assertTrue(Path(trace_path).read_text(encoding="utf-8").strip())
                    # Trace file must respect size cap (<4 MiB)
                    self.assertLess(Path(trace_path).stat().st_size, 4 * 1024 * 1024)
                finally:
                    os.chdir(old)

    def test_apply_unresolved_fallbacks_soft_reason_guard(self):
        with tempfile.TemporaryDirectory() as td:
            old = os.getcwd()
            loop = None
            try:
                os.chdir(td)
                loop = dsh_loop.AgentLoop("http://unused", "key", "计算结果")
                loop.state.answer = "具体候选答案42"
                out = loop._apply_unresolved_fallbacks(
                    {"ok": False, "reasons": ["no_evidence_support"]},
                    ["no_evidence_support"], "",
                )
                self.assertTrue(out["ok"])
                self.assertEqual(loop.state.answer, "具体候选答案42")
                self.assertIn("soft_gate_warning", out)
            finally:
                if loop is not None:
                    loop.state.trace.close()
                    loop.state.executor.close()
                os.chdir(old)

    def test_refusal_rescue_prompt_priority_and_no_mental_math_rules(self):
        self.assertIn("[Priority rule]", REFUSAL_RESCUE_PROMPT)
        self.assertIn("Never invent", REFUSAL_RESCUE_PROMPT)
        self.assertIn("Do NOT do mental arithmetic", REFUSAL_RESCUE_PROMPT)
        self.assertIn("Returning 无法确定 is correct", REFUSAL_RESCUE_PROMPT)
        self.assertNotIn("Never output 无法确定", REFUSAL_RESCUE_PROMPT)
        self.assertNotIn("normally sufficient", REFUSAL_RESCUE_PROMPT)
        self.assertNotIn("perform any arithmetic, encoding, checksum", REFUSAL_RESCUE_PROMPT)


class OutputsAndUseSkillTests(unittest.TestCase):
    def test_collect_outputs_captures_run_python_files_with_summaries(self):
        with tempfile.TemporaryDirectory() as td:
            old = os.getcwd()
            loop = None
            try:
                os.chdir(td)
                root = Path(td)
                (root / "downloads").mkdir()
                (root / "downloads" / "cached_page.html").write_text("<html>old cache</html>", encoding="utf-8")
                loop = dsh_loop.AgentLoop("http://unused", "key", "生成统计文件")
                st = loop.state
                # Write deliverable via run_python (NOT write_file)
                py_out = st.executor.run_python({
                    "code": "open('summary.csv', 'w', encoding='utf-8').write('name,count\\na,1\\nb,2\\n')",
                })
                self.assertNotIn("ERROR", py_out)
                st.executor.write_file({"path": "notes.txt", "content": "第一行结论：共 2 条\n更多说明\n"})
                st.answer = "已生成统计文件"
                outs = loop._collect_outputs()
                by_path = {o["path"]: o["content"] for o in outs}
                self.assertIn("summary.csv", by_path, by_path)
                self.assertIn("notes.txt", by_path, by_path)
                self.assertNotIn("downloads/cached_page.html", by_path)
                self.assertNotIn("agent_trace.jsonl", by_path)
                for k, desc in by_path.items():
                    self.assertNotIn("\\", k)
                    self.assertFalse(k.startswith("/"))
                    self.assertNotIn("..", k.split("/"))
                    self.assertTrue(desc.strip())
                    self.assertLess(len(desc), 400)
                self.assertIn("rows", by_path["summary.csv"])
                self.assertNotIn("\ufffd", by_path["notes.txt"])
            finally:
                if loop is not None:
                    loop.state.trace.close()
                    loop.state.executor.close()
                os.chdir(old)

    def test_use_skill_preserves_critical_sections_and_repeat_cache(self):
        with tempfile.TemporaryDirectory() as td:
            ex = ToolExecutor(Path(td))
            try:
                first = ex.use_skill({"name": "crypto_cipher", "max_chars": 6000})
                self.assertIn("## anti_patterns", first)
                self.assertIn("## exit_criteria", first)
                self.assertIn("## completion_criteria", first)
                self.assertLessEqual(len(first), 6600)
                second = ex.use_skill({"name": "crypto_cipher", "max_chars": 6000})
                self.assertTrue(second.startswith("[Note: playbook"), second[:120])
                self.assertLess(len(second), 3500)
                sec = ex.use_skill({"name": "crypto_cipher", "section": "anti_patterns"})
                self.assertIn("Do not answer ciphertext", sec)
            finally:
                ex.close()


class OcrRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import onnxruntime  # noqa: F401
        except Exception as exc:
            raise unittest.SkipTest(f"onnxruntime unavailable: {exc}")
        cls.ocr = _load_ocr_module()

    def _run_case(self, image, expected_needles):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "case.png"
            image.save(p)
            return self.ocr.ocr_image(str(p))

    def test_ocr_previously_missed_cases_now_detected(self):
        from PIL import Image, ImageDraw
        # 36px single title
        im = Image.new("RGB", (700, 110), "white"); d = ImageDraw.Draw(im)
        d.text((25, 30), "SILVER GATE 2026", fill=(10, 10, 10), font=_font(36))
        out = self._run_case(im, [])
        self.assertIn("SILVER GATE 2026", out, out)
        # Wide short label
        im = Image.new("RGB", (1100, 120), "white"); d = ImageDraw.Draw(im)
        d.text((300, 40), "42%", fill=(0, 0, 0), font=_font(24))
        self.assertIn("42%", self._run_case(im, []))
        # Single red line
        im = Image.new("RGB", (600, 100), "white"); d = ImageDraw.Draw(im)
        d.text((30, 35), "SECRET KEY 7788", fill=(230, 0, 0), font=_font(24))
        self.assertIn("7788", self._run_case(im, []))
        # Single blue line
        im = Image.new("RGB", (600, 100), "white"); d = ImageDraw.Draw(im)
        d.text((30, 35), "Blue code 9912", fill=(0, 60, 230), font=_font(24))
        self.assertIn("9912", self._run_case(im, []))

    def test_ocr_cjk_and_multi_line_still_accurate(self):
        from PIL import Image, ImageDraw
        im = Image.new("RGB", (500, 120), "white"); d = ImageDraw.Draw(im)
        d.text((20, 15), "第一行测试文字", fill=(0, 0, 0), font=_font(24, cjk=True))
        d.text((20, 60), "第二行密码答案", fill=(0, 0, 0), font=_font(24, cjk=True))
        out = self._run_case(im, [])
        self.assertIn("第一行测试文字", out, out)
        self.assertIn("第二行密码答案", out, out)
        im = Image.new("RGB", (700, 200), "white"); d = ImageDraw.Draw(im)
        for i, t in enumerate(["Alpha beta gamma 1", "Delta epsilon 234", "Report summary row", "Total amount 918", "Final line done"]):
            d.text((20, 10 + i * 36), t, fill=(0, 0, 0), font=_font(22))
        out = self._run_case(im, [])
        self.assertIn("5 line(s)", out, out)
        self.assertIn("918", out)

    def test_ocr_noise_and_solid_shapes_return_zero_lines(self):
        import numpy as np
        from PIL import Image, ImageDraw
        rng = np.random.default_rng(7)
        noise = Image.fromarray(rng.integers(180, 256, size=(200, 500, 3), dtype=np.uint8))
        out = self._run_case(noise, [])
        self.assertIn("no confident text lines", out, out)
        im = Image.new("RGB", (600, 250), "white"); d = ImageDraw.Draw(im)
        d.rectangle([30, 20, 500, 60], fill=(200, 30, 30))
        d.rectangle([30, 90, 450, 130], fill=(30, 160, 30))
        d.line([(20, 190), (580, 190)], fill=(0, 0, 0), width=3)
        out = self._run_case(im, [])
        self.assertIn("no confident text lines", out, out)


if __name__ == "__main__":
    unittest.main()
