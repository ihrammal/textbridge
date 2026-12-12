"""Optional AI image descriptions, with the customer's own provider key and clear consent.

Nothing is sent anywhere until the person selects the consent check box and confirms the send.
The API key is stored only in Windows Credential Manager; it is never written to settings, logs or
exported documents. The description is shown in an editable box so it can be checked and corrected
before it is added to the recognized text, together with the page number it belongs to.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Optional

import wx

from ..a11y import (AccessibleDialog, Announcer, StatusBox, confirm, make_label, make_read_only_box, notify,
                    set_accessible_name)
from ..a11y import call_after_if_alive
from .. import messages
from ..credentials import CredentialError, delete_secret, get_secret, set_secret
from ..i18n import tr
from ..services import ai_descriptions
from ..services.ai_descriptions import AiError, ConsentRequired, DescriptionOptions
from ..services.cancellation import CancellationToken, OperationCancelled
from ..services.documents import DocumentError, extract_images

_PROVIDER_NAMES = ("Gemini", "OpenAI", "Groq")


class AiDescriptionDialog(AccessibleDialog):
    """Finds embedded images, describes one online after consent, and returns reviewable text."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer, source: Path,
                 message_language: Optional[str] = None) -> None:
        super().__init__(parent, tr("Describe Images With AI"), announcer)
        self._source = Path(source)
        self._message_language = message_language
        self._images: list[tuple[int, Path]] = []
        self._token: Optional[CancellationToken] = None
        self._thread: Optional[threading.Thread] = None
        self._busy = False
        self._confirmed = False
        self.result: Optional[tuple[int, str]] = None

        panel = wx.Panel(self)
        self.images_label = make_label(panel, tr("Images in the document"))
        self.image_list = wx.ListBox(panel, choices=[], style=wx.LB_SINGLE)
        set_accessible_name(self.image_list, tr("Images in the document"))
        self.image_list.SetHelpText(tr("Choose the image to describe. Only images that really exist "
                                       "in the document are listed."))

        self.provider_label = make_label(panel, tr("Provider and model"))
        self.provider = wx.Choice(panel, choices=[tr(name) for name in _PROVIDER_NAMES])
        set_accessible_name(self.provider, tr("Provider and model"))
        self.model_box = wx.TextCtrl(panel)
        set_accessible_name(self.model_box, tr("Model name"))
        self.provider.SetSelection(0)

        self.options_label = make_label(panel, tr("Description language and length"))
        self.language = wx.Choice(panel, choices=[tr(label) for _value, label in ai_descriptions.LANGUAGES])
        set_accessible_name(self.language, tr("Description language and length"))
        self.detail = wx.Choice(panel, choices=[tr(label) for _value, label in ai_descriptions.DETAILS])
        set_accessible_name(self.detail, tr("Description length"))
        self.detail.SetSelection(1)

        self.charts_check = wx.CheckBox(panel, label=tr("The image is a chart or graph"))
        self.educational_check = wx.CheckBox(panel, label=tr("The image is an educational illustration"))
        for check in (self.charts_check, self.educational_check):
            set_accessible_name(check, check.GetLabel())

        self.context_label = make_label(panel, tr("Extra context for the description"))
        self.context_box = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.TE_WORDWRAP)
        set_accessible_name(self.context_box, tr("Extra context for the description"))
        self.context_box.SetHelpText(tr("Optional. For example: a diagram about the water cycle. "
                                        "The description still follows only what is visible."))

        self.key_label = make_label(panel, tr("Provider API key"))
        self.key_box = wx.TextCtrl(panel, style=wx.TE_PASSWORD | wx.TE_PROCESS_ENTER)
        set_accessible_name(self.key_box, tr("Provider API key"))
        self.key_box.SetHelpText(tr("The key is stored only in Windows Credential Manager for this "
                                    "Windows user. It is never written to settings or exports."))
        self.key_note = wx.StaticText(panel, label="")
        self.save_key_button = wx.Button(panel, label=tr("Save Key Securely"))
        self.remove_key_button = wx.Button(panel, label=tr("Remove Saved Key"))
        for button in (self.save_key_button, self.remove_key_button):
            set_accessible_name(button, button.GetLabel())

        self.consent_check = wx.CheckBox(panel, label="")
        self.consent_check.SetValue(False)
        set_accessible_name(self.consent_check, tr("Consent to send the image online"))
        self.cost_note = make_read_only_box(
            panel, tr("Privacy and cost"), tr(
                "Online descriptions are optional. The selected image and the context you type are "
                "sent to the provider you choose. Your provider may charge your account for this "
                "request. Offline OCR works without AI, internet or a key. Never type confidential "
                "information in the context box."), lines=4)

        self.description_label = make_label(panel, tr("Description to review and insert"))
        self.description_box = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.TE_WORDWRAP)
        set_accessible_name(self.description_box, tr("Description to review and insert"))
        self.description_box.SetHelpText(tr("Edit the description before inserting it. TextBridge "
                                            "never adds a position or detail that is not in the description."))
        self.page_label = wx.StaticText(panel, label="")

        self.progress = wx.Gauge(panel, range=100)
        set_accessible_name(self.progress, tr("Description progress"))
        self.status = StatusBox(panel, announcer)
        self.describe_button = wx.Button(panel, label=tr("Describe Selected Image"))
        self.insert_button = wx.Button(panel, label=tr("Insert Description"))
        self.close_button = wx.Button(panel, label=tr("Close"))
        for button in (self.describe_button, self.insert_button, self.close_button):
            set_accessible_name(button, button.GetLabel())
        self.insert_button.Enable(False)
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)

        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(self.images_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.image_list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        sizer.Add(self.provider_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        provider_row = wx.BoxSizer(wx.HORIZONTAL)
        provider_row.Add(self.provider, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        provider_row.Add(self.model_box, 1, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(provider_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.options_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        option_row = wx.BoxSizer(wx.HORIZONTAL)
        option_row.Add(self.language, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        option_row.Add(self.detail, 0, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(option_row, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        flags_row = wx.BoxSizer(wx.HORIZONTAL)
        flags_row.Add(self.charts_check, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 12)
        flags_row.Add(self.educational_check, 0, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(flags_row, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.context_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.context_box, 0, wx.EXPAND | wx.ALL, 8)
        sizer.Add(self.key_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        key_row = wx.BoxSizer(wx.HORIZONTAL)
        key_row.Add(self.key_box, 1, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        key_row.Add(self.save_key_button, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        key_row.Add(self.remove_key_button, 0, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(key_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.key_note, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.consent_check, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.cost_note, 0, wx.EXPAND | wx.ALL, 8)
        sizer.Add(self.description_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.description_box, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        sizer.Add(self.page_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.progress, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.status.control, 0, wx.EXPAND | wx.ALL, 8)
        actions = wx.BoxSizer(wx.HORIZONTAL)
        for button in (self.describe_button, self.insert_button, self.close_button):
            actions.Add(button, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 8)
        sizer.Add(actions, 0, wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(760, 720))
        self.set_first_control(self.image_list)

        self.provider.Bind(wx.EVT_CHOICE, self._on_provider)
        self.image_list.Bind(wx.EVT_LISTBOX, self._on_image_changed)
        self.save_key_button.Bind(wx.EVT_BUTTON, self._on_save_key)
        self.remove_key_button.Bind(wx.EVT_BUTTON, self._on_remove_key)
        self.describe_button.Bind(wx.EVT_BUTTON, self._on_describe)
        self.insert_button.Bind(wx.EVT_BUTTON, self._on_insert)
        self.close_button.Bind(wx.EVT_BUTTON, self._on_close_button)
        self.Bind(wx.EVT_CLOSE, self._on_window_close)

        self._default_language()
        self._on_provider(None)
        call_after_if_alive(self, self._start_image_scan)

    # ------------------------------------------------------------------ setup

    def _default_language(self) -> None:
        language = messages.language(self._message_language)
        for index, (value, _label) in enumerate(ai_descriptions.LANGUAGES):
            if value == language:
                self.language.SetSelection(index)
                return
        self.language.SetSelection(0)

    def _provider_name(self) -> str:
        selection = self.provider.GetSelection()
        return _PROVIDER_NAMES[selection if selection != wx.NOT_FOUND else 0]

    def _on_provider(self, _event: Optional[wx.CommandEvent]) -> None:
        provider = self._provider_name()
        self.model_box.ChangeValue(ai_descriptions.PROVIDERS[provider]["model"])
        saved = False
        try:
            saved = bool(get_secret(provider))
        except CredentialError:
            self.key_note.SetLabel(tr("Secure key storage is not available on this computer."))
        else:
            self.key_note.SetLabel(
                tr("A key is saved for {0} in Windows Credential Manager.", provider) if saved
                else tr("No key is saved for {0} yet.", provider))
        self.consent_check.SetLabel(tr(
            "I agree to send the selected image and the context I typed to {0} for an online "
            "description.", provider))
        self.consent_check.SetValue(False)
        self._confirmed = False

    def _start_image_scan(self) -> None:
        self.status.say(tr("Looking for images in the document..."), speak=False)
        token = CancellationToken()
        self._token = token

        def work() -> None:
            try:
                images = extract_images(self._source, token)
                call_after_if_alive(self, self._images_found, images, None)
            except OperationCancelled:
                call_after_if_alive(self, self._images_found, [], "cancelled")
            except (DocumentError, OSError) as error:
                call_after_if_alive(self, self._images_found, [], str(error))
            except Exception as error:  # noqa: BLE001 - report without crashing the window
                call_after_if_alive(self, self._images_found, [], str(error))

        threading.Thread(target=work, name="TextBridgeAIImages", daemon=True).start()

    def _images_found(self, images: list[tuple[int, Path]], error: Optional[str]) -> None:
        self._token = None
        self._images = images
        labels = [tr("Page {0}: {1}", page, path.name) for page, path in images]
        self.image_list.Set(labels)
        if error == "cancelled":
            self.status.say(tr("Looking for images was stopped."), speak=False)
            return
        if error:
            self.status.say(tr("No images could be read from this document: {0}", error), speak=False)
            return
        if not images:
            self.status.say(tr("This document has no images to describe. Offline text recognition "
                               "still works."), speak=False)
            self.describe_button.Enable(False)
            return
        self.image_list.SetSelection(0)
        self.status.say(tr("{0} images were found. Choose one, then describe it.", len(images)))
        self.image_list.SetFocus()

    # ------------------------------------------------------------------ keys

    def _on_save_key(self, _event: wx.CommandEvent) -> None:
        key = self.key_box.GetValue().strip()
        if not key:
            self.status.say(tr("Type the provider API key first."))
            self.key_box.SetFocus()
            return
        try:
            set_secret(self._provider_name(), key)
        except CredentialError as error:
            message = tr("The key could not be saved securely: {0}", error)
            self.status.say(message, speak=False)
            notify(self, message)
            self.key_box.SetFocus()
            return
        self.key_box.ChangeValue("")
        self.key_note.SetLabel(tr("A key is saved for {0} in Windows Credential Manager.",
                                  self._provider_name()))
        self.status.say(tr("The key was saved in Windows Credential Manager for this Windows user."))
        self.describe_button.SetFocus()

    def _on_remove_key(self, _event: wx.CommandEvent) -> None:
        provider = self._provider_name()
        if not confirm(self, tr("Remove the saved API key for {0} from Windows Credential Manager? "
                                "You can type it again later.", provider)):
            self.remove_key_button.SetFocus()
            return
        try:
            removed = delete_secret(provider)
        except CredentialError as error:
            self.status.say(tr("The saved key could not be removed: {0}", error), speak=False)
            return
        self.key_note.SetLabel(tr("No key is saved for {0} yet.", provider))
        self.status.say(tr("The saved API key was removed.") if removed
                        else tr("No saved key was found for this provider."))
        self.remove_key_button.SetFocus()

    def _api_key(self) -> str:
        typed = self.key_box.GetValue().strip()
        if typed:
            try:
                set_secret(self._provider_name(), typed)
            except CredentialError:
                # The request can still run; the key is simply not stored. It is never logged.
                self.status.say(tr("The key could not be saved, so it will be used only for this request."))
            else:
                self.key_box.ChangeValue("")
                self.key_note.SetLabel(tr("A key is saved for {0} in Windows Credential Manager.",
                                          self._provider_name()))
            return typed
        try:
            return get_secret(self._provider_name()) or ""
        except CredentialError:
            return ""

    # ------------------------------------------------------------------ describing

    def _selected_image(self) -> Optional[tuple[int, Path]]:
        selection = self.image_list.GetSelection()
        if selection == wx.NOT_FOUND or selection >= len(self._images):
            return None
        return self._images[selection]

    def _on_image_changed(self, _event: wx.CommandEvent) -> None:
        self.insert_button.Enable(bool(self.description_box.GetValue().strip()))
        selected = self._selected_image()
        if selected is not None:
            self.page_label.SetLabel(tr("Description for page {0}", selected[0]))

    def _options(self) -> DescriptionOptions:
        language_selection = self.language.GetSelection()
        detail_selection = self.detail.GetSelection()
        language = (ai_descriptions.LANGUAGES[language_selection][0]
                    if language_selection != wx.NOT_FOUND else "en")
        detail = (ai_descriptions.DETAILS[detail_selection][0]
                  if detail_selection != wx.NOT_FOUND else "standard")
        return DescriptionOptions(
            provider=self._provider_name(),
            model=self.model_box.GetValue(),
            language=language,
            detail=detail,
            charts=self.charts_check.GetValue(),
            educational=self.educational_check.GetValue(),
            context=self.context_box.GetValue(),
        )

    def _on_describe(self, _event: wx.CommandEvent) -> None:
        if self._busy:
            return
        selected = self._selected_image()
        if selected is None:
            self.status.say(tr("Choose an image to describe first."))
            self.image_list.SetFocus()
            return
        if not self.consent_check.GetValue():
            self.status.say(tr("Select the consent check box first. Nothing was sent."))
            self.consent_check.SetFocus()
            return
        key = self._api_key()
        if not key:
            self.status.say(tr("Enter your provider API key first. It is stored only in Windows "
                               "Credential Manager."))
            self.key_box.SetFocus()
            return
        provider = self._provider_name()
        if not self._confirmed:
            if not confirm(self, tr(
                    "Send the selected image to {0} now? The image leaves this computer. Your "
                    "provider may charge your account. TextBridge sends nothing else.", provider),
                    tr("Describe Selected Image")):
                self.describe_button.SetFocus()
                return
            self._confirmed = True
        page, path = selected
        options = self._options()
        token = CancellationToken()
        self._token = token
        self._set_busy(True)
        self.progress.SetValue(10)
        self.status.say(tr("Sending the image for description..."))
        self.page_label.SetLabel(tr("Description for page {0}", page))

        def work() -> None:
            try:
                text = ai_descriptions.describe(path, options, key, consent=True, token=token)
                call_after_if_alive(self, self._finished, page, text, None)
            except OperationCancelled:
                call_after_if_alive(self, self._finished, page, None, "cancelled")
            except ConsentRequired as error:
                call_after_if_alive(self, self._finished, page, None, str(error))
            except AiError as error:
                call_after_if_alive(self, self._finished, page, None, ai_descriptions.redact(str(error), key))
            except Exception as error:  # noqa: BLE001 - never let a provider response crash the window
                call_after_if_alive(self, self._finished, page, None, ai_descriptions.redact(str(error), key))

        self._thread = threading.Thread(target=work, name="TextBridgeAIDescribe", daemon=True)
        self._thread.start()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for control in (self.image_list, self.provider, self.model_box, self.language, self.detail,
                        self.charts_check, self.educational_check, self.context_box, self.key_box,
                        self.save_key_button, self.remove_key_button, self.consent_check,
                        self.description_box, self.describe_button, self.insert_button):
            control.Enable(not busy)
        self.close_button.SetLabel(tr("Cancel Request") if busy else tr("Close"))
        if not busy:
            self.describe_button.Enable(bool(self._images))
            self.insert_button.Enable(bool(self.description_box.GetValue().strip()))

    def _finished(self, page: int, text: Optional[str], error: Optional[str]) -> None:
        self._thread = None
        self._token = None
        self._set_busy(False)
        self.progress.SetValue(0)
        if error == "cancelled":
            self.status.say(tr("The description request was cancelled. Nothing was inserted."))
            self.describe_button.SetFocus()
            return
        if error:
            self.status.say(error, speak=False)
            notify(self, error)
            self.describe_button.SetFocus()
            return
        assert text is not None
        self.description_box.ChangeValue(text)
        self.page_label.SetLabel(tr("Description for page {0}", page))
        self.insert_button.Enable(True)
        self.status.say(tr("The description is ready. Review and edit it, then choose Insert Description."))
        self.description_box.SetFocus()

    def _on_insert(self, _event: wx.CommandEvent) -> None:
        text = self.description_box.GetValue().strip()
        selected = self._selected_image()
        if not text:
            self.status.say(tr("There is no description to insert yet."))
            self.description_box.SetFocus()
            return
        if selected is None:
            self.status.say(tr("Choose the image this description belongs to."))
            self.image_list.SetFocus()
            return
        page, _path = selected
        if not confirm(self, tr("Insert this description for page {0} into the recognized text? "
                                "You can undo it with Ctrl+Z.", page)):
            self.insert_button.SetFocus()
            return
        self.result = (page, text)
        self.EndModal(wx.ID_OK)

    # ------------------------------------------------------------------ closing

    def _cancel_request(self) -> None:
        if self._token is not None:
            self._token.cancel()
        self.status.say(tr("Cancelling the request..."))

    def _on_close_button(self, _event: wx.CommandEvent) -> None:
        if self._busy:
            self._cancel_request()
            return
        self.EndModal(wx.ID_CANCEL)

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        if self._busy and not confirm(self, tr("A description request is running. Cancel it and close?")):
            event.Veto()
            return
        self._cancel_request()
        event.Skip()

    def _on_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE and self._busy:
            self._cancel_request()
            return
        super()._on_key(event)


def show_ai_description(parent: Optional[wx.Window], announcer: Announcer, source: Path,
                        message_language: Optional[str] = None) -> Optional[tuple[int, str]]:
    dialog = AiDescriptionDialog(parent, announcer, source, message_language)
    try:
        if dialog.ShowModal() == wx.ID_OK:
            return dialog.result
        return None
    finally:
        dialog.Destroy()
