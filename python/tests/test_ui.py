"""Tests for the windows: accessible names, tab order, first-control focus, languages and the license flow."""

import datetime as dt
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ["TEXTBRIDGE_NO_SPEECH"] = "1"  # tests must never speak through the screen reader running on this PC

import wx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_licensing import MACHINE, START, Clock, MemoryStore, make_key  # noqa: E402
from textbridge import i18n, license_text  # noqa: E402
from textbridge import licensing as L  # noqa: E402
from textbridge.__main__ import startup_paths  # noqa: E402
from textbridge.a11y import Announcer, accessible_name  # noqa: E402
from textbridge.settings import Settings  # noqa: E402
from textbridge.ui import license_dialogs  # noqa: E402
from textbridge.ui.about_dialog import AboutDialog, build_details  # noqa: E402
from textbridge.ui.diagnostics_dialog import DiagnosticsDialog, build_diagnostics  # noqa: E402
from textbridge.ui.find_replace import FindReplaceDialog  # noqa: E402
from textbridge.ui.main_frame import ID_CONTACT, ID_ENTER_KEY, ID_FIND, ID_FOCUS_DOCUMENT, ID_FOCUS_STATUS, ID_LICENSE, MainFrame  # noqa: E402
from textbridge.ui.settings_dialogs import ReadingAppearanceDialog  # noqa: E402

APP = wx.App(False)


def has_arabic(text: str) -> bool:
    return any("؀" <= c <= "ۿ" for c in text)


class UiTestCase(unittest.TestCase):
    def setUp(self):
        self.private = Ed25519PrivateKey.generate()
        self.clock = Clock()
        self.folder = Path(tempfile.mkdtemp(prefix="tb-ui-"))
        trial = L.TrialService(MemoryStore(), MemoryStore(), MACHINE, self.clock)
        self.service = L.LicenseService(trial, L.LicenseFileStore(self.folder / "license.dat"),
                                        self.private.public_key(), MACHINE, self.clock)
        self.service.refresh()
        # The UI tests cover the trial wording, so they ask for the trial explicitly,
        # exactly as a user would from the License dialog.
        self.service.start_trial()
        L.use_service(self.service)
        self.announcer = Announcer(enabled=False)
        i18n.configure("en")

    def tearDown(self):
        L.use_service(None)
        L.set_locked_message_handler(None)
        i18n.configure("en")

    def end_trial(self):
        self.clock.now = START + dt.timedelta(days=20)
        self.service.refresh()

    def run_modal(self, dialog, inspect):
        """Shows the dialog, runs `inspect` once it is on screen, then closes it."""
        results = {}

        def step():
            try:
                results["value"] = inspect()
            finally:
                dialog.EndModal(wx.ID_CANCEL)

        wx.CallLater(400, step)
        dialog.ShowModal()
        return results.get("value")

    def tab_order(self, dialog):
        """The names a screen reader would speak while pressing Tab from the first control."""
        names = []
        first = wx.Window.FindFocus()
        for _ in range(12):
            current = wx.Window.FindFocus()
            if current is None:
                break
            names.append(accessible_name(current))
            current.Navigate(wx.NavigationKeyEvent.IsForward)
            wx.GetApp().Yield()
            if wx.Window.FindFocus() is first:
                break
        return names


class DialogTests(UiTestCase):
    def test_activation_dialog_in_both_languages(self):
        for language in ("en", "ar"):
            with self.subTest(language=language):
                i18n.configure(language)
                dialog = license_dialogs.ActivationDialog(None, self.announcer, self.service)
                self.assertEqual(dialog.GetLayoutDirection(), wx.Layout_RightToLeft if language == "ar" else wx.Layout_LeftToRight)
                for control in (dialog.edition_box, dialog.machine_id_box, dialog.copy_machine_button, dialog.key_box,
                                dialog.status.control, dialog.paste_button, dialog.activate_button, dialog.close_button):
                    self.assertTrue(accessible_name(control).strip(), "every control has a name")
                self.assertEqual(dialog.machine_id_box.GetValue(), MACHINE)
                self.assertFalse(dialog.machine_id_box.IsEditable())

                def inspect():
                    focus = wx.Window.FindFocus()
                    return focus is dialog.edition_box, self.tab_order(dialog)

                (first_has_focus, order) = self.run_modal(dialog, inspect)
                self.assertTrue(first_has_focus, "focus moves to the first control when the window opens")
                expected = [tr_ for tr_ in ["Edition status", "Machine ID", "Copy machine ID", "License key", "Status",
                                            "Paste key and activate", "Activate", "Close"]]
                self.assertEqual(order[:8], [i18n.tr(t) for t in expected], "tab order follows the reading order")
                dialog.Destroy()

    def test_paste_key_and_activate_takes_the_key_from_a_whole_email(self):
        shown = []
        original = license_dialogs.notify
        license_dialogs.notify = lambda parent, message, title="TextBridge": shown.append(message)
        self.addCleanup(setattr, license_dialogs, "notify", original)
        for language in ("en", "ar"):
            with self.subTest(language=language):
                i18n.configure(language)
                self.service.deactivate()
                dialog = license_dialogs.ActivationDialog(None, self.announcer, self.service)
                ended = []
                dialog.EndModal = ended.append
                dialog._clipboard_text = lambda: "   "
                dialog._on_paste_and_activate()
                self.assertFalse(ended, "an empty clipboard activates nothing")
                key = make_key(self.private, machine=MACHINE)
                email = "Hello,\nYour TextBridge Pro license key is:\n" + key + "\nThank you!\nIman"
                dialog._clipboard_text = lambda: email
                dialog._on_paste_and_activate()
                self.assertEqual(ended, [wx.ID_OK])
                self.assertEqual(self.service.snapshot.edition, L.Edition.PRO)
                dialog.Destroy()

    def test_notice_dialog_controls_and_contact_details(self):
        for language in ("en", "ar"):
            with self.subTest(language=language):
                i18n.configure(language)
                dialog = license_dialogs.ProNoticeDialog(None, license_text.trial_ended_text(), self.announcer, self.service)
                self.assertIn(L.SUPPORT_EMAIL, dialog.contact_box.GetValue())
                self.assertFalse(dialog.contact_box.IsEditable())
                self.assertEqual(has_arabic(dialog.message_box.GetValue()), language == "ar")

                def inspect():
                    return wx.Window.FindFocus() is dialog.message_box, self.tab_order(dialog)

                first_has_focus, order = self.run_modal(dialog, inspect)
                self.assertTrue(first_has_focus)
                self.assertEqual(order[:7], [i18n.tr("Message"), i18n.tr("Contact details"), i18n.tr("Status"), i18n.tr("Enter license key...").rstrip("."), i18n.tr("Copy contact details"), i18n.tr("Send email...").rstrip("."), i18n.tr("Close")])
                dialog.Destroy()

    def test_copy_buttons_put_text_on_the_clipboard_and_report(self):
        dialog = license_dialogs.ActivationDialog(None, self.announcer, self.service)
        dialog._on_copy_machine(None)
        data = wx.TextDataObject()
        wx.TheClipboard.Open()
        wx.TheClipboard.GetData(data)
        wx.TheClipboard.Close()
        self.assertEqual(data.GetText(), MACHINE)
        self.assertEqual(dialog.status.control.GetValue(), i18n.tr("Machine ID copied to the clipboard."))
        dialog.Destroy()

    def test_wrong_key_is_reported_in_a_message_and_in_the_status_area(self):
        self.end_trial()
        shown = []
        original = license_dialogs.notify
        license_dialogs.notify = lambda parent, message, title="TextBridge": shown.append(message)
        try:
            dialog = license_dialogs.ActivationDialog(None, self.announcer, self.service)
            dialog.key_box.SetValue("AAAAA-BBBBB-CCCCC")
            dialog._on_activate(None)
            expected = i18n.tr("The license key is incomplete or has a typing mistake. Check it and try again. Spaces and hyphens do not matter.")
            self.assertEqual(shown, [expected])
            self.assertEqual(dialog.status.control.GetValue(), expected)
            dialog.key_box.SetValue("")
            dialog._on_activate(None)
            self.assertEqual(shown[-1], i18n.tr("Enter a license key first."))
            dialog.Destroy()
        finally:
            license_dialogs.notify = original

    def test_valid_key_activates_pro(self):
        self.end_trial()
        shown = []
        original = license_dialogs.notify
        license_dialogs.notify = lambda parent, message, title="TextBridge": shown.append(message)
        try:
            dialog = license_dialogs.ActivationDialog(None, self.announcer, self.service)
            dialog.key_box.SetValue(make_key(self.private, name="Sara"))

            def inspect():
                dialog._on_activate(None)
                return None

            wx.CallLater(300, inspect)
            result = dialog.ShowModal()
            self.assertEqual(result, wx.ID_OK)
            self.assertTrue(L.is_pro())
            self.assertIn("Sara", shown[0])
            dialog.Destroy()
        finally:
            license_dialogs.notify = original

    def test_about_dialog_shows_edition_and_trial_days(self):
        for language in ("en", "ar"):
            with self.subTest(language=language):
                i18n.configure(language)
                text = build_details()
                self.assertIn("14", text)
                self.assertIn("iman.rammal@gmail.com", text)
                self.assertNotIn("+974", text)
                self.assertEqual(has_arabic(text.split("\n")[2]), language == "ar")
                dialog = AboutDialog(None, self.announcer)
                self.assertTrue(accessible_name(dialog.details))
                self.assertFalse(dialog.details.IsEditable())
                first = self.run_modal(dialog, lambda: wx.Window.FindFocus() is dialog.details)
                self.assertTrue(first)
                dialog.Destroy()


    def test_about_dialog_has_working_link_buttons(self):
        from textbridge.ui import about_dialog
        opened = []
        original = wx.LaunchDefaultBrowser
        wx.LaunchDefaultBrowser = lambda url, *a: opened.append(url) or True
        try:
            for language in ("en", "ar"):
                i18n.configure(language)
                dialog = AboutDialog(None, self.announcer)
                self.assertEqual(len(dialog.link_buttons), len(about_dialog.LINKS))
                for button in dialog.link_buttons:
                    self.assertTrue(accessible_name(button))
                    button.ProcessWindowEvent(wx.CommandEvent(wx.wxEVT_BUTTON, button.GetId()))
                dialog.Destroy()
                self.assertIn("https://github.com/ihrammal/textbridge", build_details())
        finally:
            wx.LaunchDefaultBrowser = original
            i18n.configure("en")
        self.assertIn("https://github.com/ihrammal/textbridge", opened)
        self.assertIn("mailto:iman.rammal@gmail.com", opened)


class MainFrameTests(UiTestCase):
    def make_frame(self, language="en"):
        i18n.configure(language)
        return MainFrame(Settings(self.folder / "settings.json"), self.announcer)

    def test_menus_have_shortcuts_and_arabic_labels(self):
        for language in ("en", "ar"):
            with self.subTest(language=language):
                frame = self.make_frame(language)
                bar = frame.GetMenuBar()
                labels = [bar.GetMenuLabel(i) for i in range(bar.GetMenuCount())]
                self.assertEqual(len(labels), 7, "File, Edit, View, Recognize, Review, Settings, Help")
                self.assertEqual(any(has_arabic(label) for label in labels), language == "ar")
                self.assertIsNotNone(bar.FindItemById(wx.ID_ABOUT))
                self.assertIsNotNone(bar.FindItemById(wx.ID_OPEN))
                self.assertIn("Ctrl+O", bar.FindItemById(wx.ID_OPEN).GetItemLabel())
                self.assertIn("Ctrl+F", bar.FindItemById(ID_FIND).GetItemLabel())
                self.assertIn("F6", bar.FindItemById(ID_FOCUS_DOCUMENT).GetItemLabel())
                self.assertIn("Shift+F6", bar.FindItemById(ID_FOCUS_STATUS).GetItemLabel())
                self.assertIn("Ctrl+L", bar.FindItemById(ID_LICENSE).GetItemLabel())
                self.assertIn("Ctrl+F12", bar.FindItemById(ID_ENTER_KEY).GetItemLabel())
                self.assertIn("Ctrl+Alt+C", bar.FindItemById(ID_CONTACT).GetItemLabel())
                for control in (frame.document, frame.status.control, frame.previous_page, frame.next_page):
                    self.assertTrue(accessible_name(control).strip(), "every control has a name")
                self.assertEqual(frame.GetLayoutDirection(), wx.Layout_RightToLeft if language == "ar" else wx.Layout_LeftToRight)
                frame.Destroy()

    def test_every_menu_item_has_its_own_access_letter(self):
        import re
        arabic_letter = re.compile(r"[\u0600-\u06FF]")
        for language in ("en", "ar"):
            frame = self.make_frame(language)
            try:
                def check(menu, where):
                    letters = []
                    for item in menu.GetMenuItems():
                        if item.IsSeparator():
                            continue
                        text = item.GetItemLabel().split("\t")[0]
                        match = re.search(r"&([^&])", text)
                        if item.IsEnabled():
                            self.assertIsNotNone(match, (language, where, text))
                        if match:
                            if language == "ar":
                                self.assertRegex(match.group(1), arabic_letter, (where, text))
                            letters.append(match.group(1).lower())
                        if item.GetSubMenu() is not None:
                            check(item.GetSubMenu(), text)
                    self.assertEqual(len(letters), len(set(letters)), (language, where, letters))
                bar = frame.GetMenuBar()
                for index in range(bar.GetMenuCount()):
                    check(bar.GetMenu(index), bar.GetMenuLabel(index))
            finally:
                frame.Destroy()

    def test_entry_dialog_buttons_follow_the_interface_language(self):
        from textbridge import i18n
        from textbridge.a11y import translate_buttons
        frame = self.make_frame()
        previous = "ar" if i18n.is_arabic() else "en"
        try:
            i18n.configure("ar")
            dialog = translate_buttons(wx.TextEntryDialog(frame, "1", "2"))
            self.assertEqual(dialog.FindWindowById(wx.ID_OK).GetLabel(), "موافق")
            self.assertEqual(dialog.FindWindowById(wx.ID_CANCEL).GetLabel(), "إلغاء")
            dialog.Destroy()
        finally:
            i18n.configure(previous)
            frame.Destroy()

    def test_ctrl_f12_opens_activation_with_focus_in_the_key_box(self):
        # The same shortcut as BrailleBuddy and Accessible Media Transcriber.
        from textbridge.ui import main_frame
        seen = {}

        def fake_modal(dialog):
            seen['dialog'] = type(dialog).__name__
            seen['first_is_key_box'] = dialog._first_control is dialog.key_box
            dialog.Destroy()
            return wx.ID_CANCEL

        frame = self.make_frame()
        original = main_frame.show_modal
        main_frame.show_modal = fake_modal
        try:
            frame.ProcessEvent(wx.CommandEvent(wx.wxEVT_MENU, ID_ENTER_KEY))
        finally:
            main_frame.show_modal = original
            frame.Destroy()
        self.assertEqual(seen, {'dialog': 'ActivationDialog', 'first_is_key_box': True})

    def test_startup_paths_ignores_switches_and_keeps_document_paths(self):
        paths = startup_paths(["C:\\Scans\\report.pdf", "--no-splash", "notes.txt"])
        self.assertEqual([path.name for path in paths], ["report.pdf", "notes.txt"])
        self.assertEqual(startup_paths([]), [])
        frame = self.make_frame()
        source = self.folder / "opened-at-startup.txt"
        source.write_text("Startup document", encoding="utf-8")
        self.assertTrue(frame.open_path(source, announce=False))
        self.assertEqual(frame.document.GetValue(), "Startup document")
        frame.Destroy()

    def test_missing_or_unsupported_startup_path_fails_without_hanging(self):
        # A path from "Open with" or the command line may no longer exist. open_path must return
        # False and report one message; it must not raise or wait for input by itself.
        from textbridge.ui import main_frame as main_frame_module

        shown = []
        original = main_frame_module.notify
        main_frame_module.notify = lambda parent, message, title="TextBridge": shown.append(message)
        try:
            frame = self.make_frame()
            missing = self.folder / "no-longer-there.pdf"
            self.assertFalse(frame.open_path(missing, announce=False))
            self.assertIn("could not be found", shown[-1].lower())
            unsupported = self.folder / "program.exe"
            unsupported.write_bytes(b"MZ\x00\x00")
            self.assertFalse(frame.open_path(unsupported, announce=False))
            self.assertIn("not supported", shown[-1].lower())
            self.assertEqual(len(shown), 2)
            frame.Destroy()
        finally:
            main_frame_module.notify = original

    def test_open_and_save_text_round_trip(self):
        frame = self.make_frame()
        source = self.folder / "source.txt"
        source.write_text("First line\nمرحبا بالعالم\n", encoding="utf-8")
        self.assertTrue(frame.open_path(source, announce=False))
        self.assertEqual(frame.document.GetValue(), "First line\nمرحبا بالعالم\n")
        self.assertEqual(frame.path, source)
        self.assertFalse(frame._dirty)

        frame.document.ChangeValue("Edited text")
        saved = self.folder / "saved.txt"
        self.assertTrue(frame.save_to(saved))
        self.assertEqual(saved.read_text(encoding="utf-8"), "Edited text")
        self.assertEqual(frame.path, saved)
        self.assertFalse(frame._dirty)
        self.assertIn("saved.txt - TextBridge", frame.GetTitle())
        frame.Destroy()

    def test_status_bar_toggle_and_focus(self):
        frame = self.make_frame()
        frame.set_status_bar_visible(False)
        self.assertFalse(frame.status_panel.IsShown())
        self.assertFalse(frame.settings.get("ShowStatusBar"))
        frame.on_focus_status(None)
        self.assertTrue(frame.status_panel.IsShown())
        self.assertTrue(frame.settings.get("ShowStatusBar"))
        self.assertEqual(frame.status.control.GetValue(),
                         i18n.tr("Status bar shown."))
        frame.Destroy()

    def test_reading_appearance_saves_settings(self):
        settings = Settings(self.folder / "appearance.json")
        dialog = ReadingAppearanceDialog(None, self.announcer, settings)
        dialog.family.SetStringSelection("Arial")
        dialog.document_size.SetValue(24)
        dialog.interface_size.SetValue(16)
        dialog.bold.SetValue(True)
        dialog.contrast.SetSelection(1)

        def save():
            dialog._on_save(None)

        wx.CallLater(250, save)
        try:
            self.assertEqual(dialog.ShowModal(), wx.ID_OK)
        finally:
            dialog.Destroy()
        self.assertEqual(settings.get("DocumentFontFamily"), "Arial")
        self.assertEqual(settings.get("DocumentFontSize"), 24.0)
        self.assertEqual(settings.get("InterfaceFontSize"), 16.0)
        self.assertTrue(settings.get("DocumentBold"))
        self.assertEqual(settings.get("ReadingColors"), "white_on_black")

    def test_find_and_replace_all(self):
        parent = wx.Frame(None)
        document = wx.TextCtrl(parent, style=wx.TE_MULTILINE)
        document.ChangeValue("alpha beta alpha")
        dialog = FindReplaceDialog(parent, document, self.announcer, replace=True)
        try:
            dialog.find_box.SetValue("alpha")
            dialog.replace_box.SetValue("gamma")
            dialog._on_replace_all(None)
            self.assertEqual(document.GetValue(), "gamma beta gamma")
            self.assertEqual(dialog.status.control.GetValue(),
                             i18n.tr("{0} occurrences replaced.", 2))
        finally:
            dialog.Destroy()
            parent.Destroy()

    def test_find_dialog_hides_replacement_controls(self):
        parent = wx.Frame(None)
        document = wx.TextCtrl(parent, style=wx.TE_MULTILINE)
        document.ChangeValue("alpha beta")
        dialog = FindReplaceDialog(parent, document, self.announcer, replace=False)
        try:
            self.assertFalse(dialog.replace_box.IsShown())
            self.assertFalse(dialog.replace_button.IsShown())
            self.assertFalse(dialog.replace_all_button.IsShown())
            dialog.find_box.SetValue("beta")
            dialog._on_find(None)
            self.assertEqual(document.GetStringSelection(), "beta")
        finally:
            dialog.Destroy()
            parent.Destroy()

    def test_diagnostics_are_safe_and_copyable(self):
        settings = Settings(self.folder / "diagnostics.json")
        report = build_diagnostics(settings)
        self.assertIn("TextBridge", report)
        self.assertIn(i18n.tr("This report contains no document text, API keys or logs."), report)
        dialog = DiagnosticsDialog(None, self.announcer, settings)
        try:
            self.assertFalse(dialog.details.IsEditable())
            self.assertEqual(dialog.details.GetValue(), report)
            dialog._on_copy(None)
            data = wx.TextDataObject()
            wx.TheClipboard.Open()
            wx.TheClipboard.GetData(data)
            wx.TheClipboard.Close()
            self.assertEqual(data.GetText(), report)
        finally:
            dialog.Destroy()

    def test_startup_announces_trial_days_in_the_status_area(self):
        for language, marker in (("en", "Pro trial days remaining: 14."), ("ar", None)):
            with self.subTest(language=language):
                frame = self.make_frame(language)
                frame.announce_license()
                text = frame.status.control.GetValue()
                self.assertIn("14", text)
                self.assertEqual(text, marker if marker else i18n.tr("Pro trial days remaining: {0}.", 14))
                frame.Destroy()

    def test_trial_end_notice_opens_once(self):
        self.end_trial()
        frame = self.make_frame()
        opened = []
        original = sys.modules["textbridge.ui.main_frame"].show_trial_ended
        sys.modules["textbridge.ui.main_frame"].show_trial_ended = lambda parent, announcer: opened.append(1) or wx.ID_CANCEL
        try:
            frame.announce_license()
            frame.announce_license()
            self.assertEqual(opened, [1], "the dialog opens by itself only once")
            self.assertTrue(frame.settings.get("TrialEndNoticeShown"))
            self.assertIn(i18n.tr("Pro features are locked. Free features still work. Press Ctrl+L for license options."),
                          frame.status.control.GetValue())
        finally:
            sys.modules["textbridge.ui.main_frame"].show_trial_ended = original
            frame.Destroy()

    def test_locked_feature_message_names_the_feature(self):
        self.end_trial()
        for language in ("en", "ar"):
            i18n.configure(language)
            text = license_text.feature_locked_text("Batch export")
            self.assertIn("Batch export", text)
            self.assertEqual(has_arabic(text), language == "ar")


if __name__ == "__main__":
    unittest.main()
