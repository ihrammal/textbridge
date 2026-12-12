"""Tests for the headless Pro command line: licence gates, exit codes and safe refusals.

Nothing here touches the network, the real licence, real settings or a real document. The licence
service is replaced with a stand-in, and every command that would read a file is stopped at its
gate before any work starts.
"""

import io
import json
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from textbridge import cli  # noqa: E402
from textbridge import licensing as L  # noqa: E402
from textbridge.services import automation  # noqa: E402
from textbridge.services.advanced_batch import BatchProfile  # noqa: E402


def fake_service(pro: bool = False, trial: str = "NotStarted") -> types.SimpleNamespace:
    snapshot = types.SimpleNamespace(
        # An ended trial leaves the Free edition, exactly as the real licence service reports it.
        edition=L.Edition.PRO if pro else L.Edition.FREE,
        trial=types.SimpleNamespace(status=types.SimpleNamespace(value=trial),
                                    days_remaining=0))
    service = types.SimpleNamespace(snapshot=snapshot)

    def check_feature(feature_id: str) -> bool:
        if feature_id not in L.PRO_FEATURES:
            raise ValueError(feature_id)
        return pro

    service.check_feature = check_feature
    service.refresh = lambda: snapshot
    return service


class CliTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="tb-cli-"))
        self.output = self.folder / "out"
        # Never read the real profile store while testing the CLI.
        self.profile_patch = patch.object(automation, "load_profile",
                                          lambda name=None: BatchProfile())
        self.profile_patch.start()

    def tearDown(self):
        self.profile_patch.stop()
        import shutil
        shutil.rmtree(self.folder, ignore_errors=True)

    def run_cli(self, argv, service):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(cli, "default_service", lambda: service):
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_info_needs_no_licence_and_lists_every_pro_capability(self):
        code, out, err = self.run_cli(["info", "--json"], fake_service(pro=False))
        self.assertEqual(code, automation.EXIT_OK)
        data = json.loads(out)
        self.assertEqual(data["edition"], "Free")
        self.assertEqual(data["product"], "TextBridge")
        self.assertEqual(len(data["pro_features"]), len(L.PRO_FEATURES))
        self.assertIn("large_documents", {item["id"] for item in data["pro_features"]})
        self.assertEqual(err, "")

    def test_info_can_be_read_in_arabic(self):
        code, out, _err = self.run_cli(["--language", "ar", "info"], fake_service())
        self.assertEqual(code, automation.EXIT_OK)
        self.assertTrue(any("\u0600" <= character <= "\u06ff" for character in out), out)

    def test_every_pro_command_is_refused_before_it_reads_anything_on_free(self):
        cases = {
            "recognize": ["recognize", "missing.png", "-o", str(self.output)],
            "export": ["export", "missing.png", "-o", str(self.output), "-f", "epub"],
            "structure": ["structure", "missing.png"],
            "tables": ["tables", "missing.png"],
            "proofread": ["proofread", "missing.png"],
            "translate": ["translate", "missing.png", "-o", str(self.output), "--target", "fr"],
            "batch": ["batch", "missing.png", "-o", str(self.output)],
            "monitor": ["monitor", str(self.folder), "-o", str(self.output)],
        }
        for name, argv in cases.items():
            with self.subTest(command=name):
                code, out, err = self.run_cli(argv, fake_service(pro=False))
                self.assertEqual(code, automation.EXIT_LICENCE)
                self.assertIn("Pro feature", err)
                self.assertIn("Nothing was changed", err)
                self.assertEqual(out, "")
                self.assertFalse(self.output.exists())

    def test_an_expired_trial_gets_its_own_explanation(self):
        code, _out, err = self.run_cli(["structure", "missing.png"],
                                       fake_service(pro=False, trial="Expired"))
        self.assertEqual(code, automation.EXIT_LICENCE)
        self.assertIn("trial has ended", err)

    def test_export_refuses_a_free_only_format(self):
        code, _out, err = self.run_cli(
            ["export", "missing.png", "-o", str(self.output), "-f", "txt"],
            fake_service(pro=True))
        self.assertEqual(code, automation.EXIT_USAGE)
        self.assertIn("Pro formats", err)
        self.assertFalse(self.output.exists())

    def test_translation_requires_explicit_consent(self):
        code, _out, err = self.run_cli(
            ["translate", "missing.png", "-o", str(self.output), "--target", "fr"],
            fake_service(pro=True))
        self.assertEqual(code, automation.EXIT_USAGE)
        self.assertIn("Nothing was sent", err)
        self.assertFalse(self.output.exists())

    def test_monitor_reports_a_missing_folder_without_creating_output(self):
        code, _out, err = self.run_cli(
            ["monitor", str(self.folder / "missing"), "-o", str(self.output)],
            fake_service(pro=True))
        self.assertEqual(code, automation.EXIT_USAGE)
        self.assertIn("does not exist", err)
        self.assertFalse(self.output.exists())

    def test_an_unknown_format_is_a_clear_failure_not_a_crash(self):
        code, _out, err = self.run_cli(
            ["recognize", "missing.png", "-o", str(self.output), "-f", "txt,docx,zip"],
            fake_service(pro=True))
        self.assertEqual(code, automation.EXIT_FAILED)
        self.assertIn("zip", err)
        self.assertFalse(self.output.exists())

    def test_no_command_prints_help_and_returns_usage(self):
        code, out, _err = self.run_cli([], fake_service())
        self.assertEqual(code, automation.EXIT_USAGE)
        self.assertIn("usage", out.lower())

    def test_console_entry_script_is_runnable_and_prints_the_version(self):
        # The installer ships this entry point as textbridge-cli.exe. Running the source script
        # proves the console build starts without wxPython. --version never reads a licence,
        # a setting or a document.
        repository = Path(__file__).resolve().parent.parent.parent
        script = repository / "TextBridgeCLI.py"
        self.assertTrue(script.is_file(), script)
        result = subprocess.run(
            [sys.executable, str(script), "--version"],
            capture_output=True, text=True, cwd=str(repository), timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("TextBridge CLI 2.0.0 Alpha 1", result.stdout)


if __name__ == "__main__":
    unittest.main()
