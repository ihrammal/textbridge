"""Settings windows: reading appearance, accessibility, app settings and online privacy.

Every control has a name a screen reader speaks. The tab order follows the reading order, focus
moves to the first control when a window opens and returns afterwards, and saving writes the same
settings.json keys as the published version.
"""

from __future__ import annotations

from typing import Optional

import wx

from ..a11y import (AccessibleDialog, Announcer, StatusBox, confirm, make_label, make_read_only_box, notify,
                    set_accessible_name)
from ..appearance import CONTRASTS, FONT_FAMILIES, apply_document_appearance, contrast_index
from ..credentials import CredentialError, delete_secret, get_secret, set_secret
from ..i18n import tr
from ..settings import PROGRESS_INTERVALS, Settings

LANGUAGE_CHOICES = (("auto", "Follow Windows"), ("en", "English"), ("ar", "Arabic"), ("fr", "French"))
DOCUMENT_LANGUAGES = (
    ("ara", "Arabic"),
    ("eng", "English"),
    ("fra", "French"),
    ("ara+eng", "Arabic + English"),
    ("ara+fra", "Arabic + French"),
    ("eng+fra", "English + French"),
    ("ara+eng+fra", "Arabic + English + French"),
)
ENGINES = (("auto", "Automatic (recommended)"), ("paddle", "PaddleOCR"), ("windows", "Windows OCR"))
MODES = (("accurate", "Accurate"), ("fast", "Fast"))
PROVIDERS = (("None", "None"), ("OpenAI", "OpenAI"), ("Gemini", "Gemini"), ("Groq", "Groq"))
PROGRESS_CHOICES = (
    (0, "Every completed page"),
    (5, "Every 5 seconds"),
    (10, "Every 10 seconds"),
    (15, "Every 15 seconds"),
    (30, "Every 30 seconds"),
    (60, "Every 60 seconds"),
)
PREVIEW_TEXT = "TextBridge reads Arabic, English and French documents aloud."


def _make_button(parent: wx.Window, label: str) -> wx.Button:
    button = wx.Button(parent, label=label)
    set_accessible_name(button, label.rstrip("."))
    return button


def _button_row(dialog: wx.Dialog, *buttons: wx.Button) -> wx.BoxSizer:
    row = wx.BoxSizer(wx.HORIZONTAL)
    for button in buttons:
        row.Add(button, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 8)
    return row


def _make_choice(parent: wx.Window, name: str, choices: tuple[tuple[object, str], ...],
                 current: object) -> wx.Choice:
    control = wx.Choice(parent, choices=[tr(label) for _value, label in choices])
    set_accessible_name(control, name)
    for index, (value, _label) in enumerate(choices):
        if value == current:
            control.SetSelection(index)
            break
    if control.GetSelection() < 0:
        control.SetSelection(0)
    return control


def _selected(control: wx.Choice, choices: tuple[tuple[object, str], ...]) -> object:
    index = control.GetSelection()
    return choices[index][0] if 0 <= index < len(choices) else choices[0][0]


def _add_field(sizer: wx.BoxSizer, parent: wx.Window, label: str, control: wx.Window) -> None:
    sizer.Add(make_label(parent, label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
    sizer.Add(control, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)


def _add_check(sizer: wx.BoxSizer, parent: wx.Window, label: str) -> wx.CheckBox:
    check = wx.CheckBox(parent, label=label)
    set_accessible_name(check, label)
    sizer.Add(check, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
    return check


def _finish_dialog(dialog: AccessibleDialog, panel: wx.Panel, sizer: wx.BoxSizer,
                   status: StatusBox, *buttons: wx.Button) -> None:
    sizer.Add(status.control, 0, wx.EXPAND | wx.ALL, 8)
    sizer.Add(_button_row(dialog, *buttons), 0, wx.LEFT | wx.RIGHT, 8)
    panel.SetSizer(sizer)
    outer = wx.BoxSizer(wx.VERTICAL)
    outer.Add(panel, 1, wx.EXPAND)
    dialog.SetSizerAndFit(outer)
    dialog.SetMinSize(wx.Size(560, 420))


class ReadingAppearanceDialog(AccessibleDialog):
    """Document font, document and interface size, bold text and colour contrast."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer, settings: Settings) -> None:
        super().__init__(parent, tr("Reading appearance"), announcer)
        self.settings = settings
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)

        families = list(FONT_FAMILIES)
        current_family = str(settings.get("DocumentFontFamily"))
        if current_family and current_family not in families:
            families.insert(0, current_family)
        self.family = wx.Choice(panel, choices=families)
        set_accessible_name(self.family, tr("Document font"))
        self.family.SetStringSelection(current_family)

        self.document_size = wx.SpinCtrl(panel, min=10, max=72, initial=int(settings.get("DocumentFontSize")))
        set_accessible_name(self.document_size, tr("Document font size (points)"))
        self.interface_size = wx.SpinCtrl(panel, min=12, max=32, initial=int(settings.get("InterfaceFontSize")))
        set_accessible_name(self.interface_size, tr("Interface text size"))

        self.contrast = _make_choice(panel, tr("Colour contrast"), CONTRASTS,
                                     settings.get("ReadingColors"))
        note = wx.StaticText(panel, label=tr("Windows high contrast takes priority over custom colours."))
        note.Wrap(500)

        preview_label = make_label(panel, tr("Reading appearance preview"))
        self.preview = make_read_only_box(panel, tr("Reading appearance preview"), tr(PREVIEW_TEXT), lines=5)

        _add_field(sizer, panel, tr("Document font"), self.family)
        _add_field(sizer, panel, tr("Document font size (points)"), self.document_size)
        _add_field(sizer, panel, tr("Interface text size"), self.interface_size)
        self.bold = _add_check(sizer, panel, tr("Bold document text"))
        self.bold.SetValue(bool(settings.get("DocumentBold")))
        _add_field(sizer, panel, tr("Colour contrast"), self.contrast)
        sizer.Add(note, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(preview_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.preview, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        self.status = StatusBox(panel, announcer)
        self.save_button = _make_button(panel, tr("Save"))
        self.cancel_button = _make_button(panel, tr("Cancel"))
        self.cancel_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        self.save_button.SetDefault()
        _finish_dialog(self, panel, sizer, self.status, self.save_button, self.cancel_button)
        self.set_first_control(self.family)

        self.family.Bind(wx.EVT_CHOICE, self._on_preview)
        self.document_size.Bind(wx.EVT_SPINCTRL, self._on_preview)
        self.interface_size.Bind(wx.EVT_SPINCTRL, self._on_preview)
        self.bold.Bind(wx.EVT_CHECKBOX, self._on_preview)
        self.contrast.Bind(wx.EVT_CHOICE, self._on_preview)
        self.save_button.Bind(wx.EVT_BUTTON, self._on_save)
        self.cancel_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))
        self._on_preview(None)

    def _on_preview(self, _event: Optional[wx.CommandEvent]) -> None:
        contrast = CONTRASTS[self.contrast.GetSelection()][0]
        apply_document_appearance(self.preview, self.family.GetStringSelection(),
                                  self.document_size.GetValue(), self.bold.GetValue(), contrast)

    def _on_save(self, _event: wx.CommandEvent) -> None:
        self.settings.set("DocumentFontFamily", self.family.GetStringSelection())
        self.settings.set("DocumentFontSize", float(self.document_size.GetValue()))
        self.settings.set("InterfaceFontSize", float(self.interface_size.GetValue()))
        self.settings.set("DocumentBold", self.bold.GetValue())
        self.settings.set("ReadingColors", CONTRASTS[self.contrast.GetSelection()][0])
        if not self.settings.save():
            message = tr("The settings could not be saved. Check that your Windows profile is writable, then try again.")
            self.status.say(message, speak=False)
            notify(self, message)
            return
        self.EndModal(wx.ID_OK)


class AccessibilitySettingsDialog(AccessibleDialog):
    """Screen-reader, low-vision, sound and message options in three sections."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer, settings: Settings) -> None:
        super().__init__(parent, tr("Accessibility settings"), announcer)
        self.settings = settings
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)
        intro = wx.StaticText(panel, label=tr(
            "Screen-reader and low-vision options are together here. Choose a section below or use Tab to move through its controls."))
        intro.Wrap(540)
        sizer.Add(intro, 0, wx.ALL, 8)

        self.notebook = wx.Notebook(panel)
        set_accessible_name(self.notebook, tr("Settings categories"))
        self._build_screen_reader_page()
        self._build_vision_page()
        self._build_messages_page()
        sizer.Add(self.notebook, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        self.status = StatusBox(panel, announcer)
        self.save_button = _make_button(panel, tr("Save"))
        self.cancel_button = _make_button(panel, tr("Cancel"))
        self.cancel_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        self.save_button.SetDefault()
        _finish_dialog(self, panel, sizer, self.status, self.save_button, self.cancel_button)
        self.set_first_control(self.notebook)

        self.save_button.Bind(wx.EVT_BUTTON, self._on_save)
        self.cancel_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))

    def _page(self, title: str) -> tuple[wx.Panel, wx.BoxSizer]:
        page = wx.Panel(self.notebook)
        page_sizer = wx.BoxSizer(wx.VERTICAL)
        page.SetSizer(page_sizer)
        self.notebook.AddPage(page, title)
        return page, page_sizer

    def _build_screen_reader_page(self) -> None:
        page, sizer = self._page(tr("Screen reader and keyboard"))
        fixed = wx.StaticText(page, label=tr("Screen reader support is always enabled"))
        fixed.Wrap(480)
        sizer.Add(fixed, 0, wx.ALL, 8)
        self.announce_progress = _add_check(sizer, page, tr("Announce OCR progress"))
        self.announce_progress.SetValue(bool(self.settings.get("AnnounceOcrProgress")))
        self.progress_choice = _make_choice(page, tr("Progress announcement frequency"), PROGRESS_CHOICES,
                                            int(self.settings.get("ProgressAnnouncementSeconds")))
        _add_field(sizer, page, tr("Progress announcement frequency"), self.progress_choice)
        self.follow_pages = _add_check(sizer, page, tr("Move reading position to each newly recognized page"))
        self.follow_pages.SetValue(bool(self.settings.get("FollowRecognizedPages")))
        hint = wx.StaticText(page, label=tr(
            "Leave this off to keep your reading position. Press F7 to go to the latest completed page whenever you want."))
        hint.Wrap(480)
        sizer.Add(hint, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)

    def _build_vision_page(self) -> None:
        page, sizer = self._page(tr("Low vision and reading appearance"))
        self.document_size = wx.SpinCtrl(page, min=10, max=72, initial=int(self.settings.get("DocumentFontSize")))
        set_accessible_name(self.document_size, tr("Document font size (points)"))
        self.interface_size = wx.SpinCtrl(page, min=12, max=32,
                                          initial=int(self.settings.get("InterfaceFontSize")))
        set_accessible_name(self.interface_size, tr("Interface text size"))
        self.contrast = _make_choice(page, tr("Colour contrast"), CONTRASTS,
                                     self.settings.get("ReadingColors"))
        _add_field(sizer, page, tr("Document font size (points)"), self.document_size)
        _add_field(sizer, page, tr("Interface text size"), self.interface_size)
        self.bold = _add_check(sizer, page, tr("Bold document text"))
        self.bold.SetValue(bool(self.settings.get("DocumentBold")))
        _add_field(sizer, page, tr("Colour contrast"), self.contrast)
        self.follow_contrast = _add_check(sizer, page, tr("Follow Windows high contrast"))
        self.follow_contrast.SetValue(bool(self.settings.get("FollowWindowsHighContrast")))
        note = wx.StaticText(page, label=tr("Windows high contrast takes priority over custom colours."))
        note.Wrap(480)
        sizer.Add(note, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        note2 = wx.StaticText(page, label=tr("Choose a document size from 10 to 72 and an interface size from 12 to 32."))
        note2.Wrap(480)
        sizer.Add(note2, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)

    def _build_messages_page(self) -> None:
        page, sizer = self._page(tr("Sounds and messages"))
        self.startup_sound = _add_check(sizer, page, tr("Play startup sound"))
        self.startup_sound.SetValue(bool(self.settings.get("PlayStartupSound")))
        self.exit_sound = _add_check(sizer, page, tr("Play exit sound"))
        self.exit_sound.SetValue(bool(self.settings.get("PlayExitSound")))
        self.welcome = _add_check(sizer, page, tr("Show welcome message"))
        self.welcome.SetValue(bool(self.settings.get("ShowWelcomeMessage")))
        self.message_language = _make_choice(page, tr("Welcome, goodbye and recognition message language"),
                                             LANGUAGE_CHOICES, self.settings.get("MessageLanguage"))
        _add_field(sizer, page, tr("Welcome, goodbye and recognition message language"),
                   self.message_language)
        note = wx.StaticText(page, label=tr(
            "Turn off sounds if they interrupt your screen reader. Message language is separate from the interface and document languages."))
        note.Wrap(480)
        sizer.Add(note, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)

    def _on_save(self, _event: wx.CommandEvent) -> None:
        self.settings.set("AnnounceOcrProgress", self.announce_progress.GetValue())
        self.settings.set("ProgressAnnouncementSeconds",
                          _selected(self.progress_choice, PROGRESS_CHOICES))
        self.settings.set("FollowRecognizedPages", self.follow_pages.GetValue())
        self.settings.set("DocumentFontSize", float(self.document_size.GetValue()))
        self.settings.set("InterfaceFontSize", float(self.interface_size.GetValue()))
        self.settings.set("DocumentBold", self.bold.GetValue())
        self.settings.set("ReadingColors", CONTRASTS[self.contrast.GetSelection()][0])
        self.settings.set("FollowWindowsHighContrast", self.follow_contrast.GetValue())
        self.settings.set("PlayStartupSound", self.startup_sound.GetValue())
        self.settings.set("PlayExitSound", self.exit_sound.GetValue())
        self.settings.set("ShowWelcomeMessage", self.welcome.GetValue())
        self.settings.set("MessageLanguage", _selected(self.message_language, LANGUAGE_CHOICES))
        if not self.settings.save():
            message = tr("The settings could not be saved. Check that your Windows profile is writable, then try again.")
            self.status.say(message, speak=False)
            notify(self, message)
            return
        self.EndModal(wx.ID_OK)


class AppSettingsDialog(AccessibleDialog):
    """General, OCR and update settings. Recognition itself is ported in a later stage."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer, settings: Settings) -> None:
        super().__init__(parent, tr("App settings"), announcer)
        self.settings = settings
        self.language_changed = False
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)
        self.notebook = wx.Notebook(panel)
        set_accessible_name(self.notebook, tr("Settings categories"))
        self._build_general_page()
        self._build_ocr_page()
        self._build_updates_page()
        sizer.Add(self.notebook, 1, wx.EXPAND | wx.ALL, 8)

        self.status = StatusBox(panel, announcer)
        self.save_button = _make_button(panel, tr("Save"))
        self.cancel_button = _make_button(panel, tr("Cancel"))
        self.cancel_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        self.save_button.SetDefault()
        _finish_dialog(self, panel, sizer, self.status, self.save_button, self.cancel_button)
        self.set_first_control(self.notebook)

        self.save_button.Bind(wx.EVT_BUTTON, self._on_save)
        self.cancel_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))

    def _page(self, title: str) -> tuple[wx.Panel, wx.BoxSizer]:
        page = wx.Panel(self.notebook)
        page_sizer = wx.BoxSizer(wx.VERTICAL)
        page.SetSizer(page_sizer)
        self.notebook.AddPage(page, title)
        return page, page_sizer

    def _build_general_page(self) -> None:
        page, sizer = self._page(tr("General"))
        self.interface_language = _make_choice(page, tr("Interface language"), LANGUAGE_CHOICES,
                                               self.settings.get("InterfaceLanguage"))
        _add_field(sizer, page, tr("Interface language"), self.interface_language)
        note = wx.StaticText(page, label=tr("Language changes apply as soon as you save."))
        note.Wrap(480)
        sizer.Add(note, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)

    def _build_ocr_page(self) -> None:
        page, sizer = self._page(tr("OCR"))
        self.document_language = _make_choice(page, tr("Default OCR language profile"), DOCUMENT_LANGUAGES,
                                               self.settings.get("OcrLanguages"))
        self.engine = _make_choice(page, tr("Recognition engine"), ENGINES, self.settings.get("OcrEngine"))
        self.mode = _make_choice(page, tr("Recognition mode"), MODES, self.settings.get("OcrMode"))
        _add_field(sizer, page, tr("Default OCR language profile"), self.document_language)
        _add_field(sizer, page, tr("Recognition engine"), self.engine)
        _add_field(sizer, page, tr("Recognition mode"), self.mode)
        self.prefer_pdf_text = _add_check(sizer, page, tr("Use existing PDF text when available"))
        self.prefer_pdf_text.SetValue(bool(self.settings.get("PreferDigitalPdfText")))
        self.offline_only = _add_check(sizer, page, tr("Offline only mode (recommended)"))
        self.offline_only.SetValue(bool(self.settings.get("OfflineOnlyMode")))
        note = wx.StaticText(page, label=tr(
            "These choices are used the next time you recognize a document or image."))
        note.Wrap(480)
        sizer.Add(note, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)

    def _build_updates_page(self) -> None:
        page, sizer = self._page(tr("Updates"))
        self.check_updates = _add_check(sizer, page, tr("Check for updates when TextBridge starts"))
        self.check_updates.SetValue(bool(self.settings.get("CheckUpdatesOnStartup")))
        self.feed = wx.TextCtrl(page, value=str(self.settings.get("UpdateFeedUrl")))
        set_accessible_name(self.feed, tr("Update feed address (HTTPS)"))
        _add_field(sizer, page, tr("Update feed address (HTTPS)"), self.feed)
        note = wx.StaticText(page, label=tr(
            "TextBridge only reads the latest version number from this secure address. Nothing is downloaded or installed until you choose to."))
        note.Wrap(480)
        sizer.Add(note, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)

    def _on_save(self, _event: wx.CommandEvent) -> None:
        feed = self.feed.GetValue().strip()
        if feed and not feed.lower().startswith("https://"):
            message = tr("The update feed must use HTTPS.")
            self.status.say(message, speak=False)
            notify(self, message)
            self.feed.SetFocus()
            return
        language = str(_selected(self.interface_language, LANGUAGE_CHOICES))
        self.language_changed = language != str(self.settings.get("InterfaceLanguage"))
        self.settings.set("InterfaceLanguage", language)
        self.settings.set("OcrLanguages", _selected(self.document_language, DOCUMENT_LANGUAGES))
        self.settings.set("OcrEngine", _selected(self.engine, ENGINES))
        self.settings.set("OcrMode", _selected(self.mode, MODES))
        self.settings.set("PreferDigitalPdfText", self.prefer_pdf_text.GetValue())
        self.settings.set("OfflineOnlyMode", self.offline_only.GetValue())
        self.settings.set("CheckUpdatesOnStartup", self.check_updates.GetValue())
        self.settings.set("UpdateFeedUrl", feed or "https://api.github.com/repos/ihrammal/textbridge/releases/latest")
        if not self.settings.save():
            message = tr("The settings could not be saved. Check that your Windows profile is writable, then try again.")
            self.status.say(message, speak=False)
            notify(self, message)
            return
        self.EndModal(wx.ID_OK)


class ApiPrivacyDialog(AccessibleDialog):
    """Offline-only and document-sharing choices. Keys and online calls are a later stage."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer, settings: Settings) -> None:
        super().__init__(parent, tr("Online Correction and Privacy Settings"), announcer)
        self.settings = settings
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)
        intro = wx.StaticText(panel, label=tr(
            "Arabic, English and French OCR works offline, free of charge, without an account or API key. Optional online correction uses your own provider key. Free-tier quotas or paid charges may apply. Failures keep your local OCR text."))
        intro.Wrap(540)
        sizer.Add(intro, 0, wx.ALL, 8)
        self.offline_only = _add_check(sizer, panel, tr("Offline only mode (recommended)"))
        self.offline_only.SetValue(bool(settings.get("OfflineOnlyMode")))
        self.allow_text = _add_check(sizer, panel, tr(
            "Allow document text to be sent to the selected API provider after confirmation"))
        self.allow_text.SetValue(bool(settings.get("AllowApiDocumentContent")))
        self.allow_correction = _add_check(sizer, panel, tr(
            "Allow the selected text to be sent for online correction after confirmation"))
        self.allow_correction.SetValue(bool(settings.get("AllowApiOcrCorrection")))
        self.provider = _make_choice(panel, tr("API provider"), PROVIDERS, settings.get("ApiProvider"))
        _add_field(sizer, panel, tr("API provider"), self.provider)
        key_label = make_label(panel, tr("API key for the selected provider"))
        self.key_box = wx.TextCtrl(panel, style=wx.TE_PASSWORD)
        set_accessible_name(self.key_box, tr("API key for the selected provider"))
        self.key_box.SetHint(tr("Keys are stored in Windows Credential Manager, never in settings."))
        sizer.Add(key_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.key_box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self.key_note = wx.StaticText(panel, label=tr(
            "A saved key is never shown. Type a new key to replace it, or leave the box empty to keep "
            "the current key."))
        self.key_note.Wrap(540)
        sizer.Add(self.key_note, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.save_key_button = _make_button(panel, tr("Save Key"))
        self.remove_key_button = _make_button(panel, tr("Remove Key"))
        sizer.Add(_button_row(self, self.save_key_button, self.remove_key_button), 0,
                  wx.LEFT | wx.RIGHT, 8)
        self.status = StatusBox(panel, announcer)
        self.save_button = _make_button(panel, tr("Save"))
        self.cancel_button = _make_button(panel, tr("Cancel"))
        self.cancel_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        self.save_button.SetDefault()
        _finish_dialog(self, panel, sizer, self.status, self.save_button, self.cancel_button)
        self.set_first_control(self.offline_only)
        self.save_button.Bind(wx.EVT_BUTTON, self._on_save)
        self.cancel_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))
        self.save_key_button.Bind(wx.EVT_BUTTON, self._on_save_key)
        self.remove_key_button.Bind(wx.EVT_BUTTON, self._on_remove_key)

    def _chosen_provider(self) -> str:
        return str(_selected(self.provider, PROVIDERS))

    def _on_save_key(self, _event: wx.CommandEvent) -> None:
        provider = self._chosen_provider()
        if provider == "None":
            message = tr("Choose OpenAI, Gemini or Groq before saving a key.")
            self.status.say(message, speak=False)
            notify(self, message)
            return
        value = self.key_box.GetValue().strip()
        if not value:
            message = tr("Type the API key before choosing Save Key.")
            self.status.say(message, speak=False)
            notify(self, message)
            return
        try:
            set_secret(provider, value)
        except CredentialError as error:
            self.status.say(str(error), speak=False)
            notify(self, str(error))
            return
        self.key_box.ChangeValue("")
        message = tr("The key for {0} was saved in Windows Credential Manager.", provider)
        self.status.say(message)
        notify(self, message)

    def _on_remove_key(self, _event: wx.CommandEvent) -> None:
        provider = self._chosen_provider()
        if provider == "None":
            message = tr("Choose the provider whose key you want to remove.")
            self.status.say(message, speak=False)
            notify(self, message)
            return
        if not confirm(self, tr("Remove the saved {0} key from Windows Credential Manager? "
                                "Offline OCR keeps working without any key.", provider),
                       tr("Remove Key")):
            return
        try:
            removed = delete_secret(provider)
        except CredentialError as error:
            self.status.say(str(error), speak=False)
            notify(self, str(error))
            return
        message = (tr("The saved {0} key was removed.", provider) if removed
                   else tr("No saved {0} key was found.", provider))
        self.status.say(message)
        notify(self, message)

    def _on_save(self, _event: wx.CommandEvent) -> None:
        self.settings.set("OfflineOnlyMode", self.offline_only.GetValue())
        self.settings.set("AllowApiDocumentContent", self.allow_text.GetValue())
        self.settings.set("AllowApiOcrCorrection", self.allow_correction.GetValue())
        self.settings.set("ApiProvider", self._chosen_provider())
        if not self.settings.save():
            message = tr("The settings could not be saved. Check that your Windows profile is writable, then try again.")
            self.status.say(message, speak=False)
            notify(self, message)
            return
        self.EndModal(wx.ID_OK)
