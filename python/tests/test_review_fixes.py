"""Tests for the November 2026 review: the defects that were fixed and the commands that were added.

Each test names the behaviour a person relies on. Nothing here touches the network, Windows
Credential Manager, the real Alpha profile or a real document.
"""

import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ["TEXTBRIDGE_NO_SPEECH"] = "1"

import wx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_pro_dialogs import _FakeFileDialog, structure_document  # noqa: E402
from test_pro_services import _FakeEngine, line, make_image, make_page  # noqa: E402
from test_ui import UiTestCase  # noqa: E402
from textbridge import a11y, cli, i18n  # noqa: E402
from textbridge.services import (accessible_export, automation, folder_monitor, proofreading,  # noqa: E402
                                 structure, tables)
from textbridge.services.advanced_batch import (DONE, WAITING, WORKING, AdvancedBatchRunner,  # noqa: E402
                                                BatchProfile, BatchQueue, ProfileStore,
                                                QueueJob)
from textbridge.services.cancellation import CancellationToken  # noqa: E402
from textbridge.services.folder_monitor import FolderMonitor, MonitorOptions  # noqa: E402
from textbridge.services.ocr_types import (OcrWord, RecognizedPage, RecognitionDocument,  # noqa: E402
                                           realign_pages)
from textbridge.settings import Settings  # noqa: E402
from textbridge.ui import main_frame, pro_dialogs  # noqa: E402
from textbridge.ui.main_frame import MainFrame  # noqa: E402


def text_document(text: str) -> RecognitionDocument:
    return RecognitionDocument(plain_text=text,
                               pages=[RecognizedPage(1, "", text, start=0, end=len(text))])


class FolderCase(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="tb-review-"))


# ---------------------------------------------------------------------- proofreading

class ProofreadingFixTests(unittest.TestCase):
    def test_arabic_text_with_an_exclamation_mark_does_not_stop_proofreading(self):
        issues = proofreading.analyze("مرحبا! كيف الحال؟")
        self.assertEqual([issue for issue in issues if issue.suggestion == "!"], [])

    def test_arabic_text_with_a_latin_comma_still_gets_the_arabic_comma(self):
        issues = proofreading.analyze("مرحبا, كيف الحال")
        self.assertIn("،", [issue.suggestion for issue in issues])

    def test_brackets_quotes_and_web_addresses_are_not_missing_spaces(self):
        text = 'See http://example.com (really?) and "why?" at 10:30.'
        self.assertEqual(proofreading.analyze(text), [])

    def test_a_letter_straight_after_a_comma_is_still_reported(self):
        issues = proofreading.analyze("first,second")
        self.assertEqual([(issue.text, issue.suggestion) for issue in issues], [(",", ", ")])

    def test_french_spacing_before_punctuation_is_correct_and_kept(self):
        french = "Bonjour ! Comment allez-vous ? Très bien : merci pour le livre."
        self.assertEqual(proofreading.analyze(french), [])
        english = "This is the end of it , and that is all ."
        self.assertTrue(any(issue.suggestion == "," for issue in proofreading.analyze(english)))

    def test_apply_all_never_damages_correct_punctuation(self):
        text = 'He said (what?) and "why?" then left , ok;now'
        result, _applied = proofreading.apply_suggestions(text, proofreading.analyze(text))
        self.assertEqual(result, 'He said (what?) and "why?" then left, ok; now')

    def test_a_chemical_formula_is_not_a_misread_number(self):
        issues = proofreading.analyze("Water is H2O and O2 gas in room 1O5 today")
        self.assertEqual([(issue.text, issue.suggestion) for issue in issues], [("1O5", "105")])

    def test_low_confidence_words_after_a_corrected_word_are_still_listed(self):
        words = [OcrWord("frist", 40, 1, 1, 0, 0, 10, 10), OcrWord("word", 95, 1, 1, 0, 0, 10, 10),
                 OcrWord("secnd", 40, 1, 1, 0, 0, 10, 10)]
        issues = proofreading.analyze("first word secnd", words)
        self.assertEqual([issue.text for issue in issues
                          if issue.kind == proofreading.LOW_CONFIDENCE], ["secnd"])


# ---------------------------------------------------------------------- structure and tables

class StructureAndTableFixTests(unittest.TestCase):
    def test_a_blank_line_ends_a_paragraph_in_plain_text(self):
        result = structure.analyze_document(text_document(
            "First paragraph line one\nline two.\n\nSecond paragraph starts here\nand ends.\n"))
        self.assertEqual([block.text for block in result.blocks],
                         ["First paragraph line one line two.", "Second paragraph starts here and ends."])

    def test_a_large_vertical_gap_ends_a_paragraph_on_a_scanned_page(self):
        lines = (line("first paragraph line", (50, 100, 700, 120)),
                 line("continues here.", (50, 125, 700, 145)),
                 line("second paragraph line", (50, 200, 700, 220)),
                 line("continues too.", (50, 225, 700, 245)))
        result = structure.analyze_page(make_page("", lines))
        self.assertEqual([block.text for block in result.blocks if block.kind == structure.PARAGRAPH],
                         ["first paragraph line continues here.", "second paragraph line continues too."])

    def test_tab_separated_text_without_word_positions_is_a_table(self):
        document = RecognitionDocument(plain_text="", pages=[
            RecognizedPage(4, "", "Name\tAge\tCity\nAli\t30\tBeirut\nSara\t25\tTripoli\n")])
        found = tables.detect_tables(document)
        self.assertEqual([(table.rows, table.columns, table.page) for table in found], [(3, 3, 4)])
        self.assertEqual(found[0].cells[1][2].text, "Beirut")

    def test_prose_with_two_spaces_after_a_full_stop_is_not_a_table(self):
        prose = "This is a sentence.  It has two spaces.\nSo does this one.  It is still prose.\n"
        self.assertEqual(tables.detect_text_tables(prose), [])

    def test_aligned_columns_with_three_equal_rows_are_a_table(self):
        aligned = "Name    Score\nSara    95\nOmar    88\n"
        self.assertEqual([(table.rows, table.columns) for table in tables.detect_text_tables(aligned)],
                         [(3, 2)])


# ---------------------------------------------------------------------- pages in edited text

class RealignPagesTests(unittest.TestCase):
    def document(self) -> RecognitionDocument:
        first = make_page("First page text.", (line("First page text.", (10, 10, 300, 30)),), number=1)
        second = make_page("Second page text.", (line("Second page text.", (10, 10, 300, 30)),), number=2)
        third = make_page("Third page text.", (line("Third page text.", (10, 10, 300, 30)),), number=3)
        text = ("Page 1 of 3\nFirst page text.\n\nPage 2 of 3\nSecond page text.\n\n"
                "Page 3 of 3\nThird page text.")
        return RecognitionDocument(plain_text=text, pages=[first, second, third])

    def test_an_edited_page_uses_the_corrected_text_and_the_others_keep_their_layout(self):
        document = self.document()
        edited = document.plain_text.replace("Second page text.", "Second page, corrected at length.")
        pages = realign_pages(document, edited)
        self.assertEqual([page.text for page in pages],
                         ["First page text.", "Second page, corrected at length.", "Third page text."])
        self.assertEqual([page.result is not None for page in pages], [True, False, True])
        for page in pages:
            self.assertEqual(edited[page.start:page.end].strip(), page.text)

    def test_two_edited_pages_in_a_row_are_divided_at_their_page_headings(self):
        document = self.document()
        edited = (document.plain_text.replace("First page text.", "One, corrected.")
                  .replace("Second page text.", "Two, corrected."))
        pages = realign_pages(document, edited)
        self.assertEqual([page.text for page in pages],
                         ["One, corrected.", "Two, corrected.", "Third page text."])

    def test_text_never_moves_into_an_unchanged_neighbouring_page(self):
        document = self.document()
        edited = document.plain_text.replace("First page text.", "First page text with a long addition.")
        pages = realign_pages(document, edited)
        self.assertEqual(pages[1].text, "Second page text.")
        self.assertEqual(pages[2].text, "Third page text.")


# ---------------------------------------------------------------------- advanced batch and monitor

class BatchFixTests(FolderCase):
    def test_a_job_left_working_by_a_closed_program_waits_again(self):
        queue = BatchQueue(self.folder / "queue.json")
        queue.jobs.append(QueueJob(self.folder / "a.png", status=WORKING))
        queue.save()
        self.assertEqual([job.status for job in BatchQueue(self.folder / "queue.json").jobs], [WAITING])

    def test_an_in_memory_queue_never_writes_a_file(self):
        with patch.dict(os.environ, {"TEXTBRIDGE_LOCAL_DATA_DIR": str(self.folder / "local")}):
            queue = BatchQueue.in_memory()
            queue.add([make_image(self.folder / "a.png")])
            self.assertEqual(len(queue.jobs), 1)
            self.assertFalse((self.folder / "local" / "batch-queue.json").exists())

    def test_the_runner_writes_the_accessible_formats_that_were_chosen(self):
        output = self.folder / "out"
        queue = BatchQueue.in_memory()
        queue.add([make_image(self.folder / "scan.png")])
        profile = BatchProfile(formats=("epub", "semantic-docx", "csv"), retry_count=0)
        report = AdvancedBatchRunner(_FakeEngine("Hello world"), output, profile).run(queue)
        self.assertEqual((report.done, report.failed), (1, 0))
        names = sorted(path.name for path in report.items[0].outputs)
        self.assertIn("scan.epub", names)
        self.assertIn("scan-semantic.docx", names)
        self.assertIn("scan-accessibility-report.txt", names)
        self.assertTrue(zipfile.is_zipfile(output / "scan.epub"))
        # A page without a table is normal: it is not a failure and writes no table file.
        self.assertFalse(any(name.endswith(".csv") for name in names))

    def test_a_command_line_batch_does_not_run_or_change_the_saved_window_queue(self):
        local = self.folder / "local"
        with patch.dict(os.environ, {"TEXTBRIDGE_LOCAL_DATA_DIR": str(local)}):
            saved = BatchQueue()
            saved.add([make_image(self.folder / "from-window.png")])
            before = saved.path.read_text(encoding="utf-8")
            wanted = make_image(self.folder / "from-command.png")
            engine = _FakeEngine("Hello world")
            engine.close = lambda: None
            with patch("textbridge.services.paddle_engine.PaddleEngine", lambda: engine):
                first = automation.batch_run([wanted], self.folder / "out", BatchProfile(retry_count=0))
                second = automation.batch_run([wanted], self.folder / "out", BatchProfile(retry_count=0))
            self.assertEqual([item.path.name for item in first.items], ["from-command.png"])
            # Asking for the same file again processes it again instead of reporting old work.
            self.assertEqual(engine.calls, 2)
            self.assertEqual(second.done, 1)
            self.assertEqual(saved.path.read_text(encoding="utf-8"), before)

    def test_each_watched_file_is_marked_from_its_own_result(self):
        good = make_image(self.folder / "inbox" / "good.png")
        bad = make_image(self.folder / "inbox" / "bad.png")
        monitor = FolderMonitor(MonitorOptions(folders=(self.folder / "inbox",)),
                                self.folder / "state.json", self.folder / "activity.log")
        report = SimpleNamespace(items=[QueueJob(good, status=DONE),
                                        QueueJob(bad, status="Failed", error="unreadable page")])
        automation.mark_monitor_results(monitor, [good, bad], report)
        log = (self.folder / "activity.log").read_text(encoding="utf-8")
        self.assertIn("processed | " + str(good), log)
        self.assertIn("failed | " + str(bad), log)
        self.assertIn("unreadable page", log)

    def test_watched_folder_choices_are_remembered_and_a_damaged_file_gives_defaults(self):
        path = self.folder / "monitor-settings.json"
        choices = {"folders": ["C:\\Scans"], "output": "C:\\Out", "settle_seconds": 20,
                   "interval_seconds": 60, "recursive": False}
        self.assertTrue(folder_monitor.save_monitor_settings(choices, path))
        self.assertEqual(folder_monitor.load_monitor_settings(path), choices)
        path.write_text("{not json", encoding="utf-8")
        self.assertEqual(folder_monitor.load_monitor_settings(path)["settle_seconds"], 10)
        path.write_text('{"settle_seconds": 999999, "interval_seconds": 1, "folders": "x"}',
                        encoding="utf-8")
        loaded = folder_monitor.load_monitor_settings(path)
        self.assertEqual((loaded["settle_seconds"], loaded["interval_seconds"], loaded["folders"]),
                         (3600, 5, []))

    def test_the_pdf_report_is_about_the_pdf_only(self):
        pdf = accessible_export.PdfVerification(True, True, pages=2, characters=120)
        report = accessible_export.build_pdf_report("scan", self.folder / "scan.pdf", pdf)
        self.assertEqual([check.name for check in report.checks], ["Searchable PDF text layer"])
        self.assertNotIn("Headings", report.to_text())

    def test_the_command_line_explains_an_ended_trial(self):
        snapshot = SimpleNamespace(trial=SimpleNamespace(status=cli.TrialStatus.EXPIRED))
        service = SimpleNamespace(check_feature=lambda _feature: False, snapshot=snapshot)
        printed = []
        with patch.object(cli, "default_service", lambda: service), \
                patch.object(cli, "_print", lambda text="", **_k: printed.append(text)):
            self.assertFalse(cli._check_licence("document_structure"))
        self.assertIn("trial has ended", printed[0])


# ---------------------------------------------------------------------- the main window

class _FakeTextEntry:
    value = ""

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ShowModal(self):
        return wx.ID_OK

    def GetValue(self):
        return type(self).value


class MainWindowFixTests(UiTestCase):
    def make_frame(self):
        frame = MainFrame(Settings(self.folder / "settings.json"), self.announcer)
        self.addCleanup(frame.Destroy)
        return frame

    def open_scan(self, frame, name="scan.pdf") -> Path:
        scan = self.folder / name
        scan.write_bytes(b"%PDF-1.4 the original scan")
        self.assertTrue(frame.open_path(scan))
        frame.document.ChangeValue("Recognized text")
        return scan

    def two_page_recognition(self, frame) -> RecognitionDocument:
        text = "Page 1 of 2\nFirst page text.\n\nPage 2 of 2\nSecond page text."
        first, second = text.index("First"), text.index("Second")
        document = RecognitionDocument(plain_text=text, pages=[
            RecognizedPage(1, "scan.pdf", "First page text.", start=0, end=first + 16),
            RecognizedPage(2, "scan.pdf", "Second page text.", start=first + 16, end=len(text))])
        frame._recognition = document
        frame.document.ChangeValue(text)
        return document

    def test_save_never_writes_the_text_over_the_opened_pdf(self):
        frame = self.make_frame()
        scan = self.open_scan(frame)
        target = self.folder / "scan.txt"
        _FakeFileDialog.target = str(target)
        _FakeFileDialog.opened = 0
        with patch.object(main_frame.wx, "FileDialog", new=lambda *a, **k: _FakeFileDialog()):
            self.assertTrue(frame.save())
            self.assertEqual(_FakeFileDialog.opened, 1, "the first save asks for a text file name")
            frame.document.ChangeValue("Recognized text, corrected")
            self.assertTrue(frame.save())
            self.assertEqual(_FakeFileDialog.opened, 1, "the next save goes to the same text file")
        self.assertEqual(scan.read_bytes(), b"%PDF-1.4 the original scan")
        self.assertEqual(target.read_text(encoding="utf-8"), "Recognized text, corrected")
        self.assertEqual(frame.path, scan, "the scan stays the open document")

    def test_saving_over_a_pdf_or_image_is_refused_with_a_message(self):
        frame = self.make_frame()
        scan = self.open_scan(frame)
        other = self.folder / "other.png"
        other.write_bytes(b"image bytes")
        shown = []
        with patch.object(main_frame, "notify", lambda _parent, message, *a: shown.append(message)):
            self.assertFalse(frame.save_to(scan))
            self.assertFalse(frame.save_to(other))
        self.assertEqual(scan.read_bytes(), b"%PDF-1.4 the original scan")
        self.assertEqual(other.read_bytes(), b"image bytes")
        self.assertEqual(len(shown), 2)
        self.assertIn("cannot be saved over", frame.status.control.GetValue())

    def test_a_document_cannot_be_opened_while_recognition_is_running(self):
        frame = self.make_frame()
        scan = self.open_scan(frame)
        notes = self.folder / "notes.txt"
        notes.write_text("Other text", encoding="utf-8")
        frame._recognition_token = CancellationToken()
        try:
            self.assertFalse(frame.open_path(notes))
            self.assertEqual(frame.path, scan)
            self.assertEqual(frame.document.GetValue(), "Recognized text")
            self.assertIn("is running", frame.status.control.GetValue())
        finally:
            frame._recognition_token = None

    def test_recent_documents_are_listed_newest_first_and_can_be_cleared(self):
        frame = self.make_frame()
        first, second = self.folder / "one.txt", self.folder / "two.txt"
        for path in (first, second):
            path.write_text(path.stem, encoding="utf-8")
            self.assertTrue(frame.open_path(path))
        labels = [item.GetItemLabelText() for item in frame.recent_menu.GetMenuItems()
                  if not item.IsSeparator()]
        self.assertIn("two.txt", labels[0])
        self.assertIn("one.txt", labels[1])
        self.assertEqual(len(Settings(self.folder / "settings.json").get("RecentFiles")), 2)

        frame.on_open_recent(1)
        self.assertEqual(frame.document.GetValue(), "one")
        self.assertIn("one.txt", frame.recent_menu.GetMenuItems()[0].GetItemLabelText())

        frame.on_clear_recent(None)
        only = frame.recent_menu.GetMenuItems()
        self.assertEqual(len(only), 1)
        self.assertFalse(only[0].IsEnabled())
        self.assertIn("No file was deleted", frame.status.control.GetValue())

    def test_a_recent_document_that_was_removed_is_dropped_with_a_message(self):
        frame = self.make_frame()
        gone = self.folder / "gone.txt"
        gone.write_text("x", encoding="utf-8")
        self.assertTrue(frame.open_path(gone))
        gone.unlink()
        shown = []
        with patch.object(main_frame, "notify", lambda _parent, message, *a: shown.append(message)):
            frame.on_open_recent(0)
        self.assertEqual(len(shown), 1)
        self.assertEqual(frame._recent_paths(), [])

    def test_go_to_page_moves_to_the_typed_page_and_refuses_a_wrong_number(self):
        frame = self.make_frame()
        document = self.two_page_recognition(frame)
        bar = frame.GetMenuBar()
        self.assertIn("Ctrl+G", bar.FindItemById(main_frame.ID_GO_TO_PAGE).GetItemLabel())
        with patch.object(main_frame.wx, "TextEntryDialog", _FakeTextEntry):
            _FakeTextEntry.value = "2"
            frame.on_go_to_page(None)
            self.assertEqual(frame.document.GetInsertionPoint(), document.pages[1].start)
            self.assertIn("Page 2 of 2", frame.status.control.GetValue())
            shown = []
            _FakeTextEntry.value = "9"
            with patch.object(main_frame, "notify", lambda _p, message, *a: shown.append(message)):
                frame.on_go_to_page(None)
            self.assertEqual(len(shown), 1)
            self.assertEqual(frame.document.GetInsertionPoint(), document.pages[1].start)

    def test_page_navigation_still_works_after_the_text_was_corrected(self):
        frame = self.make_frame()
        self.two_page_recognition(frame)
        corrected = frame.document.GetValue().replace("First page text.",
                                                      "First page text with a long correction.")
        frame.document.ChangeValue(corrected)
        frame._go_to_page(1)
        self.assertEqual(frame.document.GetInsertionPoint(), corrected.index("Second page text."))

    def test_document_statistics_count_words_characters_and_pages(self):
        frame = self.make_frame()
        self.two_page_recognition(frame)
        shown = []
        with patch.object(main_frame, "show_report", lambda _p, _a, title, text: shown.append((title, text))):
            frame.on_statistics(None)
        title, text = shown[0]
        self.assertEqual(title, "Document Statistics")
        self.assertIn("Words: 14", text)
        self.assertIn("Recognized pages: 2", text)
        self.assertIn("Ctrl+I", frame.GetMenuBar().FindItemById(main_frame.ID_STATISTICS).GetItemLabel())

    def test_translation_is_refused_while_offline_only_mode_is_on(self):
        frame = self.make_frame()
        frame.document.ChangeValue("Some recognized text")
        opened, shown = [], []
        with patch.object(main_frame, "show_translation", lambda *a, **k: opened.append(1)), \
                patch.object(main_frame, "notify", lambda _p, message, *a: shown.append(message)):
            frame.settings.set("OfflineOnlyMode", True)
            frame.on_translation(None)
            self.assertEqual((opened, len(shown)), ([], 1))
            self.assertIn("Offline only mode", frame.status.control.GetValue())
            frame.settings.set("OfflineOnlyMode", False)
            frame.on_translation(None)
            self.assertEqual(opened, [1])

    def test_the_tools_and_exports_use_the_corrected_text(self):
        frame = self.make_frame()
        document = structure_document()
        frame._recognition = document
        corrected = document.plain_text.replace("First paragraph line", "First corrected line")
        frame.document.ChangeValue(corrected)
        tool_document = frame._document_for_tools()
        self.assertIsNone(tool_document.pages[0].result, "an edited page drops the old recognition")
        blocks = structure.analyze_document(tool_document).blocks
        self.assertIn("First corrected line", " ".join(block.text for block in blocks))

    def test_a_semantic_word_export_through_the_window_writes_a_real_file(self):
        frame = self.make_frame()
        target = self.folder / "book.docx"
        _FakeFileDialog.target = str(target)
        frame.document.ChangeValue("# عنوان الكتاب\n\nهذا نص عربي للتجربة.\n")
        with patch.object(main_frame.wx, "FileDialog", new=lambda *a, **k: _FakeFileDialog()):
            frame.on_export_semantic_docx(None)
        self.assertTrue(zipfile.is_zipfile(target))
        body = zipfile.ZipFile(target).read("word/document.xml").decode("utf-8")
        self.assertIn('xml:lang="ar"', body)
        self.assertIn("Saved", frame.status.control.GetValue())

    def test_the_language_menu_follows_a_new_language_profile(self):
        frame = self.make_frame()
        frame.document.ChangeValue("Some recognized text")
        with patch.object(main_frame, "show_language_profile", lambda *a, **k: "eng+fra"):
            frame.on_language_profile(None)
        checked = [code for code, (item_id, _label) in frame._language_items.items()
                   if frame.language_menu.IsChecked(item_id)]
        self.assertEqual(checked, ["eng+fra"])

    def test_the_new_commands_have_arabic_menu_labels(self):
        i18n.configure("ar")
        frame = self.make_frame()
        bar = frame.GetMenuBar()
        for item_id in (main_frame.ID_GO_TO_PAGE, main_frame.ID_STATISTICS):
            label = bar.FindItemById(item_id).GetItemLabelText()
            self.assertTrue(any("\u0600" <= letter <= "\u06ff" for letter in label), label)


# ---------------------------------------------------------------------- dialogs

class _Key:
    def __init__(self, code):
        self.code, self.skipped = code, False

    def GetKeyCode(self):
        return self.code

    def Skip(self):
        self.skipped = True


class DialogFixTests(UiTestCase):
    def batch_dialog(self):
        patchers = [patch.object(pro_dialogs, "default_queue_path", lambda: self.folder / "queue.json"),
                    patch.object(pro_dialogs, "ProfileStore",
                                 lambda: ProfileStore(self.folder / "profiles"))]
        for item in patchers:
            item.start()
            self.addCleanup(item.stop)
        dialog = pro_dialogs.AdvancedBatchDialog(None, self.announcer)
        self.addCleanup(dialog.Destroy)
        return dialog

    def monitor_dialog(self):
        settings = self.folder / "monitor-settings.json"
        patchers = [
            patch.object(pro_dialogs, "default_state_path", lambda: self.folder / "state.json"),
            patch.object(pro_dialogs, "default_log_path", lambda: self.folder / "activity.log"),
            patch.object(pro_dialogs, "load_monitor_settings",
                         lambda: folder_monitor.load_monitor_settings(settings)),
            patch.object(pro_dialogs, "save_monitor_settings",
                         lambda data: folder_monitor.save_monitor_settings(data, settings)),
        ]
        for item in patchers:
            item.start()
            self.addCleanup(item.stop)
        dialog = pro_dialogs.FolderMonitorDialog(None, self.announcer)
        self.addCleanup(dialog.Destroy)
        return dialog

    def test_escape_asks_before_stopping_a_running_queue(self):
        dialog = self.batch_dialog()
        dialog._thread = object()
        dialog._token = CancellationToken()
        ended = []
        dialog.EndModal = lambda code: ended.append(code)
        with patch.object(pro_dialogs, "confirm", lambda *a, **k: False):
            dialog._on_key(_Key(wx.WXK_ESCAPE))
        self.assertEqual(ended, [], "answering No keeps the window and the queue")
        self.assertFalse(dialog._token.is_cancelled)
        with patch.object(pro_dialogs, "confirm", lambda *a, **k: True):
            dialog._on_key(_Key(wx.WXK_ESCAPE))
        self.assertEqual(ended, [wx.ID_CANCEL])
        self.assertTrue(dialog._token.is_cancelled, "closing stops the background work")
        dialog._thread = None

    def test_escape_is_ignored_while_the_close_button_is_switched_off(self):
        dialog = pro_dialogs.ReportDialog(None, self.announcer, "Report", "text")
        self.addCleanup(dialog.Destroy)
        ended = []
        dialog.EndModal = lambda code: ended.append(code)
        dialog.close_button.Enable(False)
        dialog._on_key(_Key(wx.WXK_ESCAPE))
        self.assertEqual(ended, [])
        dialog.close_button.Enable(True)
        other = _Key(wx.WXK_TAB)
        dialog._on_key(other)
        self.assertTrue(other.skipped, "other keys are left alone")

    def test_a_finished_job_is_not_reported_to_a_closed_window(self):
        dialog = pro_dialogs.ReportDialog(None, self.announcer, "Report", "text")
        calls = []
        a11y.call_after_if_alive(dialog, lambda: calls.append("alive"))
        wx.GetApp().Yield()
        self.assertEqual(calls, ["alive"])
        a11y.call_after_if_alive(dialog, lambda: calls.append("after close"))
        dialog.Destroy()
        wx.GetApp().Yield()
        wx.GetApp().Yield()
        self.assertEqual(calls, ["alive"])

    def test_every_visible_label_appears_once_and_is_laid_out(self):
        dialogs = [
            pro_dialogs.StructureDialog(None, self.announcer, structure_document()),
            pro_dialogs.TablesDialog(None, self.announcer, structure_document()),
            pro_dialogs.ProofreadingDialog(None, self.announcer, "Some text"),
            pro_dialogs.LanguageProfileDialog(None, self.announcer, "Some text", "eng"),
            self.batch_dialog(),
            self.monitor_dialog(),
        ]
        for dialog in dialogs[:4]:
            self.addCleanup(dialog.Destroy)

        def static_texts(window):
            for child in window.GetChildren():
                if isinstance(child, wx.StaticText):
                    yield child
                yield from static_texts(child)

        for dialog in dialogs:
            labels = [item.GetLabel() for item in static_texts(dialog) if item.GetLabel()]
            self.assertEqual(len(labels), len(set(labels)), f"{type(dialog).__name__}: {labels}")
            for item in static_texts(dialog):
                self.assertIsNotNone(item.GetContainingSizer(),
                                     f"{type(dialog).__name__}: '{item.GetLabel()}' has no place")

    def test_the_suggested_languages_are_selected_in_arabic_too(self):
        i18n.configure("ar")
        dialog = pro_dialogs.LanguageProfileDialog(None, self.announcer, "Hello the world", "ara")
        self.addCleanup(dialog.Destroy)
        dialog._on_suggest(None)
        self.assertEqual([code for code, check in dialog.checks.items() if check.GetValue()],
                         ["eng", "fra"])

    def test_the_batch_report_can_be_read_in_the_window(self):
        dialog = self.batch_dialog()
        self.assertFalse(dialog.report_button.IsEnabled())
        dialog._on_report(None)
        self.assertIn("no batch report", dialog.status.control.GetValue())
        report = self.folder / "batch-report.txt"
        report.write_text("TextBridge advanced batch report\nCompleted: 1", encoding="utf-8")
        dialog._last_report = report
        shown = []
        with patch.object(pro_dialogs, "show_report", lambda _p, _a, title, text: shown.append(text)):
            dialog._on_report(None)
        self.assertIn("Completed: 1", shown[0])

    def test_open_output_folder_explains_a_folder_that_does_not_exist_yet(self):
        dialog = self.batch_dialog()
        dialog.output_box.SetValue(str(self.folder / "not-created"))
        opened = []
        with patch.object(pro_dialogs.os, "startfile", lambda path: opened.append(path), create=True):
            dialog._on_open_folder(None)
            self.assertEqual(opened, [])
            self.assertIn("does not exist yet", dialog.status.control.GetValue())
            dialog.output_box.SetValue(str(self.folder))
            dialog._on_open_folder(None)
        self.assertEqual(opened, [str(self.folder)])

    def test_watched_folders_come_back_the_next_time_the_window_opens(self):
        inbox = self.folder / "inbox"
        inbox.mkdir()
        dialog = self.monitor_dialog()
        dialog._folders = [inbox]
        dialog.settle.SetValue(25)
        dialog.recursive_check.SetValue(False)
        dialog.EndModal = lambda code: None
        dialog._on_close(None)
        again = pro_dialogs.FolderMonitorDialog(None, self.announcer)
        self.addCleanup(again.Destroy)
        self.assertEqual(again._folders, [inbox])
        self.assertEqual(again.settle.GetValue(), 25)
        self.assertFalse(again.recursive_check.GetValue())
        self.assertIsNone(again._thread, "remembered folders never start monitoring by themselves")


if __name__ == "__main__":
    unittest.main()
