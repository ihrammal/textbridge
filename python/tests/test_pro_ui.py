"""Tests for the Pro windows and for how the main window drives recognition, review and export.

These tests never touch the network, Windows Credential Manager or the real OCR engine. The
services behind the windows are replaced with small stand-ins, so the tests check the window
behaviour itself: names, states, messages, threading hand-off and the text that is produced.
"""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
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
from textbridge.services.batch import BatchItem  # noqa: E402
from textbridge.services.ocr_types import OcrWord, RecognizedPage, RecognitionDocument, page_chunk  # noqa: E402
from textbridge.services.recognition import RecognitionOptions  # noqa: E402
from textbridge.services.updates import UpdateInfo  # noqa: E402
from textbridge.settings import Settings  # noqa: E402
from textbridge.ui import ai_dialog, license_dialogs, main_frame, update_dialog  # noqa: E402
from textbridge.services import text_correction  # noqa: E402
from textbridge.ui import correction_dialog  # noqa: E402
from textbridge.ui.batch_dialog import BatchDialog  # noqa: E402
from textbridge.ui.main_frame import MainFrame  # noqa: E402
from textbridge.ui.update_dialog import UpdateDialog  # noqa: E402


def pump(condition, timeout=3.0):
    """Lets background threads hand their result to the window, then checks the condition."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        wx.GetApp().Yield()
        if condition():
            return True
        time.sleep(0.01)
    wx.GetApp().Yield()
    return bool(condition())


class _FakeFileDialog:
    """A file dialog that immediately returns one chosen path."""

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
        return self.__class__.target


class LicenseCenterTests(UiTestCase):
    def fresh_service(self, name="license-center.dat"):
        """A service whose trial has not started, so the start button is still offered."""
        trial = L.TrialService(MemoryStore(), MemoryStore(), MACHINE, self.clock)
        return L.LicenseService(trial, L.LicenseFileStore(self.folder / name),
                                self.private.public_key(), MACHINE, self.clock)

    def test_center_offers_every_license_action_with_names(self):
        for language in ("en", "ar"):
            with self.subTest(language=language):
                i18n.configure(language)
                service = self.fresh_service()
                L.use_service(service)
                dialog = license_dialogs.LicenseCenterDialog(None, self.announcer, service)
                try:
                    for control in (dialog.status_box, dialog.machine_id_box, dialog.start_button,
                                    dialog.activate_button, dialog.information_button,
                                    dialog.contact_button, dialog.remove_button, dialog.close_button):
                        self.assertTrue(accessible_name(control).strip(), "every control has a name")
                    self.assertEqual(dialog.machine_id_box.GetValue(), MACHINE)
                    self.assertTrue(dialog.start_button.IsEnabled())
                    self.assertFalse(dialog.remove_button.IsEnabled(), "nothing is saved yet")
                    text = dialog.status_box.GetValue()
                    self.assertIn("14", text)
                    self.assertEqual(has_arabic(text), language == "ar")
                    self.assertEqual(dialog.GetLayoutDirection(),
                                     wx.Layout_RightToLeft if language == "ar" else wx.Layout_LeftToRight)
                finally:
                    dialog.Destroy()

    def test_starting_the_trial_changes_the_edition_after_confirmation(self):
        service = self.fresh_service()
        L.use_service(service)
        dialog = license_dialogs.LicenseCenterDialog(None, self.announcer, service)
        shown = []

        def answer(parent, message, title="TextBridge"):
            shown.append(message)
            return True

        try:
            with patch.object(license_dialogs, "confirm", answer):
                dialog._on_start_trial(None)
            self.assertTrue(shown, "the customer is asked first")
            self.assertEqual(service.snapshot.edition, L.Edition.TRIAL)
            self.assertTrue(dialog.changed, "the main window is told to refresh")
            self.assertFalse(dialog.start_button.IsEnabled())
            self.assertEqual(dialog.start_button.GetLabel(), i18n.tr("Pro Trial Is Active"))
            self.assertIn(str(service.snapshot.trial.days_remaining), dialog.status.control.GetValue())
        finally:
            dialog.Destroy()

    def test_declining_the_trial_starts_nothing(self):
        service = self.fresh_service()
        L.use_service(service)
        dialog = license_dialogs.LicenseCenterDialog(None, self.announcer, service)
        try:
            with patch.object(license_dialogs, "confirm", lambda *a, **k: False):
                dialog._on_start_trial(None)
            self.assertEqual(service.snapshot.edition, L.Edition.FREE)
            self.assertEqual(service.snapshot.trial.status, L.TrialStatus.NOT_STARTED)
            self.assertFalse(dialog.changed)
            self.assertTrue(dialog.start_button.IsEnabled())
        finally:
            dialog.Destroy()

    def test_removing_a_saved_license_needs_confirmation_and_keeps_free(self):
        from test_ui import make_key

        result = self.service.activate(make_key(self.private, name="Sara"))
        self.assertTrue(result.is_valid)
        dialog = license_dialogs.LicenseCenterDialog(None, self.announcer, self.service)
        try:
            self.assertTrue(dialog.remove_button.IsEnabled())
            with patch.object(license_dialogs, "confirm", lambda *a, **k: False):
                dialog._on_remove(None)
            self.assertTrue(self.service.has_saved_license, "No leaves the license in place")
            self.assertFalse(dialog.changed)

            with patch.object(license_dialogs, "confirm", lambda *a, **k: True):
                dialog._on_remove(None)
            self.assertFalse(self.service.has_saved_license)
            self.assertTrue(dialog.changed)
            self.assertEqual(dialog.status.control.GetValue(),
                             i18n.tr("The license was removed from this computer."))
        finally:
            dialog.Destroy()

    def test_information_and_contact_windows_are_read_only_and_copyable(self):
        information = license_dialogs.LicenseInformationDialog(None, self.announcer, self.service)
        try:
            text = information.details.GetValue()
            self.assertIn(MACHINE, text)
            self.assertIn("TextBridge", text)
            self.assertFalse(information.details.IsEditable())
            information._on_copy(None)
            data = wx.TextDataObject()
            wx.TheClipboard.Open()
            wx.TheClipboard.GetData(data)
            wx.TheClipboard.Close()
            self.assertEqual(data.GetText(), text)
        finally:
            information.Destroy()

        contact = license_dialogs.ContactDialog(None, self.announcer)
        try:
            details = contact.contact_box.GetValue()
            self.assertIn(L.SUPPORT_EMAIL, details)
            self.assertFalse(contact.contact_box.IsEditable())
            for control in (contact.contact_box, contact.copy_button, contact.email_button,
                            contact.close_button):
                self.assertTrue(accessible_name(control).strip())
        finally:
            contact.Destroy()


class BatchDialogTests(UiTestCase):
    def make_dialog(self, paths=None):
        return BatchDialog(None, self.announcer, RecognitionOptions(), None, paths)

    def test_initial_documents_and_format_choices(self):
        first = self.folder / "one.pdf"
        second = self.folder / "two.png"
        dialog = self.make_dialog([first, second])
        try:
            self.assertEqual(dialog.list.GetCount(), 2)
            self.assertIn(str(first), dialog.list.GetString(0))
            self.assertEqual(dialog._formats(), ("txt",))
            dialog.docx_check.SetValue(True)
            dialog.pdf_check.SetValue(True)
            self.assertEqual(dialog._formats(), ("txt", "docx", "pdf"))
            dialog.txt_check.SetValue(False)
            self.assertEqual(dialog._formats(), ("docx", "pdf"))
            self.assertEqual(dialog.list.GetSelection(), 0)
            for control in (dialog.list, dialog.output_box, dialog.progress, dialog.start_button,
                            dialog.pause_button, dialog.cancel_button, dialog.close_button):
                self.assertTrue(accessible_name(control).strip())
        finally:
            dialog.Destroy()

    def test_start_without_documents_or_formats_is_reported(self):
        dialog = self.make_dialog()
        try:
            dialog._on_start(None)
            self.assertEqual(dialog.status.control.GetValue(),
                             i18n.tr("Add at least one document or folder first."))
            dialog._paths.append(self.folder / "one.pdf")
            dialog._refresh_list()
            for check in (dialog.txt_check, dialog.docx_check, dialog.pdf_check):
                check.SetValue(False)
            dialog._on_start(None)
            self.assertEqual(dialog.status.control.GetValue(),
                             i18n.tr("Choose at least one export format."))
            self.assertIsNone(dialog._thread, "nothing started")
        finally:
            dialog.Destroy()

    def test_pause_and_resume_between_pages(self):
        dialog = self.make_dialog([self.folder / "one.pdf"])
        try:
            dialog._on_pause(None)
            self.assertTrue(dialog._pause.is_set())
            self.assertEqual(dialog.pause_button.GetLabel(), i18n.tr("Resume"))
            self.assertEqual(dialog.status.control.GetValue(),
                             i18n.tr("Batch processing will pause after the current page."))
            dialog._on_pause(None)
            self.assertFalse(dialog._pause.is_set())
            self.assertEqual(dialog.pause_button.GetLabel(), i18n.tr("Pause"))
            self.assertEqual(dialog.status.control.GetValue(),
                             i18n.tr("Batch processing will continue."))
        finally:
            dialog.Destroy()

    def test_finished_summary_counts_completed_and_failed_files(self):
        dialog = self.make_dialog([self.folder / "one.pdf", self.folder / "two.png"])
        try:
            done = BatchItem(self.folder / "one.pdf", status="Done", pages=3)
            failed = BatchItem(self.folder / "two.png", status="Failed", error="Unreadable image")
            dialog._finished([done, failed], None)
            self.assertEqual(dialog.progress.GetValue(), 100)
            self.assertEqual(dialog.status.control.GetValue(),
                             i18n.tr("Batch finished. {0} files completed, {1} failed.", 1, 1))
            self.assertTrue(dialog.start_button.IsEnabled())
            self.assertFalse(dialog.pause_button.IsEnabled())
            self.assertTrue(dialog.close_button.IsEnabled())
            self.assertIn("[Done]", dialog.list.GetString(0))
            self.assertIn("Unreadable image", dialog.list.GetString(1))
        finally:
            dialog.Destroy()

    def test_stop_keeps_finished_files_message(self):
        dialog = self.make_dialog([self.folder / "one.pdf"])
        try:
            dialog._finished([BatchItem(self.folder / "one.pdf", status="Stopped")], "cancelled")
            self.assertEqual(dialog.progress.GetValue(), 0)
            self.assertIn("Finished files were kept",
                          dialog.status.control.GetValue())
            self.assertTrue(dialog.close_button.IsEnabled())
        finally:
            dialog.Destroy()

    def test_remove_and_clear_the_list(self):
        dialog = self.make_dialog([self.folder / "one.pdf", self.folder / "two.png"])
        try:
            dialog.list.SetSelection(0)
            dialog._on_remove(None)
            self.assertEqual(len(dialog._paths), 1)
            self.assertIn("two.png", dialog.list.GetString(0))
            dialog._on_clear(None)
            self.assertEqual(dialog.list.GetCount(), 0)
        finally:
            dialog.Destroy()


class AiDialogTests(UiTestCase):
    def make_dialog(self, images=None, saved="", set_calls=None):
        image = self.folder / "scan.png"
        real = images if images is not None else [(1, image)]

        def save(provider, key):
            if set_calls is not None:
                set_calls.append((provider, key))

        def remove(provider):
            return True

        patchers = [
            patch.object(ai_dialog, "extract_images", lambda *a, **k: real),
            patch.object(ai_dialog, "get_secret", lambda provider: saved),
            patch.object(ai_dialog, "set_secret", save),
            patch.object(ai_dialog, "delete_secret", remove),
            patch.object(ai_dialog, "notify", lambda *a, **k: None),
        ]
        for item in patchers:
            item.start()
            self.addCleanup(item.stop)
        dialog = ai_dialog.AiDescriptionDialog(None, self.announcer, image, "en")
        self.addCleanup(dialog.Destroy)
        pump(lambda: bool(dialog._images))
        return dialog

    def test_images_are_listed_and_nothing_is_sent_without_consent(self):
        dialog = self.make_dialog()
        self.assertEqual(dialog.image_list.GetCount(), 1)
        self.assertIn("Page 1", dialog.image_list.GetString(0))
        dialog._on_describe(None)
        self.assertEqual(dialog.status.control.GetValue(),
                         i18n.tr("Select the consent check box first. Nothing was sent."))
        self.assertFalse(dialog._busy)
        self.assertIn(i18n.tr("Gemini"), dialog.consent_check.GetLabel())

    def test_consent_without_a_key_is_reported_before_any_request(self):
        dialog = self.make_dialog(saved="")
        dialog.consent_check.SetValue(True)
        dialog._on_describe(None)
        self.assertEqual(dialog.status.control.GetValue(),
                         i18n.tr("Enter your provider API key first. It is stored only in Windows "
                                 "Credential Manager."))
        self.assertFalse(dialog._busy)

    def test_saving_a_key_uses_credential_storage_and_clears_the_box(self):
        calls = []
        dialog = self.make_dialog(saved="", set_calls=calls)
        dialog.key_box.SetValue("sk-test-123")
        dialog._on_save_key(None)
        self.assertEqual(calls, [("Gemini", "sk-test-123")])
        self.assertEqual(dialog.key_box.GetValue(), "", "the key is not left on screen")
        self.assertIn("Credential Manager", dialog.key_note.GetLabel())
        self.assertNotIn("sk-test-123", dialog.key_note.GetLabel())

    def test_provider_choice_changes_the_default_model_and_consent_wording(self):
        dialog = self.make_dialog()
        dialog.provider.SetSelection(1)
        dialog._on_provider(None)
        self.assertEqual(dialog.model_box.GetValue(), "gpt-4o")
        self.assertIn("OpenAI", dialog.consent_check.GetLabel())
        self.assertFalse(dialog.consent_check.GetValue(), "consent is asked again for another provider")

    def test_a_description_is_reviewed_and_inserted_with_its_page(self):
        dialog = self.make_dialog(images=[(3, self.folder / "scan.png")])
        dialog._finished(3, "A blue bar chart compares rainfall.", None)
        self.assertEqual(dialog.description_box.GetValue(),
                         "A blue bar chart compares rainfall.")
        self.assertIn("3", dialog.page_label.GetLabel())
        self.assertTrue(dialog.insert_button.IsEnabled())
        self.assertIn("Review and edit", dialog.status.control.GetValue())

        ended = []
        dialog.EndModal = lambda code: ended.append(code)
        with patch.object(ai_dialog, "confirm", lambda *a, **k: True):
            dialog._on_insert(None)
        self.assertEqual(dialog.result, (3, "A blue bar chart compares rainfall."))
        self.assertEqual(ended, [wx.ID_OK])

    def test_an_edited_description_is_inserted_as_written(self):
        dialog = self.make_dialog()
        dialog._finished(1, "Original description.", None)
        dialog.description_box.ChangeValue("Corrected description.")
        dialog.EndModal = lambda code: None
        with patch.object(ai_dialog, "confirm", lambda *a, **k: True):
            dialog._on_insert(None)
        self.assertEqual(dialog.result, (1, "Corrected description."))

    def test_a_provider_error_is_shown_without_the_key(self):
        shown = []
        dialog = self.make_dialog()
        with patch.object(ai_dialog, "notify", lambda parent, message, title="TextBridge": shown.append(message)):
            dialog._finished(1, None, "The provider refused the key sk-secret.")
        self.assertTrue(shown)
        self.assertIn("provider refused", dialog.status.control.GetValue())
        self.assertFalse(dialog._busy)
        self.assertFalse(dialog.insert_button.IsEnabled())


class UpdateDialogTests(UiTestCase):
    def show_with(self, behaviour):
        with patch.object(update_dialog.updates, "check_for_update", behaviour):
            dialog = UpdateDialog(None, self.announcer, "https://example.invalid/feed")
            self.addCleanup(dialog.Destroy)
            pump(lambda: not dialog._busy and dialog.status_box.GetValue()
                 != i18n.tr("Checking for updates..."))
            return dialog

    def test_latest_version_is_reported(self):
        dialog = self.show_with(lambda feed: None)
        self.assertEqual(dialog.status_box.GetValue(),
                         i18n.tr("You have the latest version of TextBridge."))
        self.assertFalse(dialog.download_button.IsEnabled())

    def test_unreachable_service_fails_safely(self):
        def broken(feed):
            raise RuntimeError("The update service returned HTTP 500. Try again later.")

        dialog = self.show_with(broken)
        self.assertIn("HTTP 500", dialog.status_box.GetValue())
        self.assertFalse(dialog.download_button.IsEnabled())
        self.assertTrue(dialog.close_button.IsEnabled())

    def test_verified_update_can_be_downloaded_and_is_described(self):
        info = UpdateInfo("1.4.0", "Fixes and Arabic improvements.", "https://example.invalid/setup.exe",
                          "a" * 64, 2 * 1024 * 1024)
        dialog = self.show_with(lambda feed: info)
        self.assertTrue(dialog.download_button.IsEnabled())
        self.assertIn("1.4.0", dialog.status_box.GetValue())
        self.assertIn("Fixes and Arabic improvements.", dialog.details.GetValue())
        self.assertIn("2.0 megabytes", dialog.details.GetValue())

    def test_update_without_a_fingerprint_cannot_be_downloaded(self):
        info = UpdateInfo("1.4.0", "Notes", "https://example.invalid/setup.exe", "")
        dialog = self.show_with(lambda feed: info)
        self.assertFalse(dialog.download_button.IsEnabled())
        self.assertIn("cannot be downloaded safely", dialog.details.GetValue())


class MainFrameProTests(UiTestCase):
    def make_frame(self, language="en"):
        i18n.configure(language)
        return MainFrame(Settings(self.folder / "settings.json"), self.announcer)

    def two_page_document(self):
        first = "Alpha page text"
        second = "Beta page text"
        document = "Page 1 of 2\n" + first + "\n\nPage 2 of 2\n" + second
        page_one = RecognizedPage(number=1, text=first, start=0, end=document.index("\n\n"))
        page_two = RecognizedPage(number=2, text=second, start=document.index("\n\n") + 2,
                                  end=len(document))
        return RecognitionDocument(plain_text=document, pages=[page_one, page_two])

    def test_finished_pages_are_appended_and_pages_can_be_navigated(self):
        frame = self.make_frame()
        try:
            frame._recognition_thread = object()  # a sentinel: pages are accepted while running
            frame._total_pages = 2
            frame._on_page_done(RecognizedPage(number=1, text="Alpha page text"))
            first = page_chunk("Alpha page text", 1, 2, True, frame._message_language)
            self.assertEqual(frame.document.GetValue(), first)

            frame._on_page_done(RecognizedPage(number=2, text="Beta page text"))
            both = first + page_chunk("Beta page text", 2, 2, True, frame._message_language)
            self.assertEqual(frame.document.GetValue(), both)

            frame._recognition = self.two_page_document()
            frame.document.ChangeValue(frame._recognition.plain_text)
            frame.document.SetInsertionPoint(0)
            frame.on_next_page()
            self.assertEqual(frame.status.control.GetValue(), i18n.tr("Page {0} of {1}.", 2, 2))
            self.assertEqual(frame.document.GetInsertionPoint(),
                             frame._recognition.pages[1].start)
            frame.on_previous_page()
            self.assertEqual(frame.document.GetInsertionPoint(), 0)
            frame.on_latest_page()
            self.assertEqual(frame.document.GetInsertionPoint(),
                             frame._recognition.pages[1].start)
        finally:
            frame.Destroy()

    def test_page_navigation_reports_when_no_page_is_ready(self):
        frame = self.make_frame()
        try:
            frame.on_next_page()
            self.assertEqual(frame.status.control.GetValue(),
                             i18n.tr("No completed page is available yet."))
            frame.on_latest_page()
            self.assertEqual(frame.status.control.GetValue(),
                             i18n.tr("No completed page is available yet."))
        finally:
            frame.Destroy()

    def test_review_moves_between_low_confidence_words(self):
        frame = self.make_frame()
        try:
            text = "hello wrld good wrld"
            word = OcrWord("wrld", 35, 1, 1, 0, 0, 10, 10)
            frame._recognition = RecognitionDocument(plain_text=text, words=[word, word])
            frame.document.ChangeValue(text)
            frame.document.SetInsertionPoint(0)
            frame.on_next_check()
            self.assertEqual(frame.document.GetStringSelection(), "wrld")
            self.assertEqual(frame.document.GetSelection()[0], text.index("wrld"))
            self.assertIn("1 of 2", frame.status.control.GetValue())
            frame.on_next_check()
            self.assertEqual(frame.document.GetSelection()[0], text.rindex("wrld"))
            self.assertIn("2 of 2", frame.status.control.GetValue())
            frame.on_next_check()
            self.assertEqual(frame.document.GetSelection()[0], text.index("wrld"),
                             "the search wraps around")
        finally:
            frame.Destroy()

    def test_review_ignores_edited_text(self):
        frame = self.make_frame()
        try:
            text = "hello wrld"
            frame._recognition = RecognitionDocument(
                plain_text=text, words=[OcrWord("wrld", 35, 1, 1, 0, 0, 10, 10)])
            frame.document.ChangeValue("hello world")
            frame.on_next_check()
            self.assertIn("No text to check was found", frame.status.control.GetValue())
        finally:
            frame.Destroy()

    def test_corrected_text_is_used_for_a_searchable_pdf_export(self):
        frame = self.make_frame()
        try:
            original = "First page.\n\nSecond page."
            boundary = original.index("\n\n")
            frame._recognition = RecognitionDocument(plain_text=original, pages=[
                RecognizedPage(number=1, text="First page.", start=0, end=boundary),
                RecognizedPage(number=2, text="Second page.", start=boundary + 2, end=len(original)),
            ])
            frame.document.ChangeValue(original)
            self.assertTrue(frame._text_matches_recognition())
            self.assertEqual([page.text for page in frame._pages_for_pdf_export()],
                             ["First page.", "Second page."])

            # The corrected text keeps the same page offsets, so each page gets exactly its part.
            frame.document.ChangeValue("Corrected 1\n\nCorrected 22")
            self.assertFalse(frame._text_matches_recognition())
            corrected = frame._pages_for_pdf_export()
            self.assertEqual([page.text for page in corrected], ["Corrected 1", "Corrected 22"])
            self.assertEqual([page.number for page in corrected], [1, 2])
        finally:
            frame.Destroy()

    def test_text_export_writes_the_corrected_document(self):
        frame = self.make_frame()
        try:
            frame.document.ChangeValue("First line\nمرحبا بالعالم\n")
            target = self.folder / "exported.txt"
            _FakeFileDialog.target = str(target)
            with patch.object(main_frame.wx, "FileDialog", new=lambda *a, **k: _FakeFileDialog()):
                frame.on_export("txt")
            self.assertTrue(target.is_file())
            self.assertEqual(target.read_text(encoding="utf-8"),
                             "First line\nمرحبا بالعالم\n")
            self.assertIn("Saved", frame.status.control.GetValue())
        finally:
            frame.Destroy()

    def test_export_refuses_an_empty_document_and_pdf_without_pages(self):
        frame = self.make_frame()
        try:
            frame.on_export("txt")
            self.assertEqual(frame.status.control.GetValue(),
                             i18n.tr("There is no recognized text to export yet."))
            frame.document.ChangeValue("Some text")
            frame.on_export("pdf")
            self.assertIn("Searchable PDF export needs recognized pages",
                          frame.status.control.GetValue())
        finally:
            frame.Destroy()

    def test_ai_description_is_inserted_at_the_cursor_and_can_be_undone(self):
        frame = self.make_frame()
        try:
            frame.document.ChangeValue("Existing text.")
            frame.document.SetInsertionPointEnd()
            source = self.folder / "scan.pdf"
            frame.path = source
            with patch.object(main_frame, "require_pro", lambda feature: True), \
                    patch.object(main_frame, "show_ai_description",
                                 lambda *a, **k: (2, "A chart of yearly rainfall.")):
                frame.on_ai_descriptions(None)
            text = frame.document.GetValue()
            self.assertTrue(text.startswith("Existing text."))
            self.assertIn(i18n.tr("Image description for page {0}:", 2), text)
            self.assertIn("A chart of yearly rainfall.", text)
            self.assertTrue(frame._dirty)
            self.assertIn("Ctrl+Z", frame.status.control.GetValue())

            frame.on_undo(None)
            self.assertEqual(frame.document.GetValue(), "Existing text.")
        finally:
            frame.Destroy()

    def test_batch_stays_available_when_the_trial_ends_but_ai_is_locked(self):
        self.end_trial()
        frame = self.make_frame()
        opened = []
        try:
            with patch.object(main_frame, "BatchDialog", lambda *a, **k: opened.append("batch")), \
                    patch.object(main_frame, "show_modal", lambda dialog: None), \
                    patch.object(main_frame, "show_ai_description", lambda *a, **k: opened.append("ai")):
                L.set_locked_message_handler(lambda label: False)
                frame.on_batch(None)
                self.assertEqual(opened, ["batch"], "batch OCR/export are Free, as in 1.1.0.1")
                frame.on_ai_descriptions(None)
            self.assertEqual(opened, ["batch"], "AI image descriptions stay a Pro feature")
        finally:
            L.set_locked_message_handler(None)
            frame.Destroy()

    def test_batch_is_available_before_during_and_after_the_trial(self):
        frame = self.make_frame()
        opened = []
        try:
            with patch.object(main_frame, "BatchDialog", lambda *a, **k: opened.append("batch")), \
                    patch.object(main_frame, "show_modal", lambda dialog: None):
                frame.on_batch(None)  # the shared service is on its trial in this test case
                self.assertEqual(opened, ["batch"])
                service = self.fresh_service_for_free()
                L.use_service(service)
                self.assertIs(service.refresh().edition, L.Edition.FREE)
                frame.on_batch(None)  # before the trial
                self.assertEqual(opened, ["batch", "batch"])
                service.start_trial()
                frame.on_batch(None)  # during the trial
                self.assertEqual(opened, ["batch", "batch", "batch"])
                self.end_trial()
                L.use_service(self.service)
                self.assertIs(self.service.refresh().edition, L.Edition.FREE)
                frame.on_batch(None)  # after the trial
                self.assertEqual(opened, ["batch", "batch", "batch", "batch"])
        finally:
            L.use_service(self.service)
            frame.Destroy()

    def fresh_service_for_free(self):
        trial = L.TrialService(MemoryStore(), MemoryStore(), MACHINE, self.clock)
        return L.LicenseService(trial, L.LicenseFileStore(self.folder / "free-license.dat"),
                                self.private.public_key(), MACHINE, self.clock)


class CorrectionDialogTests(UiTestCase):
    def make_dialog(self, consent=True, fake=None):
        options = text_correction.CorrectionOptions(provider="OpenAI", model="gpt-test")
        patcher = patch.object(correction_dialog.text_correction, "correct", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        dialog = correction_dialog.CorrectionDialog(
            None, self.announcer, "bad text", options, "sk-secret", consent=consent)
        self.addCleanup(dialog.Destroy)
        return dialog

    def test_the_dialog_passes_consent_and_shows_the_answer_for_review(self):
        captured = {}

        def fake(text, options, key, consent, token=None):
            captured.update(text=text, provider=options.provider, key=key, consent=consent)
            return "good text"

        dialog = self.make_dialog(consent=True, fake=fake)
        self.assertTrue(pump(lambda: dialog.corrected.GetValue() == "good text"))
        self.assertEqual(captured, {"text": "bad text", "provider": "OpenAI", "key": "sk-secret",
                                    "consent": True})
        self.assertEqual(dialog.original.GetValue(), "bad text")
        self.assertTrue(dialog.apply_button.IsEnabled())
        self.assertEqual(dialog.progress.GetValue(), 100)
        self.assertIn("ready", dialog.status.control.GetValue().lower())

    def test_without_consent_the_dialog_does_not_claim_permission(self):
        captured = {}

        def fake(text, options, key, consent, token=None):
            captured["consent"] = consent
            return "good text"

        dialog = self.make_dialog(consent=False, fake=fake)
        self.assertTrue(pump(lambda: dialog.corrected.GetValue() == "good text"))
        self.assertFalse(captured["consent"])

    def test_a_failed_request_keeps_the_original_and_disables_apply(self):
        def fake(*args, **kwargs):
            raise text_correction.AiError("The AI provider refused the API key.")

        dialog = self.make_dialog(consent=True, fake=fake)
        self.assertTrue(pump(lambda: "refused" in dialog.status_box.GetValue()))
        self.assertFalse(dialog.apply_button.IsEnabled())
        self.assertEqual(dialog.original.GetValue(), "bad text")
        self.assertEqual(dialog.corrected.GetValue(), "")


class OnlineCorrectionFrameTests(UiTestCase):
    def make_frame(self):
        frame = MainFrame(Settings(self.folder / "settings.json"), self.announcer)
        frame.settings.set("OfflineOnlyMode", False)
        frame.settings.set("AllowApiDocumentContent", True)
        frame.settings.set("AllowApiOcrCorrection", True)
        frame.settings.set("ApiProvider", "OpenAI")
        frame.settings.set("OpenAiModel", "gpt-test")
        return frame

    def test_a_reviewed_answer_replaces_only_the_selection_and_can_be_undone(self):
        frame = self.make_frame()
        try:
            frame.document.ChangeValue("bad text and more")
            frame.document.SetSelection(0, len("bad text"))
            calls = []

            def capture(*args, **kwargs):
                calls.append((args, kwargs))
                return "good text"

            with patch.object(main_frame, "get_secret", lambda provider: "sk-key"), \
                    patch.object(main_frame, "confirm", lambda *a, **k: True), \
                    patch.object(main_frame, "show_correction", capture):
                frame.on_online_correction(None)
            self.assertEqual(frame.document.GetValue(), "good text and more")
            self.assertEqual(frame.document.GetStringSelection(), "good text")
            self.assertIn("Ctrl+Z", frame.status.control.GetValue())
            self.assertEqual(calls[0][0][2], "bad text")
            self.assertTrue(calls[0][1].get("consent"), "the dialog receives the confirmed consent")

            frame.on_undo(None)
            self.assertEqual(frame.document.GetValue(), "bad text and more")
        finally:
            frame.Destroy()

    def test_offline_only_mode_never_reaches_the_network(self):
        frame = self.make_frame()
        try:
            frame.settings.set("OfflineOnlyMode", True)
            frame.document.ChangeValue("bad text")
            frame.document.SetSelection(0, len("bad text"))
            shown = []
            with patch.object(main_frame, "notify", lambda *a, **k: None), \
                    patch.object(main_frame, "confirm", lambda *a, **k: shown.append("confirm")), \
                    patch.object(main_frame, "show_correction", lambda *a, **k: shown.append("dialog")):
                frame.on_online_correction(None)
            self.assertEqual(shown, [])
            self.assertIn("Offline only mode", frame.status.control.GetValue())
            self.assertEqual(frame.document.GetValue(), "bad text")
        finally:
            frame.Destroy()

    def test_missing_permission_or_key_stops_before_confirmation(self):
        frame = self.make_frame()
        try:
            frame.document.ChangeValue("bad text")
            frame.document.SetSelection(0, len("bad text"))
            shown = []
            with patch.object(main_frame, "notify", lambda *a, **k: None), \
                    patch.object(main_frame, "confirm", lambda *a, **k: shown.append("confirm")):
                frame.settings.set("AllowApiOcrCorrection", False)
                frame.on_online_correction(None)
                self.assertIn("not allowed", frame.status.control.GetValue())

                frame.settings.set("AllowApiOcrCorrection", True)
                frame.settings.set("AllowApiDocumentContent", False)
                frame.on_online_correction(None)
                self.assertIn("document text", frame.status.control.GetValue())

                frame.settings.set("AllowApiDocumentContent", True)
                with patch.object(main_frame, "get_secret", lambda provider: None):
                    frame.on_online_correction(None)
                self.assertIn("No API key", frame.status.control.GetValue())
            self.assertEqual(shown, [])
        finally:
            frame.Destroy()

    def test_no_selection_and_whitespace_are_reported_without_a_request(self):
        frame = self.make_frame()
        try:
            shown = []
            with patch.object(main_frame, "notify", lambda *a, **k: None), \
                    patch.object(main_frame, "show_correction", lambda *a, **k: shown.append("dialog")):
                frame.document.ChangeValue("bad text")
                frame.document.SetSelection(0, 0)
                frame.on_online_correction(None)
                self.assertIn("Select the text", frame.status.control.GetValue())

                frame.document.SetValue("   ")
                frame.document.SetSelection(0, 3)
                frame.on_online_correction(None)
                self.assertIn("no text to correct", frame.status.control.GetValue().lower())
            self.assertEqual(shown, [])
        finally:
            frame.Destroy()

    def test_more_than_twelve_thousand_characters_are_refused_before_sending(self):
        frame = self.make_frame()
        try:
            frame.document.ChangeValue("a" * (text_correction.MAX_CORRECTION_CHARS + 1))
            frame.document.SetSelection(0, text_correction.MAX_CORRECTION_CHARS + 1)
            shown = []
            with patch.object(main_frame, "notify", lambda *a, **k: None), \
                    patch.object(main_frame, "get_secret", lambda provider: "sk-key"), \
                    patch.object(main_frame, "confirm", lambda *a, **k: shown.append("confirm")), \
                    patch.object(main_frame, "show_correction", lambda *a, **k: shown.append("dialog")):
                frame.on_online_correction(None)
            self.assertEqual(shown, [])
            self.assertIn("12000", frame.status.control.GetValue())
        finally:
            frame.Destroy()

    def test_declining_the_confirmation_sends_nothing(self):
        frame = self.make_frame()
        try:
            frame.document.ChangeValue("bad text")
            frame.document.SetSelection(0, len("bad text"))
            shown = []
            with patch.object(main_frame, "get_secret", lambda provider: "sk-key"), \
                    patch.object(main_frame, "confirm", lambda *a, **k: False), \
                    patch.object(main_frame, "show_correction", lambda *a, **k: shown.append("dialog")):
                frame.on_online_correction(None)
            self.assertEqual(shown, [])
            self.assertIn("No text was sent", frame.status.control.GetValue())
            self.assertEqual(frame.document.GetValue(), "bad text")
        finally:
            frame.Destroy()

    def test_cancelling_the_review_keeps_the_original(self):
        frame = self.make_frame()
        try:
            frame.document.ChangeValue("bad text")
            frame.document.SetSelection(0, len("bad text"))
            with patch.object(main_frame, "get_secret", lambda provider: "sk-key"), \
                    patch.object(main_frame, "confirm", lambda *a, **k: True), \
                    patch.object(main_frame, "show_correction", lambda *a, **k: None):
                frame.on_online_correction(None)
            self.assertIn("not applied", frame.status.control.GetValue())
            self.assertEqual(frame.document.GetValue(), "bad text")
        finally:
            frame.Destroy()

    def test_an_edited_document_is_never_replaced_with_a_stale_answer(self):
        frame = self.make_frame()
        try:
            frame.document.ChangeValue("bad text")
            frame.document.SetSelection(0, len("bad text"))

            def edit_then_return(*args, **kwargs):
                frame.document.ChangeValue("different text")
                return "good text"

            with patch.object(main_frame, "get_secret", lambda provider: "sk-key"), \
                    patch.object(main_frame, "confirm", lambda *a, **k: True), \
                    patch.object(main_frame, "show_correction", edit_then_return), \
                    patch.object(main_frame, "notify", lambda *a, **k: None):
                frame.on_online_correction(None)
            self.assertIn("document changed", frame.status.control.GetValue())
            self.assertEqual(frame.document.GetValue(), "different text")
        finally:
            frame.Destroy()

    def test_the_cancel_command_only_reports_when_there_is_a_request(self):
        frame = self.make_frame()
        try:
            frame.on_cancel_api(None)
            self.assertIn("no online request", frame.status.control.GetValue().lower())

            token = main_frame.CancellationToken()
            frame._api_token = token
            frame.on_cancel_api(None)
            self.assertTrue(token.is_cancelled)
            self.assertIn("cancelled", frame.status.control.GetValue().lower())
        finally:
            frame.Destroy()


if __name__ == "__main__":
    unittest.main()
