"""Tests for Phase 4 T11-T13: browser tool, apply_patch, document deep tools."""

from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
import urllib.parse
import zipfile
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from dsh import tools as dsh_tools  # noqa: E402
from dsh.config import settings  # noqa: E402

ATTACH_DIR = REPO / "skills" / "attachment_clues"
if str(ATTACH_DIR) not in sys.path:
    sys.path.insert(0, str(ATTACH_DIR))
import chart  # noqa: E402
import doc_tables  # noqa: E402


class ToolListTests(unittest.TestCase):
    def test_browser_and_apply_patch_schemas_registered(self):
        names = {t["function"]["name"] for t in dsh_tools.TOOLS}
        self.assertIn("browser", names)
        self.assertIn("apply_patch", names)
        browser = next(t for t in dsh_tools.TOOLS if t["function"]["name"] == "browser")
        props = browser["function"]["parameters"]["properties"]
        for key in ("action", "url", "selector", "wait_ms", "screenshot"):
            self.assertIn(key, props)


class BrowserToolTests(unittest.TestCase):
    def _executor(self, td: str):
        return dsh_tools.ToolExecutor(Path(td))

    def test_browser_blocked_private_url_never_launches(self):
        with tempfile.TemporaryDirectory() as td:
            ex = self._executor(td)
            for url in ("http://127.0.0.1:8000/", "http://169.254.169.254/latest", "http://localhost/x"):
                out = ex.execute("browser", {"action": "open", "url": url})
                self.assertIn("ERROR: browser blocked private/local URL", out)
            out_file = ex.execute("browser", {"action": "open", "url": (Path(td).parent / "outside.html").as_uri()})
            self.assertIn("blocked file URL outside", out_file)
            ex.close()

    def test_browser_unavailable_degrades_without_retry(self):
        with tempfile.TemporaryDirectory() as td:
            ex = self._executor(td)
            with mock.patch.dict(sys.modules, {"playwright": None, "playwright.sync_api": None}):
                out = ex.execute("browser", {"action": "open", "url": "data:text/html,<h1>x</h1>"})
            self.assertTrue(out.startswith("ERROR: browser unavailable"), out)
            saved = settings.browser_tool_enabled
            try:
                settings.browser_tool_enabled = False
                out2 = ex.execute("browser", {"action": "open", "url": "data:text/html,<h1>x</h1>"})
                self.assertIn("disabled by HB_BROWSER=0", out2)
                self.assertTrue(out2.startswith("ERROR: browser unavailable"), out2)
            finally:
                settings.browser_tool_enabled = saved
            ex.close()

    def test_browser_local_data_url_actions_and_artifacts(self):
        html = (
            "<html><head><title>Fixture Page</title></head><body>"
            "<h1 id='h'>Hello Browser</h1>"
            "<button id='b' onclick=\"document.getElementById('h').textContent='Clicked Now'\">Go</button>"
            "<input id='i'><div id='items'><p>one</p><p>two</p></div>"
            "<div style='height:2000px'>tall</div></body></html>"
        )
        url = "data:text/html," + urllib.parse.quote(html)
        with tempfile.TemporaryDirectory() as td:
            ex = self._executor(td)
            try:
                out = ex.execute("browser", {"action": "open", "url": url, "wait_ms": 50, "screenshot": True})
                if out.startswith("ERROR: browser unavailable"):
                    self.skipTest("browser runtime unavailable on this host: " + out[:120])
                self.assertIn("BROWSER OPEN ok", out)
                self.assertIn("Fixture Page", out)
                self.assertIn("Hello Browser", out)
                html_files = list((Path(td) / "downloads").glob("browser_page_*.html"))
                shot_files = list((Path(td) / "downloads").glob("browser_shot_*.png"))
                self.assertEqual(len(html_files), 1)
                self.assertEqual(len(shot_files), 1)
                self.assertGreater(shot_files[0].stat().st_size, 0)
                self.assertIn("Fixture Page", html_files[0].read_text(encoding="utf-8"))

                clicked = ex.execute("browser", {"action": "click", "selector": "#b", "wait_ms": 30})
                self.assertIn("BROWSER CLICK ok", clicked)
                self.assertIn("Clicked Now", clicked)
                extracted = ex.execute("browser", {"action": "extract", "selector": "#items p"})
                self.assertIn("BROWSER EXTRACT ok", extracted)
                self.assertIn("matches=2", extracted)
                self.assertIn("one", extracted)
                self.assertIn("two", extracted)
                typed = ex.execute("browser", {"action": "type", "selector": "#i", "text": "abc"})
                self.assertIn("BROWSER TYPE ok", typed)
                scrolled = ex.execute("browser", {"action": "scroll", "delta_y": 500, "wait_ms": 30})
                self.assertIn("BROWSER SCROLL ok", scrolled)
                closed = ex.execute("browser", {"action": "close"})
                self.assertIn("BROWSER CLOSED", closed)
            finally:
                ex.close()

    def test_browser_workspace_file_fixture_allowed(self):
        with tempfile.TemporaryDirectory() as td:
            fixture = Path(td) / "fixture.html"
            fixture.write_text("<html><body><p id='x'>local fixture</p></body></html>", encoding="utf-8")
            ex = self._executor(td)
            try:
                out = ex.execute("browser", {"action": "open", "url": fixture.as_uri(), "wait_ms": 30, "screenshot": False})
                if out.startswith("ERROR: browser unavailable"):
                    self.skipTest("browser runtime unavailable on this host")
                self.assertIn("BROWSER OPEN ok", out)
                self.assertIn("local fixture", out)
                self.assertNotIn("Saved screenshot:", out)
            finally:
                ex.close()


class ApplyPatchTests(unittest.TestCase):
    def test_old_new_dry_run_and_apply_reports_hit_lines(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "pkg" / "calc.py"
            target.parent.mkdir(parents=True)
            target.write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
            ex = dsh_tools.ToolExecutor(Path(td))
            dry = ex.execute("apply_patch", {
                "path": "pkg/calc.py", "old": "    return a - b", "new": "    return a + b", "dry_run": True,
            })
            self.assertIn("PATCH DRY-RUN OK", dry)
            self.assertIn("pkg/calc.py (+1/-1)", dry)
            self.assertIn("pkg/calc.py:2", dry)
            self.assertIn("a - b", target.read_text(encoding="utf-8"))
            applied = ex.execute("apply_patch", {
                "path": "pkg/calc.py", "old": "    return a - b", "new": "    return a + b",
            })
            self.assertIn("PATCH APPLIED", applied)
            self.assertIn("pkg/calc.py:2", applied)
            self.assertIn("return a + b", target.read_text(encoding="utf-8"))
            self.assertIn("pkg/calc.py", ex.written_files)

    def test_conflict_and_ambiguous_fragment_leave_files_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "a.py"
            b = Path(td) / "b.py"
            a.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
            b.write_text("one\ntwo\n", encoding="utf-8")
            ex = dsh_tools.ToolExecutor(Path(td))
            # Multi-file unified diff: first file valid, second file context conflicts -> atomic rollback.
            diff = (
                "--- a/a.py\n+++ b/a.py\n@@ -1,3 +1,3 @@\n alpha\n-beta\n+BETA\n gamma\n"
                "--- a/b.py\n+++ b/b.py\n@@ -1,2 +1,2 @@\n one\n-MISSING\n+TWO\n"
            )
            out = ex.execute("apply_patch", {"patch": diff})
            self.assertTrue(out.startswith("ERROR: patch failed"), out)
            self.assertIn("rolled back", out)
            self.assertEqual(a.read_text(encoding="utf-8"), "alpha\nbeta\ngamma\n")
            self.assertEqual(b.read_text(encoding="utf-8"), "one\ntwo\n")
            # Ambiguous old fragment without replace_all fails.
            a.write_text("x = 1\nx = 1\n", encoding="utf-8")
            amb = ex.execute("apply_patch", {"path": "a.py", "old": "x = 1", "new": "x = 2"})
            self.assertIn("ERROR: patch failed", amb)
            self.assertIn("matches 2 locations", amb)
            self.assertEqual(a.read_text(encoding="utf-8"), "x = 1\nx = 1\n")
            # Missing fragment fails.
            miss = ex.execute("apply_patch", {"path": "a.py", "old": "not there", "new": "x"})
            self.assertIn("old fragment not found", miss)

    def test_unified_diff_success_and_tests_pass_after_patch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "tests").mkdir()
            (root / "calc.py").write_text(
                "def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n",
                encoding="utf-8",
            )
            (root / "tests" / "test_calc.py").write_text(
                "import unittest\nimport calc\n\nclass T(unittest.TestCase):\n"
                "    def test_add(self):\n        self.assertEqual(calc.add(2, 3), 5)\n"
                "    def test_mul(self):\n        self.assertEqual(calc.mul(3, 4), 12)\n",
                encoding="utf-8",
            )
            import subprocess
            py = sys.executable
            env = {k: v for k, v in os.environ.items() if not k.startswith("HB_")}
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            before = subprocess.run([py, "-m", "unittest", "discover", "-s", "tests"], cwd=td, env=env, capture_output=True, text=True)
            self.assertNotEqual(before.returncode, 0)
            ex = dsh_tools.ToolExecutor(root)
            diff = (
                "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n"
            )
            out = ex.execute("apply_patch", {"patch": diff})
            self.assertIn("PATCH APPLIED", out)
            self.assertIn("calc.py:1-2", out)
            after = subprocess.run([py, "-m", "unittest", "discover", "-s", "tests"], cwd=td, env=env, capture_output=True, text=True)
            self.assertEqual(after.returncode, 0, after.stderr + after.stdout)
            saved = settings.apply_patch_enabled
            try:
                settings.apply_patch_enabled = False
                off = ex.execute("apply_patch", {"path": "calc.py", "old": "a + b", "new": "a - b"})
                self.assertIn("disabled by HB_APPLY_PATCH=0", off)
            finally:
                settings.apply_patch_enabled = saved


class DocTablesTests(unittest.TestCase):
    def _make_xlsx(self, path: Path) -> None:
        wb = (
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>'
        )
        rels = (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            'Target="worksheets/sheet1.xml"/></Relationships>'
        )
        sheet = (
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            '<row r="1"><c r="A1" t="inlineStr"><is><t>ID</t></is></c><c r="B1" t="inlineStr"><is><t>Value</t></is></c></row>'
            '<row r="2"><c r="A2" t="inlineStr"><is><t>A1</t></is></c><c r="B2"><v>10</v></c></row>'
            '<row r="3"><c r="A3" t="inlineStr"><is><t>B2</t></is></c><c r="B3"><v>20</v></c></row>'
            '<row r="4"><c r="A4" t="inlineStr"><is><t>D4</t></is></c><c r="B4"><v>30</v></c></row>'
            '</sheetData></worksheet>'
        )
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("xl/workbook.xml", wb)
            zf.writestr("xl/_rels/workbook.xml.rels", rels)
            zf.writestr("xl/worksheets/sheet1.xml", sheet)

    def _make_pdf(self, path: Path) -> None:
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        writer = PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})
        })
        data = (
            "BT /F1 12 Tf 1 0 0 1 72 720 Tm (ID) Tj ET\n"
            "BT /F1 12 Tf 1 0 0 1 200 720 Tm (Value) Tj ET\n"
            "BT /F1 12 Tf 1 0 0 1 72 700 Tm (A1) Tj ET\n"
            "BT /F1 12 Tf 1 0 0 1 200 700 Tm (12.5) Tj ET\n"
            "BT /F1 12 Tf 1 0 0 1 72 680 Tm (B2) Tj ET\n"
            "BT /F1 12 Tf 1 0 0 1 200 680 Tm (7) Tj ET\n"
        ).encode("utf-8")
        stream = DecodedStreamObject()
        stream.set_data(data)
        page[NameObject("/Contents")] = writer._add_object(stream)
        buf = io.BytesIO()
        writer.write(buf)
        path.write_bytes(buf.getvalue())

    def test_multi_csv_xlsx_cross_summary(self):
        with tempfile.TemporaryDirectory() as td:
            csv_path = Path(td) / "a.csv"
            xlsx_path = Path(td) / "b.xlsx"
            csv_path.write_text("ID,Value\nA1,5\nB2,7\nC3,9\nA1,1\n", encoding="utf-8")
            self._make_xlsx(xlsx_path)
            out = doc_tables.cross_summarize([csv_path, xlsx_path], key="ID")
            self.assertIn("CROSS_SUMMARY files=2", out)
            self.assertIn("a.csv :: a.csv] data_rows=4 columns=2", out)
            self.assertIn("b.xlsx :: Data] data_rows=3 columns=2", out)
            self.assertIn("numeric Value: n=4 sum=22 mean=5.5", out)
            self.assertIn("numeric Value: n=3 sum=60 mean=20", out)
            self.assertIn("KEY_OVERLAP key='ID' sources=2 shared_keys=2 union_keys=4", out)
            self.assertIn("only_in[a.csv :: a.csv]=1 only_in[b.xlsx :: Data]=1 both=2", out)
            self.assertIn("duplicates=1", out)
            tables = doc_tables.load_tables(xlsx_path)
            self.assertEqual(tables[0]["sheet"], "Data")
            self.assertEqual(tables[0]["rows"][1], ["A1", "10"])

    def test_pdf_table_extraction_pypdf_and_missing_library_hint(self):
        with tempfile.TemporaryDirectory() as td:
            pdf_path = Path(td) / "table.pdf"
            self._make_pdf(pdf_path)
            out = doc_tables.pdf_tables(pdf_path)
            self.assertIn("PDF_TABLES file=table.pdf", out)
            self.assertTrue("mode=pypdf-coords tables=1" in out or "mode=pdfplumber" in out, out)
            self.assertIn("ID | Value", out)
            self.assertIn("A1 | 12.5", out)
            self.assertIn("B2 | 7", out)
            with mock.patch.dict(sys.modules, {"pdfplumber": None, "pypdf": None}):
                degraded = doc_tables.pdf_tables(pdf_path)
            self.assertIn("plain-text-fallback", degraded)
            self.assertIn("neither pdfplumber nor pypdf installed", degraded)

    def test_chart_y_calibration_numbers_and_extrema(self):
        cal = chart.fit_y_calibration([100, 200, 300], [30, 20, 10])
        self.assertIsNotNone(cal)
        self.assertAlmostEqual(cal["slope"], -0.1, places=6)
        self.assertAlmostEqual(cal["intercept"], 40.0, places=6)
        self.assertAlmostEqual(chart.y_value_from_norm(0.0, {"y0": 100, "y1": 300}, cal), 30.0, places=6)
        self.assertAlmostEqual(chart.y_value_from_norm(1.0, {"y0": 100, "y1": 300}, cal), 10.0, places=6)
        self.assertIsNone(chart.fit_y_calibration([0, 1, 2], [1, 5, 2]))
        self.assertIsNone(chart.fit_y_calibration([1], [1]))

        from PIL import Image, ImageDraw
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "chart.png"
            im = Image.new("RGB", (420, 280), "white")
            draw = ImageDraw.Draw(im)
            draw.line([(45, 20), (45, 235), (405, 235)], fill=(40, 40, 40), width=2)
            draw.line([(55, 80), (395, 170)], fill=(245, 130, 20), width=4)
            im.save(path)
            fake_ticks = {"x": [55, 200, 395], "y": [235, 20]}
            fake_labels = {
                "x_labels": [{"x": 55, "y": 240, "value": 1, "raw": "1"}, {"x": 395, "y": 240, "value": 3, "raw": "3"}],
                "y_labels": [{"x": 20, "y": 235, "value": 0, "raw": "0"}, {"x": 20, "y": 20, "value": 100, "raw": "100"}],
            }
            with mock.patch.object(chart, "_detect_tick_pixels", return_value=fake_ticks), \
                 mock.patch.object(chart, "_detect_axis_ticks", return_value=fake_labels):
                report = chart.analyze_chart(str(path), x_values=[1, 2, 3], x_range=(1, 3))
                nums = chart.extract_chart_numbers(str(path), x_values=[1, 2, 3], x_range=(1, 3))
            self.assertIn("y_value_calibration:", report)
            self.assertIn("y_values_est", report)
            self.assertIn("extrema", report)
            self.assertIsNotNone(nums["y_calibration"])
            self.assertEqual(len(nums["samples"]), 3)
            self.assertTrue(nums["samples"][0]["y_values"])
            self.assertIn("extrema", nums)
            # Orange line falls from high (y=80) to low (y=170) => calibrated value decreases.
            s_name = nums["series"][0]
            vals = [s["y_values"][s_name] for s in nums["samples"] if s_name in s["y_values"]]
            self.assertGreater(vals[0], vals[-1])


if __name__ == "__main__":
    unittest.main()