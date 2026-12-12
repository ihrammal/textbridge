"""Isolation tests for the bundled OCR worker.

The worker runs in the bundled Python, so these tests start it as a subprocess with a stand-in
``paddleocr`` module. They check where the worker puts its writable caches, not OCR quality.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

WORKER = Path(__file__).resolve().parents[2] / "runtime" / "paddle" / "worker.py"


class WorkerCacheTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="tb-worker-"))
        stubs = self.root / "stubs"
        stubs.mkdir()
        (stubs / "paddleocr.py").write_text(
            "class PaddleOCR:\n"
            "    def __init__(self, *args, **kwargs):\n"
            "        pass\n",
            encoding="utf-8",
        )
        self.stubs = stubs

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def run_worker(self, cache_override):
        local = self.root / "localappdata"
        local.mkdir()
        env = os.environ.copy()
        env.update({
            "LOCALAPPDATA": str(local),
            "PYTHONPATH": str(self.stubs),
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        })
        if cache_override is None:
            env.pop("TEXTBRIDGE_OCR_CACHE", None)
        else:
            env["TEXTBRIDGE_OCR_CACHE"] = str(cache_override)
        completed = subprocess.run(
            [sys.executable, str(WORKER)],
            input="",
            text=True,
            capture_output=True,
            env=env,
            timeout=180,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return local

    def test_application_cache_override_is_used(self):
        # PaddleEngine passes the Alpha's own local data folder. The worker must honour it so an
        # alpha OCR run never writes into the published app's %LOCALAPPDATA%\TextBridge cache.
        override = self.root / "TextBridge Alpha" / "OcrCache"
        local = self.run_worker(override)
        self.assertTrue(override.is_dir())
        self.assertFalse((local / "TextBridge").exists())

    def test_standalone_run_keeps_the_published_layout(self):
        # Without the override (a worker started by hand) the historical folder is kept.
        local = self.run_worker(None)
        self.assertTrue((local / "TextBridge" / "OcrCache").is_dir())


if __name__ == "__main__":
    unittest.main()
