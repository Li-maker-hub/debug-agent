"""Strict-sandbox runtime file-access audit tests for run_python."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

AGENT_DIR = Path(__file__).resolve().parents[1]
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from dsh.config import settings as dsh_settings  # noqa: E402
from dsh.tools import ToolExecutor  # noqa: E402


def _dynamic_path_expr(path):
    """Build a Python expression without a contiguous drive-path literal."""
    parts = Path(path).as_posix().split("/")
    return " + '/' + ".join(repr(part) for part in parts)


class StrictSandboxPathTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmp.name)
        self.root = self.tmp_root / "workspace"
        self.root.mkdir()
        self._patch = mock.patch.object(dsh_settings, "strict_sandbox", True)
        self._patch.start()
        self.addCleanup(self._patch.stop)
        self.addCleanup(self._tmp.cleanup)
        self.tools = ToolExecutor(self.root)

    def test_allows_workspace_read_write_and_imports(self):
        (self.root / "data.txt").write_text("hello 41\n", encoding="utf-8")
        (self.root / "helper.py").write_text(
            "def add(a, b):\n    return a + b\n",
            encoding="utf-8",
        )
        code = (
            "import json, math, helper\n"
            "text = open('data.txt', encoding='utf-8').read().strip()\n"
            "with open('out.txt', 'w', encoding='utf-8') as fh:\n"
            "    fh.write(json.dumps({'text': text, 'math': int(math.sqrt(16)), "
            "'sum': helper.add(2, 3)}))\n"
            "print(open('out.txt', encoding='utf-8').read())\n"
        )
        out = self.tools.run_python({"code": code})
        self.assertNotIn("strict sandbox", out)
        self.assertIn('"sum": 5', out)
        self.assertIn('"math": 4', out)
        self.assertTrue((self.root / "out.txt").is_file())

    def test_allows_integer_fd_open(self):
        (self.root / "fd.txt").write_text("fd-ok", encoding="utf-8")
        code = (
            "import os\n"
            "fd = os.open('fd.txt', os.O_RDONLY)\n"
            "with os.fdopen(fd, 'r', encoding='utf-8') as fh:\n"
            "    print(fh.read())\n"
        )
        out = self.tools.run_python({"code": code})
        self.assertNotIn("strict sandbox", out)
        self.assertIn("fd-ok", out)

    def test_blocks_reading_outside_absolute_path(self):
        expr = _dynamic_path_expr("C:/Windows/win.ini")
        out = self.tools.run_python({
            "code": f"p = {expr}\nprint(open(p).read()[:20])\n",
        })
        self.assertIn("strict sandbox blocked path", out)
        self.assertIn("win.ini", out)

    def test_blocks_parent_directory_escape(self):
        (self.tmp_root / "secret.txt").write_text("TOP-SECRET", encoding="utf-8")
        out = self.tools.run_python({"code": "print(open('../secret.txt').read())\n"})
        self.assertIn("strict sandbox blocked path", out)
        self.assertNotIn("TOP-SECRET", out)

    def test_blocks_writing_outside_allowed_paths(self):
        outside = Path(tempfile.gettempdir()).parent / f"dsh_sandbox_outside_write_{os.getpid()}.txt"
        expr = _dynamic_path_expr(outside)
        self.addCleanup(lambda: outside.exists() and outside.unlink())
        out = self.tools.run_python({
            "code": f"p = {expr}\nopen(p, 'w').write('bad')\nprint('WROTE')\n",
        })
        self.assertIn("strict sandbox blocked path", out)
        self.assertNotIn("WROTE", out)
        self.assertFalse(outside.exists())

    def test_strict_runner_imports_scientific_packages_after_minus_s(self):
        out = self.tools.run_python({
            "code": (
                "import numpy, PIL, onnxruntime\n"
                "print('IMPORT_OK', numpy.__name__, PIL.__name__, onnxruntime.__name__)\n"
            ),
        })
        self.assertNotIn("ModuleNotFoundError", out)
        self.assertIn("IMPORT_OK numpy PIL onnxruntime", out)

    def test_strict_runner_ignores_host_sitecustomize_os_remove_shim(self):
        shim_dir = self.tmp_root / "host_shim"
        shim_dir.mkdir()
        marker = shim_dir / "sitecustomize_loaded.txt"
        (shim_dir / "sitecustomize.py").write_text(
            "import os\n"
            f"open({str(marker)!r}, 'w').write('loaded')\n"
            "_orig_remove = os.remove\n"
            "def _safe_remove(path):\n"
            "    return _orig_remove(path)\n"
            "os.remove = _safe_remove\n",
            encoding="utf-8",
        )
        outside_file = Path(tempfile.gettempdir()).parent / f"dsh_sandbox_shim_remove_{os.getpid()}.txt"
        outside_file.write_text("keep", encoding="utf-8")
        self.addCleanup(lambda: outside_file.exists() and outside_file.unlink())
        code = (
            "import os\n"
            "print('REMOVE_NAME', getattr(os.remove, '__name__', ''))\n"
            f"f = {_dynamic_path_expr(outside_file)}\n"
            "try:\n"
            "    os.remove(f)\n"
            "except PermissionError as exc:\n"
            "    print('BLOCKED strict sandbox blocked path', exc)\n"
        )
        old_pythonpath = os.environ.get("PYTHONPATH", "")
        with mock.patch.dict(os.environ, {"PYTHONPATH": str(shim_dir) + os.pathsep + old_pythonpath}):
            out = self.tools.run_python({"code": code})
        self.assertIn("REMOVE_NAME remove", out)
        self.assertIn("BLOCKED strict sandbox blocked path", out)
        self.assertFalse(marker.exists())
        self.assertTrue(outside_file.is_file())

    def test_blocks_os_directory_and_mutation_events_outside(self):
        outside_dir = Path(tempfile.gettempdir()).parent / f"dsh_sandbox_outside_dir_{os.getpid()}"
        outside_file = Path(tempfile.gettempdir()).parent / f"dsh_sandbox_outside_remove_{os.getpid()}.txt"
        outside_file.write_text("keep", encoding="utf-8")
        self.addCleanup(lambda: outside_file.exists() and outside_file.unlink())
        (self.root / "keep.txt").write_text("keep-local", encoding="utf-8")
        code = (
            "import os\n"
            f"d = {_dynamic_path_expr(outside_dir)}\n"
            f"f = {_dynamic_path_expr(outside_file)}\n"
            "for label, fn in [\n"
            "    ('listdir', lambda: os.listdir(d)),\n"
            "    ('scandir', lambda: list(os.scandir(d))),\n"
            "    ('mkdir', lambda: os.mkdir(d)),\n"
            "    ('remove', lambda: os.remove(f)),\n"
            "    ('rename', lambda: os.rename('keep.txt', d)),\n"
            "]:\n"
            "    try:\n"
            "        fn()\n"
            "    except PermissionError as exc:\n"
            "        print('BLOCKED', label, exc)\n"
            "print('LOCAL_EXISTS', os.path.exists('keep.txt'))\n"
        )
        out = self.tools.run_python({"code": code})
        for label in ("listdir", "scandir", "mkdir", "remove", "rename"):
            self.assertIn(f"BLOCKED {label} strict sandbox blocked path", out)
        self.assertIn("LOCAL_EXISTS True", out)
        self.assertTrue((self.root / "keep.txt").is_file())
        self.assertFalse(outside_dir.exists())
        self.assertTrue(outside_file.is_file())


if __name__ == "__main__":
    unittest.main()