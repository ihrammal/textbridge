"""Tests for the new Pro dialogs and the main window gates that open them.

Every dialog is built with stand-ins for disk checks, credential storage, the OCR engine and the
online providers. Nothing here touches the network, Windows Credential Manager, the Alpha profile
or a real document, and no test starts a background OCR job.
"""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ["TEXTBRIDGE_NO_SPEECH"] = "1"

import wx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_licensing import MACHINE, MemoryStore  # noqa: E402
from test_ui import UiTestCase, has_arabic  # noqa: E402
from textbridge import i18n  # noqa: E402
from textbridge import licensing as L  # noqa: E402
from textbridge.a11y import accessible_name  # noqa: E402
from textbridge.services import folder_monitor  # noqa: E402
from textbridge.services.advanced_batch import BatchQueue, DONE, FAILED, ProfileStore  # noqa: E402
from textbridge.services.ocr_types import (OcrLine, OcrPageResult, OcrSpan, RecognizedPage,  # noqa: E402
                                           RecognitionDocument)
from textbridge.services.proofreading import ProofreadingOptions  # noqa: E402
from textbridge.settings import Settings  # noqa: E402
from textbridge.ui import main_frame, pro_dialogs  # noqa: E402
from textbridge.ui.main_frame import MainFrame  # noqa: E402


def pump(condition, timeout=4.0):
    """Yields the window loop until a background thread hands its result over."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        wx.GetApp().Yield()
        if condition():
            return True
        time.sleep(0.01)
    wx.GetApp().Yield()
    return bool(condition())


def line(text, box, words=None):
    return OcrLine(text, 95.0, box, tuple(words or ()))


def span(text, box):
    return OcrSpan(text, box)


def make_document(lines, text=None):
    body = text if text is not None else "\n".join(item.text for item in lines)
    result = OcrPageResult(body, tuple(lines), 1000, 1000)
    page = RecognizedPage(1, "scan.png", body, result=result, start=0, end=len(body))
    return RecognitionDocument(plain_text=body, pages=[page])


def structure_document():
    return make_document((
        line("Report Title", (50, 90, 650, 150)),
        line("Introduction", (50, 180, 400, 220)),
        line("First paragraph line", (50, 240, 700, 260)),
        line("second paragraph line", (50, 265, 700, 285)),
        line("- a list item", (50, 340, 300, 360)),
        line("Table 1: Results", (50, 400, 300, 420)),
        line("12", (380, 970, 420, 990)),
    ))


def table_document():
    return make_document((
        line("Name Score", (10, 10, 380, 30), (
            span("Name", (10, 10, 70, 30)), span("Score", (300, 10, 380, 30)))),
        line("Sara 95", (10, 40, 380, 60), (
            span("Sara", (10, 40, 60, 60)), span("95", (300, 40, 330, 60)))),
        line("Omar 88", (10, 70, 380, 90), (
            span("Omar", (10, 70, 60, 90)), span("88", (300, 70, 330, 90)))),
    ))


class _FakeFileDialog:
    """A save dialog that returns the target set by the test."""

    target = ""
    opened = 0

    def __init__(self, *args, **kwargs):
        type(self).opened += 1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ShowModal(self):
        return wx.ID_OK

    def GetPath(self):
        return type(self).target


class _FakeDirDialog:
    target = ""

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ShowModal(self):
        return wx.ID_OK

    def GetPath(self):
        return type(self).target


class StructureDialogTests(UiTestCase):
    def make_dialog(self, document=None):
        dialog = pro_dialogs.StructureDialog(None, self.announcer,
                                             document or structure_document())
        self.addCleanup(dialog.Destroy)
        return dialog

    def test_outline_blocks_and_names_are_exposed(self):
        dialog = self.make_dialog()
        self.assertGreater(dialog.blocks.GetCount(), 2)
        self.assertIn("Report Title", dialog.outline.GetValue())
        self.assertFalse(dialog.blocks.IsEmpty())
        for control in (dialog.blocks, dialog.outline, dialog.kind, dialog.move_up_button,
                        dialog.move_down_button, dialog.apply_kind_button, dialog.warnings,
                        dialog.apply_button, dialog.close_button):
            self.assertTrue(accessible_name(control).strip(), "every control has a name")

    def test_a_block_can_be_moved_and_reclassified(self):
        dialog = self.make_dialog()
        dialog.blocks.SetSelection(0)
        original = [block.text for block in dialog._blocks]
        dialog._on_move_down(None)
        moved = [block.text for block in dialog._blocks]
        self.assertEqual(moved[:2], original[1::-1])
        self.assertEqual(dialog.blocks.GetSelection(), 1)
        self.assertIn("moved down", dialog.status.control.GetValue())

        dialog.blocks.SetSelection(0)
        dialog.kind.SetSelection(pro_dialogs._BLOCK_KINDS.index(pro_dialogs.PARAGRAPH))
        dialog._on_apply_kind(None)
        self.assertEqual(dialog._blocks[0].kind, pro_dialogs.PARAGRAPH)
        self.assertIn("kind was changed", dialog.status.control.GetValue())

    def test_apply_confirms_and_returns_the_block_text(self):
        dialog = self.make_dialog()
        ended = []
        dialog.EndModal = lambda code: ended.append(code)
        with patch.object(pro_dialogs, "confirm", lambda *a, **k: True):
            dialog._on_apply(None)
        self.assertEqual(ended, [wx.ID_OK])
        self.assertTrue(dialog.result_text)
        self.assertIn("Report Title", dialog.result_text)

    def test_declining_apply_keeps_the_dialog_open_and_changes_nothing(self):
        dialog = self.make_dialog()
        ended = []
        dialog.EndModal = lambda code: ended.append(code)
        with patch.object(pro_dialogs, "confirm", lambda *a, **k: False):
            dialog._on_apply(None)
        self.assertEqual(ended, [])
        self.assertIsNone(dialog.result_text)

    def test_an_empty_document_is_reported_without_guessing(self):
        dialog = self.make_dialog(make_document((), text=""))
        self.assertEqual(dialog.blocks.GetCount(), 0)
        self.assertIn("No text blocks", dialog.status.control.GetValue())

    def test_every_control_is_arabic_and_right_to_left(self):
        i18n.configure("ar")
        dialog = self.make_dialog()
        self.assertTrue(has_arabic(dialog.GetTitle()))
        self.assertEqual(dialog.GetLayoutDirection(), wx.Layout_RightToLeft)


class TablesDialogTests(UiTestCase):
    def make_dialog(self, document=None):
        dialog = pro_dialogs.TablesDialog(None, self.announcer,
                                          document or table_document(), "Report")
        self.addCleanup(dialog.Destroy)
        return dialog

    def test_detected_tables_expose_every_cell_and_a_warning(self):
        dialog = self.make_dialog()
        self.assertEqual(dialog.table_list.GetCount(), 1)
        self.assertIn("3 rows", dialog.table_list.GetString(0))
        self.assertEqual(dialog.cell_list.GetCount(), 6)
        self.assertIn("Sara", dialog.cell_list.GetString(2))
        self.assertIn("approximate", dialog.warning_box.GetValue())
        self.assertIn("confidence", dialog.warning_box.GetValue().lower())
        for control in (dialog.table_list, dialog.cell_list, dialog.warning_box, dialog.edit_button,
                        dialog.csv_button, dialog.xlsx_button, dialog.insert_button):
            self.assertTrue(accessible_name(control).strip())

    def test_csv_export_writes_the_detected_table(self):
        dialog = self.make_dialog()
        target = self.folder / "tables.csv"
        _FakeFileDialog.target = str(target)
        with patch.object(pro_dialogs.wx, "FileDialog", new=lambda *a, **k: _FakeFileDialog()):
            dialog._on_csv(None)
        self.assertTrue(target.is_file())
        text = target.read_text(encoding="utf-8-sig")
        self.assertIn("Name", text)
        self.assertIn("Sara", text)
        self.assertIn("Saved", dialog.status.control.GetValue())

    def test_insert_returns_the_accessible_table_text(self):
        dialog = self.make_dialog()
        ended = []
        dialog.EndModal = lambda code: ended.append(code)
        with patch.object(pro_dialogs, "confirm", lambda *a, **k: True):
            dialog._on_insert(None)
        self.assertEqual(ended, [wx.ID_OK])
        self.assertIn("Table 1", dialog.result_text)
        self.assertIn("Sara", dialog.result_text)

    def test_a_document_without_a_table_disables_every_action(self):
        dialog = self.make_dialog(make_document((line("Plain text only", (10, 10, 400, 30)),)))
        self.assertEqual(dialog.table_list.GetCount(), 0)
        self.assertIn("No tables were detected", dialog.warning_box.GetValue())
        self.assertFalse(dialog.csv_button.IsEnabled())
        self.assertFalse(dialog.xlsx_button.IsEnabled())
        self.assertFalse(dialog.insert_button.IsEnabled())


class ProofreadingDialogTests(UiTestCase):
    def make_dialog(self, text="This is is a test.", options=None):
        patchers = [
            patch.object(pro_dialogs, "load_dictionary", lambda: []),
            patch.object(pro_dialogs, "save_dictionary", lambda words: True),
        ]
        for item in patchers:
            item.start()
            self.addCleanup(item.stop)
        dialog = pro_dialogs.ProofreadingDialog(None, self.announcer, text, options=options)
        self.addCleanup(dialog.Destroy)
        return dialog

    def test_problems_are_listed_with_an_explanation_and_no_change(self):
        dialog = self.make_dialog()
        self.assertGreater(dialog.issue_list.GetCount(), 0)
        self.assertIn("Text:", dialog.detail.GetValue())
        self.assertIn("Nothing was changed", dialog.status.control.GetValue())
        for control in (dialog.issue_list, dialog.detail, dialog.summary, dialog.apply_button,
                        dialog.apply_all_button, dialog.dictionary_button, dialog.report_button,
                        dialog.close_button, dialog.cancel_button):
            self.assertTrue(accessible_name(control).strip())

    def test_one_suggestion_changes_only_the_review_copy(self):
        dialog = self.make_dialog()
        corrected = []
        dialog.EndModal = lambda code: corrected.append(code)
        dialog._on_apply(None)
        self.assertIn("review copy", dialog.status.control.GetValue())
        with patch.object(pro_dialogs, "confirm", lambda *a, **k: True):
            dialog._on_use_text(None)
        self.assertEqual(corrected, [wx.ID_OK])
        self.assertEqual(dialog.result_text, "This is a test.")

    def test_apply_all_asks_first_and_reanalyzes(self):
        dialog = self.make_dialog("This is is a test, too.")
        shown = []

        def answer(parent, message, title="TextBridge"):
            shown.append(message)
            return True

        with patch.object(pro_dialogs, "confirm", answer):
            dialog._on_apply_all(None)
        self.assertTrue(shown)
        self.assertIn("suggestions were applied", dialog.status.control.GetValue())
        self.assertEqual(dialog._text, "This is a test, too.")

    def test_use_text_without_any_change_closes_without_asking(self):
        dialog = self.make_dialog()
        ended = []
        dialog.EndModal = lambda code: ended.append(code)
        dialog._text = dialog._document.plain_text if dialog._document is not None else dialog._text
        dialog._on_use_text(None)
        self.assertEqual(ended, [wx.ID_CANCEL])
    def test_a_clean_document_disables_every_suggestion_action(self):
        options = ProofreadingOptions(check_low_confidence=False, check_numbers=False,
                                      check_punctuation=False, check_arabic=False,
                                      check_repeated=False, check_brackets=False,
                                      check_dictionary=False)
        dialog = self.make_dialog("A perfectly ordinary sentence.", options)
        self.assertEqual(dialog.issue_list.GetCount(), 0)
        self.assertFalse(dialog.apply_button.IsEnabled())
        self.assertFalse(dialog.apply_all_button.IsEnabled())
        self.assertIn("No likely OCR problems", dialog.detail.GetValue())

    def test_a_report_is_saved_as_read_only_text(self):
        dialog = self.make_dialog()
        target = self.folder / "proofreading.txt"
        _FakeFileDialog.target = str(target)
        with patch.object(pro_dialogs.wx, "FileDialog", new=lambda *a, **k: _FakeFileDialog()):
            dialog._on_report(None)
        self.assertTrue(target.is_file())
        report = target.read_text(encoding="utf-8")
        self.assertIn("proofreading report", report.lower())
        self.assertIn("Nothing was changed", report)


class TranslationDialogTests(UiTestCase):
    def make_dialog(self, text="مرحبا بالعالم", saved=""):
        patchers = [
            patch.object(pro_dialogs, "get_secret", lambda provider: saved),
            patch.object(pro_dialogs, "set_secret", lambda provider, key: None),
            patch.object(pro_dialogs, "delete_secret", lambda provider: True),
            patch.object(pro_dialogs, "notify", lambda *a, **k: None),
        ]
        for item in patchers:
            item.start()
            self.addCleanup(item.stop)
        dialog = pro_dialogs.TranslationDialog(None, self.announcer, text)
        self.addCleanup(dialog.Destroy)
        return dialog

    def test_provider_choice_resets_consent_and_shows_the_saved_key_state(self):
        dialog = self.make_dialog(saved="")
        self.assertIn("No key is saved", dialog.key_note.GetLabel())
        self.assertIn("Gemini", dialog.consent_check.GetLabel())
        dialog.consent_check.SetValue(True)
        dialog.provider.SetSelection(1)
        dialog._on_provider(None)
        self.assertFalse(dialog.consent_check.GetValue(), "consent is asked again for another provider")
        self.assertIn("OpenAI", dialog.consent_check.GetLabel())
        self.assertTrue(dialog.model_box.GetValue())

    def test_a_saved_key_is_never_shown_on_screen(self):
        dialog = self.make_dialog(saved="sk-existing")
        self.assertIn("A key is saved", dialog.key_note.GetLabel())
        self.assertNotIn("sk-existing", dialog.key_note.GetLabel())
        dialog.key_box.SetValue("sk-new")
        dialog._on_save_key(None)
        self.assertEqual(dialog.key_box.GetValue(), "")
        self.assertIn("Credential Manager", dialog.key_note.GetLabel())

    def test_nothing_is_sent_without_consent_or_a_key(self):
        dialog = self.make_dialog(saved="")
        dialog._on_translate(None)
        self.assertIn("consent check box", dialog.status.control.GetValue())
        dialog.consent_check.SetValue(True)
        dialog._on_translate(None)
        self.assertIn("API key", dialog.status.control.GetValue())
        self.assertFalse(dialog._busy)

    def test_a_translation_is_reviewed_before_it_is_inserted(self):
        dialog = self.make_dialog()
        result = SimpleNamespace(text="Hello world", source_language="ar", target_language="en")
        with patch.object(pro_dialogs, "translate", lambda *a, **k: result), \
                patch.object(pro_dialogs, "confirm", lambda *a, **k: True):
            dialog.consent_check.SetValue(True)
            dialog.key_box.SetValue("sk-test")
            dialog._on_translate(None)
            self.assertTrue(pump(lambda: dialog._thread is None and dialog.use_button.IsEnabled()))
        self.assertIn("Hello world", dialog.review.GetValue())
        self.assertIn("مرحبا بالعالم", dialog.review.GetValue())
        self.assertIn("--- Original", dialog.review.GetValue())

        ended = []
        dialog.EndModal = lambda code: ended.append(code)
        with patch.object(pro_dialogs, "confirm", lambda *a, **k: True):
            dialog._on_use(None)
        self.assertEqual(ended, [wx.ID_OK])
        self.assertIn("Hello world", dialog.result_text)
        self.assertIn("مرحبا بالعالم", dialog.result_text)

    def test_a_provider_error_keeps_the_review_empty_and_disables_insert(self):
        dialog = self.make_dialog()
        dialog._finished(None, "The provider refused the key.")
        self.assertIn("refused", dialog.status.control.GetValue())
        self.assertFalse(dialog.use_button.IsEnabled())
        self.assertEqual(dialog.review.GetValue(), "")


class AdvancedBatchDialogTests(UiTestCase):
    def make_dialog(self, paths=None):
        queue = self.folder / "queue.json"
        profiles = self.folder / "profiles"
        profiles.mkdir(exist_ok=True)
        patchers = [
            patch.object(pro_dialogs, "default_queue_path", lambda: queue),
            patch.object(pro_dialogs, "ProfileStore", lambda: ProfileStore(profiles)),
        ]
        for item in patchers:
            item.start()
            self.addCleanup(item.stop)
        dialog = pro_dialogs.AdvancedBatchDialog(None, self.announcer, paths)
        self.addCleanup(dialog.Destroy)
        return dialog

    def make_inputs(self):
        first = self.folder / "one.pdf"
        second = self.folder / "two.png"
        for path in (first, second):
            path.write_bytes(b"not really a document")
        return [first, second]

    def test_initial_documents_are_queued_and_formats_can_be_chosen(self):
        paths = self.make_inputs()
        dialog = self.make_dialog(paths)
        self.assertEqual(dialog.job_list.GetCount(), 2)
        self.assertIn("one.pdf", dialog.job_list.GetString(0))
        self.assertEqual(dialog._formats(), ("txt", "docx", "pdf"))
        dialog.format_checks["docx"].SetValue(False)
        self.assertEqual(dialog._formats(), ("txt", "pdf"))
        for control in (dialog.job_list, dialog.output_box, dialog.progress, dialog.start_button,
                        dialog.pause_button, dialog.cancel_button, dialog.retry, dialog.naming):
            self.assertTrue(accessible_name(control).strip())

    def test_start_refuses_an_empty_queue_or_a_missing_format(self):
        dialog = self.make_dialog()
        dialog._on_start(None)
        self.assertIn("unfinished document", dialog.status.control.GetValue())
        paths = self.make_inputs()
        dialog._queue.add(paths)
        dialog._refresh()
        for check in dialog.format_checks.values():
            check.SetValue(False)
        dialog._on_start(None)
        self.assertIn("export format", dialog.status.control.GetValue())
        self.assertIsNone(dialog._thread)

    def test_profiles_can_be_saved_and_loaded(self):
        dialog = self.make_dialog()
        dialog.profile_name.SetValue("Report")
        dialog.naming.SetValue("{index}-{name}")
        dialog.retry.SetValue(3)
        dialog.combine_check.SetValue(True)
        dialog.format_checks["txt"].SetValue(False)
        dialog._on_save_profile(None)
        self.assertIn("Report", dialog._profiles.names())
        self.assertIn("was saved", dialog.status.control.GetValue())

        dialog.naming.SetValue("{name}")
        dialog.retry.SetValue(0)
        dialog.combine_check.SetValue(False)
        dialog.format_checks["txt"].SetValue(True)
        dialog.profile_choice.SetSelection(dialog._profiles.names().index("Report"))
        dialog._on_load_profile(None)
        self.assertEqual(dialog.naming.GetValue(), "{index}-{name}")
        self.assertEqual(dialog.retry.GetValue(), 3)
        self.assertTrue(dialog.combine_check.GetValue())
        self.assertFalse(dialog.format_checks["txt"].GetValue())

    def test_finished_jobs_are_cleared_without_deleting_exports(self):
        dialog = self.make_dialog(self.make_inputs())
        exported = self.folder / "one.txt"
        exported.write_text("kept", encoding="utf-8")
        dialog._queue.jobs[0].status = DONE
        dialog._queue.jobs[1].status = FAILED
        dialog._queue.jobs[1].error = "boom"
        dialog._on_clear_finished(None)
        self.assertEqual(dialog.job_list.GetCount(), 0)
        self.assertIn("2 finished job(s)", dialog.status.control.GetValue())
        self.assertTrue(exported.is_file(), "exported files are never removed")

    def test_finished_summary_counts_completed_and_failed_jobs(self):
        dialog = self.make_dialog(self.make_inputs())
        report = SimpleNamespace(done=1, failed=1, report_path=self.folder / "report.txt")
        dialog._finished(report, None)
        self.assertEqual(dialog.progress.GetValue(), 100)
        self.assertTrue(dialog.start_button.IsEnabled())
        self.assertFalse(dialog.cancel_button.IsEnabled())
        self.assertIn("1 completed, 1 failed", dialog.status.control.GetValue())

    def test_a_cancelled_queue_keeps_finished_files(self):
        dialog = self.make_dialog(self.make_inputs())
        dialog._finished(None, "cancelled")
        self.assertEqual(dialog.progress.GetValue(), 0)
        self.assertIn("Finished files and checkpoints were kept",
                      dialog.status.control.GetValue())


class FolderMonitorDialogTests(UiTestCase):
    def make_dialog(self):
        patchers = [
            patch.object(pro_dialogs, "default_state_path", lambda: self.folder / "state.json"),
            patch.object(pro_dialogs, "default_log_path", lambda: self.folder / "activity.log"),
            # The remembered folders live in the profile; tests keep them in their own folder.
            patch.object(pro_dialogs, "load_monitor_settings",
                         lambda: folder_monitor.load_monitor_settings(self.folder / "monitor.json")),
            patch.object(pro_dialogs, "save_monitor_settings",
                         lambda data: folder_monitor.save_monitor_settings(
                             data, self.folder / "monitor.json")),
        ]
        for item in patchers:
            item.start()
            self.addCleanup(item.stop)
        dialog = pro_dialogs.FolderMonitorDialog(None, self.announcer)
        self.addCleanup(dialog.Destroy)
        return dialog

    def test_folders_can_be_added_once_and_removed(self):
        dialog = self.make_dialog()
        source = self.folder / "inbox"
        source.mkdir()
        _FakeDirDialog.target = str(source)
        with patch.object(pro_dialogs.wx, "DirDialog", new=lambda *a, **k: _FakeDirDialog()):
            dialog._on_add_folder(None)
            dialog._on_add_folder(None)
        self.assertEqual(len(dialog._folders), 1, "a duplicate folder is not added twice")
        self.assertEqual(dialog.folder_list.GetCount(), 1)
        self.assertIn("Watching 1 folder", dialog.summary.GetValue())
        dialog.folder_list.SetSelection(0)
        dialog._on_remove_folder(None)
        self.assertEqual(dialog._folders, [])
        self.assertIn("Watching 0 folder", dialog.summary.GetValue())

    def test_start_refuses_no_folder_and_no_output(self):
        dialog = self.make_dialog()
        dialog._on_start(None)
        self.assertIn("Add at least one folder", dialog.status.control.GetValue())
        dialog._folders.append(self.folder)
        dialog._refresh_summary()
        dialog.output_box.SetValue("")
        dialog._on_start(None)
        self.assertIn("output folder", dialog.status.control.GetValue())
        self.assertIsNone(dialog._thread)

    def test_reset_asks_first_and_never_touches_sources(self):
        dialog = self.make_dialog()
        calls = []

        class FakeMonitor:
            def __init__(self, *args):
                pass

            def reset(self):
                calls.append("reset")

        with patch.object(pro_dialogs, "FolderMonitor", FakeMonitor), \
                patch.object(pro_dialogs, "confirm", lambda *a, **k: False):
            dialog._on_reset(None)
        self.assertEqual(calls, [])
        with patch.object(pro_dialogs, "FolderMonitor", FakeMonitor), \
                patch.object(pro_dialogs, "confirm", lambda *a, **k: True):
            dialog._on_reset(None)
        self.assertEqual(calls, ["reset"])
        self.assertIn("Seen files were reset", dialog.status.control.GetValue())

    def test_stopping_says_that_no_source_file_was_changed(self):
        dialog = self.make_dialog()
        dialog._finished("cancelled")
        self.assertIn("No source file was changed", dialog.status.control.GetValue())
        self.assertTrue(dialog.start_button.IsEnabled())


class ReportAndProfileDialogTests(UiTestCase):
    def test_a_report_is_read_only_and_copyable(self):
        dialog = pro_dialogs.ReportDialog(None, self.announcer, "Verification", "Line one\nLine two")
        self.addCleanup(dialog.Destroy)
        self.assertEqual(dialog.report.GetValue(), "Line one\nLine two")
        self.assertFalse(dialog.report.IsEditable())
        self.assertTrue(accessible_name(dialog.report).strip())
        self.assertIn("ready", dialog.status.control.GetValue())

    def test_language_profile_detects_scripts_and_suggests_a_choice(self):
        dialog = pro_dialogs.LanguageProfileDialog(
            None, self.announcer, "مرحبا بالعالم\nهذا نص عربي.", "ara+eng+fra")
        self.addCleanup(dialog.Destroy)
        self.assertIn("Arabic lines:", dialog.detected.GetValue())
        self.assertIn("Suggested profile:", dialog.suggestion.GetLabel())
        dialog._on_suggest(None)
        self.assertTrue(dialog.checks["ara"].GetValue())
        self.assertFalse(dialog.checks["eng"].GetValue())
        self.assertIn("suggested language profile", dialog.status.control.GetValue())

    def test_a_profile_needs_at_least_one_language(self):
        dialog = pro_dialogs.LanguageProfileDialog(None, self.announcer, "Some text.", "ara+eng")
        self.addCleanup(dialog.Destroy)
        ended = []
        dialog.EndModal = lambda code: ended.append(code)
        for check in dialog.checks.values():
            check.SetValue(False)
        dialog._on_ok(None)
        self.assertEqual(ended, [])
        self.assertIn("at least one", dialog.status.control.GetValue())
        dialog.checks["eng"].SetValue(True)
        dialog._on_ok(None)
        self.assertEqual(ended, [wx.ID_OK])
        self.assertEqual(dialog.languages(), "eng")


class LargeDocumentDialogTests(UiTestCase):
    def make_dialog(self):
        space = SimpleNamespace(message=lambda: "Enough free space is available.",
                                folder=self.folder)
        patchers = [
            patch.object(pro_dialogs, "check_disk_space", lambda *a, **k: space),
            patch.object(pro_dialogs, "temp_usage", lambda: (3, 6 * 1024 * 1024)),
            patch.object(pro_dialogs, "checkpoint_folder", lambda: self.folder / "checkpoints"),
            patch.object(pro_dialogs, "peak_memory_hint", lambda pages, dpi: (
                f"Estimated peak memory for {pages} pages at {dpi} dpi is about 1 GB.")),
        ]
        for item in patchers:
            item.start()
            self.addCleanup(item.stop)
        dialog = pro_dialogs.LargeDocumentDialog(None, self.announcer, 500, 300)
        self.addCleanup(dialog.Destroy)
        return dialog

    def test_the_summary_states_the_estimate_and_the_safety_rule(self):
        dialog = self.make_dialog()
        text = dialog.summary.GetValue()
        self.assertIn("500", text)
        self.assertIn("300 dpi", text)
        self.assertIn("Enough free space", text)
        self.assertIn("Checkpoints", text)
        self.assertIn("never touched", text)

    def test_cleanup_confirms_and_reports_the_space_freed(self):
        dialog = self.make_dialog()
        calls = []
        with patch.object(pro_dialogs, "confirm", lambda *a, **k: False), \
                patch.object(pro_dialogs, "cleanup_temp", lambda: calls.append(1) or 0):
            dialog._on_cleanup(None)
        self.assertEqual(calls, [])
        with patch.object(pro_dialogs, "confirm", lambda *a, **k: True), \
                patch.object(pro_dialogs, "cleanup_temp", lambda: 5 * 1024 * 1024):
            dialog._on_cleanup(None)
        self.assertIn("5 MB", dialog.status.control.GetValue())


class MainFrameGateTests(UiTestCase):
    def make_frame(self):
        return MainFrame(Settings(self.folder / "settings.json"), self.announcer)

    def free_service(self):
        trial = L.TrialService(MemoryStore(), MemoryStore(), MACHINE, self.clock)
        service = L.LicenseService(trial, L.LicenseFileStore(self.folder / "free.dat"),
                                   self.private.public_key(), MACHINE, self.clock)
        service.refresh()
        return service

    def test_the_new_commands_are_in_the_menus_and_the_free_batch_is_kept(self):
        frame = self.make_frame()
        try:
            bar = frame.GetMenuBar()
            for item_id in (main_frame.ID_PRO_STRUCTURE, main_frame.ID_PRO_TABLES,
                            main_frame.ID_PRO_PROOFREAD, main_frame.ID_PRO_TRANSLATE,
                            main_frame.ID_PRO_LANGUAGES, main_frame.ID_PRO_LARGE,
                            main_frame.ID_PRO_ADVANCED_BATCH, main_frame.ID_PRO_MONITOR,
                            main_frame.ID_PRO_VERIFY_PDF, main_frame.ID_EXPORT_EPUB,
                            main_frame.ID_EXPORT_SEMANTIC_DOCX, main_frame.ID_EXPORT_TABLE_CSV,
                            main_frame.ID_EXPORT_TABLE_XLSX, main_frame.ID_BATCH):
                self.assertIsNotNone(bar.FindItemById(item_id), item_id)
        finally:
            frame.Destroy()

    def test_every_new_command_is_refused_on_free_before_it_reads_text(self):
        L.use_service(self.free_service())
        frame = self.make_frame()
        opened = []
        locked = []
        names = ("show_structure", "show_tables", "show_proofreading", "show_translation",
                 "show_language_profile", "show_large_documents", "show_advanced_batch",
                 "show_folder_monitor", "show_report")

        def opener(label):
            return lambda *a, **k: opened.append(label)

        try:
            with patch.multiple(main_frame, **{name: opener(name) for name in names}):
                L.set_locked_message_handler(lambda label: locked.append(label) or False)
                frame.document.ChangeValue("Some recognized text")
                for handler in (frame.on_structure, frame.on_tables, frame.on_proofreading,
                                frame.on_translation, frame.on_language_profile,
                                frame.on_large_documents, frame.on_advanced_batch,
                                frame.on_folder_monitor, frame.on_verify_pdf):
                    handler(None)
            self.assertEqual(opened, [], "nothing opens while the command is locked")
            self.assertEqual(len(locked), 9, "each command explains that it needs Pro")
        finally:
            L.set_locked_message_handler(None)
            frame.Destroy()

    def test_the_same_commands_open_during_the_trial(self):
        frame = self.make_frame()
        opened = []
        names = ("show_structure", "show_tables", "show_proofreading", "show_translation",
                 "show_language_profile", "show_large_documents", "show_advanced_batch",
                 "show_folder_monitor")

        def opener(label):
            return lambda *a, **k: opened.append(label)

        try:
            # Translation sends text online, so it opens only when offline only mode is off.
            frame.settings.set("OfflineOnlyMode", False)
            with patch.multiple(main_frame, **{name: opener(name) for name in names}):
                frame.document.ChangeValue("Some recognized text")
                for handler in (frame.on_structure, frame.on_tables, frame.on_proofreading,
                                frame.on_translation, frame.on_language_profile,
                                frame.on_large_documents, frame.on_advanced_batch,
                                frame.on_folder_monitor):
                    handler(None)
            self.assertEqual(opened, list(names))
        finally:
            frame.Destroy()

    def test_pro_exports_are_refused_on_free_without_showing_a_save_dialog(self):
        L.use_service(self.free_service())
        frame = self.make_frame()
        dialogs = []

        def forbidden(*args, **kwargs):
            dialogs.append(args)
            raise AssertionError("a save dialog must not open while the export is locked")

        try:
            frame.document.ChangeValue("Some recognized text")
            with patch.object(main_frame.wx, "FileDialog", forbidden):
                frame.on_export_epub(None)
                frame.on_export_semantic_docx(None)
                frame.on_export_table_csv(None)
                frame.on_export_table_xlsx(None)
            self.assertEqual(dialogs, [])
        finally:
            frame.Destroy()

    def test_an_epub_export_through_the_window_writes_a_real_file(self):
        frame = self.make_frame()
        target = self.folder / "book.epub"
        _FakeFileDialog.target = str(target)
        try:
            frame.document.ChangeValue("First line of the book.\nمرحبا بالعالم")
            with patch.object(main_frame.wx, "FileDialog", new=lambda *a, **k: _FakeFileDialog()):
                frame.on_export_epub(None)
            self.assertTrue(target.is_file())
            self.assertGreater(target.stat().st_size, 0)
            self.assertIn("Saved", frame.status.control.GetValue())
        finally:
            frame.Destroy()


if __name__ == "__main__":
    unittest.main()
