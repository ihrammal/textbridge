"""Checks what Windows accessibility (MSAA) tells a screen reader about every control.

This reads the real accessible name and role of each text box and button, the same way NVDA, JAWS
and Narrator do. It needs the development-only library comtypes (see requirements-dev.txt) and is
skipped when that is not installed.
"""

import ctypes
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["TEXTBRIDGE_NO_SPEECH"] = "1"

try:
    import comtypes.client
    comtypes.client.GetModule("oleacc.dll")
    from comtypes.gen import Accessibility
except Exception:  # pragma: no cover
    comtypes = None

import wx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_ui import UiTestCase  # noqa: E402
from textbridge import i18n, license_text  # noqa: E402
from textbridge.settings import Settings  # noqa: E402
from textbridge.ui import (ai_dialog, correction_dialog, license_dialogs, settings_dialogs,
                           update_dialog)  # noqa: E402
from textbridge.services import text_correction  # noqa: E402
from textbridge.ui.about_dialog import AboutDialog  # noqa: E402
from textbridge.ui.batch_dialog import BatchDialog  # noqa: E402
from textbridge.ui.main_frame import MainFrame  # noqa: E402
from textbridge.ui.review_dialog import ReviewDialog  # noqa: E402
from textbridge.services.ocr_types import OcrWord  # noqa: E402
from textbridge.services.recognition import RecognitionOptions  # noqa: E402

ROLE_TEXT, ROLE_PUSHBUTTON = 42, 43


def msaa(window: wx.Window):
    """Returns (accessible name, role) as a screen reader would read them."""
    acc = ctypes.POINTER(Accessibility.IAccessible)()
    ctypes.oledll.oleacc.AccessibleObjectFromWindow(window.GetHandle(), 0xFFFFFFFC,
                                                    ctypes.byref(Accessibility.IAccessible._iid_), ctypes.byref(acc))
    return acc.accName(0), acc.accRole(0)


def controls(window: wx.Window):
    for child in window.GetChildren():
        if isinstance(child, (wx.TextCtrl, wx.Button)):
            yield child
        yield from controls(child)


@unittest.skipIf(comtypes is None, "comtypes is not installed")
class MsaaTests(UiTestCase):
    def assert_named(self, window, label):
        found = 0
        for control in controls(window):
            name, role = msaa(control)
            found += 1
            self.assertTrue(name and name.strip(), f"{label}: a control has no accessible name")
            self.assertIn(role, (ROLE_TEXT, ROLE_PUSHBUTTON), f"{label}: '{name}' lost its native role")
            if isinstance(control, wx.Button):
                self.assertEqual(role, ROLE_PUSHBUTTON)
        self.assertGreaterEqual(found, 2, label)

    def test_every_control_has_a_name_and_native_role_in_both_languages(self):
        for language in ("en", "ar"):
            i18n.configure(language)
            frame = MainFrame(Settings(self.folder / "s.json"), self.announcer)
            self.assert_named(frame, f"main window ({language})")
            frame.Destroy()
            for dialog in (license_dialogs.ActivationDialog(None, self.announcer, self.service),
                           license_dialogs.ProNoticeDialog(None, license_text.trial_ended_text(), self.announcer, self.service),
                           AboutDialog(None, self.announcer)):
                self.assert_named(dialog, f"{type(dialog).__name__} ({language})")
                dialog.Destroy()

    def test_new_windows_have_accessible_names_and_native_roles(self):
        """The Pro, batch, AI and update windows expose the same names a screen reader reads."""
        image = self.folder / "scan.png"
        from PIL import Image
        Image.new("RGB", (24, 24), "white").save(image)
        correction_patch = patch.object(correction_dialog.text_correction, "correct",
                                        lambda *args, **kwargs: "good text")
        correction_patch.start()
        self.addCleanup(correction_patch.stop)
        for language in ("en", "ar"):
            i18n.configure(language)
            settings = Settings(self.folder / f"msaa-{language}.json")
            word = OcrWord("wrld", 35, 1, 1, 0, 0, 10, 10)
            dialogs = [
                license_dialogs.LicenseCenterDialog(None, self.announcer, self.service),
                license_dialogs.LicenseInformationDialog(None, self.announcer, self.service),
                license_dialogs.ContactDialog(None, self.announcer),
                BatchDialog(None, self.announcer, RecognitionOptions(), None,
                            [self.folder / "one.pdf"]),
                settings_dialogs.ReadingAppearanceDialog(None, self.announcer, settings),
                settings_dialogs.AccessibilitySettingsDialog(None, self.announcer, settings),
                settings_dialogs.AppSettingsDialog(None, self.announcer, settings),
                settings_dialogs.ApiPrivacyDialog(None, self.announcer, settings),
                ReviewDialog(None, self.announcer, "hello wrld", [(word, 6)], 70.0,
                             lambda *args: None),
                correction_dialog.CorrectionDialog(
                    None, self.announcer, "hello wrld",
                    text_correction.CorrectionOptions(provider="OpenAI", model="gpt-test"),
                    "sk-test", consent=True),
            ]
            try:
                for dialog in dialogs:
                    self.assert_named(dialog, f"{type(dialog).__name__} ({language})")
            finally:
                for dialog in dialogs:
                    dialog.Destroy()

            with patch.object(update_dialog.updates, "check_for_update", lambda feed: None):
                dialog = update_dialog.UpdateDialog(None, self.announcer, "https://example.invalid/feed")
            try:
                deadline = time.monotonic() + 3
                while (dialog._busy or dialog.status_box.GetValue()
                       == i18n.tr("Checking for updates...")) and time.monotonic() < deadline:
                    wx.GetApp().Yield()
                    time.sleep(0.01)
                self.assert_named(dialog, f"UpdateDialog ({language})")
            finally:
                dialog.Destroy()

            with patch.object(ai_dialog, "extract_images", lambda *a, **k: [(1, image)]), \
                    patch.object(ai_dialog, "get_secret", lambda provider: ""):
                dialog = ai_dialog.AiDescriptionDialog(None, self.announcer, image, language)
            try:
                deadline = time.monotonic() + 3
                while not dialog._images and time.monotonic() < deadline:
                    wx.GetApp().Yield()
                    time.sleep(0.01)
                self.assert_named(dialog, f"AiDescriptionDialog ({language})")
            finally:
                dialog.Destroy()

    def test_status_area_name_and_value(self):
        frame = MainFrame(Settings(self.folder / "s.json"), self.announcer)
        frame.status.say("Hello status", speak=False)
        name, role = msaa(frame.status.control)
        self.assertEqual(name, i18n.tr("Status"))
        acc = ctypes.POINTER(Accessibility.IAccessible)()
        ctypes.oledll.oleacc.AccessibleObjectFromWindow(frame.status.control.GetHandle(), 0xFFFFFFFC,
                                                        ctypes.byref(Accessibility.IAccessible._iid_), ctypes.byref(acc))
        self.assertEqual(acc.accValue(0), "Hello status")
        frame.Destroy()


if __name__ == "__main__":
    unittest.main()
