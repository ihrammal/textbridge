"""The license windows: activation, and the "this is a Pro feature" notice.

Every control has a name a screen reader speaks, the tab order follows the reading order, focus
moves to the first control when a window opens and returns afterwards, and each message is kept in a
focusable text area as well as announced.
"""

from __future__ import annotations

import os
import urllib.parse
from typing import Optional

import wx

from .. import license_text
from ..a11y import (AccessibleDialog, Announcer, StatusBox, confirm, make_label, make_read_only_box, notify,
                    set_accessible_name, show_modal)
from ..i18n import tr
from ..licensing import SUPPORT_EMAIL, Edition, LicenseService, TrialStatus, default_service, extract_key


def copy_to_clipboard(text: str) -> bool:
    """Puts text on the clipboard. Returns False when the clipboard is busy."""
    if not wx.TheClipboard.Open():
        return False
    try:
        wx.TheClipboard.SetData(wx.TextDataObject(text))
        return True
    finally:
        wx.TheClipboard.Close()


def _button_row(dialog: wx.Dialog, *buttons: wx.Button) -> wx.BoxSizer:
    row = wx.BoxSizer(wx.HORIZONTAL)
    for button in buttons:
        row.Add(button, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 8)
    return row


def _make_button(parent: wx.Window, label: str, name: Optional[str] = None) -> wx.Button:
    button = wx.Button(parent, label=label)
    set_accessible_name(button, name or label.rstrip("."))
    return button


class ProNoticeDialog(AccessibleDialog):
    """Explains that a feature, or the whole trial, is not available, and offers the next steps."""

    def __init__(self, parent: Optional[wx.Window], message: str, announcer: Announcer,
                 service: Optional[LicenseService] = None) -> None:
        super().__init__(parent, tr("TextBridge Pro"), announcer)
        self._service = service or default_service()
        panel = wx.Panel(self)
        make_label(panel, tr("Message"))
        self.message_box = make_read_only_box(panel, tr("Message"), message, lines=5)
        make_label(panel, tr("Contact details"))
        self.contact_box = make_read_only_box(panel, tr("Contact details"), license_text.contact_details(), lines=3)
        self.status = StatusBox(panel, announcer)
        self.enter_key_button = _make_button(panel, tr("Enter license key..."))
        self.copy_contact_button = _make_button(panel, tr("Copy contact details"))
        self.send_email_button = _make_button(panel, tr("Send email..."))
        self.close_button = _make_button(panel, tr("Close"))
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetAffirmativeId(wx.ID_OK)
        self.SetEscapeId(wx.ID_CANCEL)
        self.enter_key_button.SetDefault()

        sizer = wx.BoxSizer(wx.VERTICAL)
        for control in panel.GetChildren():
            if isinstance(control, wx.StaticText):
                sizer.Add(control, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
            elif isinstance(control, wx.TextCtrl):
                sizer.Add(control, 1 if control is self.message_box else 0, wx.EXPAND | wx.ALL, 8)
        sizer.Add(_button_row(panel, self.enter_key_button, self.copy_contact_button, self.send_email_button,
                              self.close_button), 0, wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.set_first_control(self.message_box)

        self.enter_key_button.Bind(wx.EVT_BUTTON, self._on_enter_key)
        self.copy_contact_button.Bind(wx.EVT_BUTTON, self._on_copy)
        self.send_email_button.Bind(wx.EVT_BUTTON, self._on_email)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))

    def _on_enter_key(self, _event: wx.CommandEvent) -> None:
        dialog = ActivationDialog(self, self.announcer, self._service)
        if show_modal(dialog) == wx.ID_OK:
            self.EndModal(wx.ID_OK)  # the user is now licensed

    def _on_copy(self, _event: wx.CommandEvent) -> None:
        ok = copy_to_clipboard(self.contact_box.GetValue())
        self.status.say(tr("Contact details copied to the clipboard.") if ok else tr("The clipboard is busy. Try again."))

    def _on_email(self, _event: wx.CommandEvent) -> None:
        try:
            os.startfile("mailto:" + SUPPORT_EMAIL + "?subject=" + urllib.parse.quote("TextBridge Pro license"))
            self.status.say(tr("Your email program was opened."))
        except OSError:
            self.status.say(tr("Your email program could not be opened. Copy the contact details and write to the developer instead."))


class ActivationDialog(AccessibleDialog):
    """Shows the edition and the machine id, and accepts a license key."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer, service: Optional[LicenseService] = None) -> None:
        super().__init__(parent, tr("License and Activation"), announcer)
        self._service = service or default_service()
        panel = wx.Panel(self)
        intro = license_text.edition_text(self._service.refresh()) + "\n\n" + tr(
            "Paste or type the license key you received by email below. The key works on any computer. Activation works without internet, and nothing is sent anywhere.")
        make_label(panel, tr("Edition status"))
        self.edition_box = make_read_only_box(panel, tr("Edition status"), intro, lines=6)
        make_label(panel, tr("Machine ID"))
        # A multi-line read-only box, because Windows skips single-line read-only boxes when Tab is pressed.
        self.machine_id_box = make_read_only_box(panel, tr("Machine ID"), self._service.machine_id, lines=1)
        self.machine_id_box.SetFont(wx.Font(wx.FontInfo(14).FaceName("Consolas")))
        self.copy_machine_button = _make_button(panel, tr("Copy machine ID"))
        make_label(panel, tr("License key"))
        self.key_box = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.TE_WORDWRAP | wx.TE_PROCESS_ENTER)
        set_accessible_name(self.key_box, tr("License key"))
        self.key_box.SetHelpText(tr("Paste or type the license key and press Enter. You can paste the whole email; spaces, line breaks and the text around the key do not matter."))
        self.key_box.SetFont(wx.Font(wx.FontInfo(12).FaceName("Consolas")))
        self.key_box.SetMinSize(wx.Size(420, self.key_box.GetCharHeight() * 4 + 8))
        self.status = StatusBox(panel, announcer)
        self.paste_button = _make_button(panel, tr("Paste key and activate"))
        self.paste_button.SetHelpText(tr("Copy the key from your email first. This button pastes it and activates it in one step."))
        self.activate_button = _make_button(panel, tr("Activate"))
        self.remove_button = _make_button(panel, tr("Remove license from this computer")) if self._service.has_saved_license else None
        self.close_button = _make_button(panel, tr("Close"))
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        self.activate_button.SetDefault()

        sizer = wx.BoxSizer(wx.VERTICAL)
        self._layout(panel, sizer)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.set_first_control(self.edition_box)

        self.copy_machine_button.Bind(wx.EVT_BUTTON, self._on_copy_machine)
        self.paste_button.Bind(wx.EVT_BUTTON, self._on_paste_and_activate)
        self.activate_button.Bind(wx.EVT_BUTTON, self._on_activate)
        self.key_box.Bind(wx.EVT_TEXT_ENTER, self._on_activate)
        self.key_box.Bind(wx.EVT_TEXT_PASTE, self._on_paste)
        if self.remove_button is not None:
            self.remove_button.Bind(wx.EVT_BUTTON, self._on_remove)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))

    def _layout(self, panel: wx.Panel, sizer: wx.BoxSizer) -> None:
        labels = [c for c in panel.GetChildren() if isinstance(c, wx.StaticText)]
        edge = wx.LEFT | wx.RIGHT
        sizer.Add(labels[0], 0, edge | wx.TOP, 8)
        sizer.Add(self.edition_box, 1, wx.EXPAND | wx.ALL, 8)
        sizer.Add(labels[1], 0, edge, 8)
        sizer.Add(self.machine_id_box, 0, wx.EXPAND | wx.ALL, 8)
        sizer.Add(self.copy_machine_button, 0, edge, 8)
        sizer.Add(labels[2], 0, edge | wx.TOP, 8)
        sizer.Add(self.key_box, 0, wx.EXPAND | wx.ALL, 8)
        sizer.Add(self.status.control, 0, wx.EXPAND | wx.ALL, 8)
        buttons = [self.paste_button, self.activate_button] + ([self.remove_button] if self.remove_button else []) + [self.close_button]
        sizer.Add(_button_row(panel, *buttons), 0, edge, 8)

    def _on_copy_machine(self, _event: wx.CommandEvent) -> None:
        ok = copy_to_clipboard(self.machine_id_box.GetValue())
        self.status.say(tr("Machine ID copied to the clipboard.") if ok else tr("The clipboard is busy. Try again."))

    @staticmethod
    def _clipboard_text() -> Optional[str]:
        """The clipboard text, "" when it holds no text, or None when it is busy."""
        if not wx.TheClipboard.Open():
            return None
        try:
            data = wx.TextDataObject()
            return data.GetText() if wx.TheClipboard.GetData(data) else ""
        finally:
            wx.TheClipboard.Close()

    def _on_paste(self, _event: wx.CommandEvent) -> None:
        # Pasted keys often carry line breaks, spaces or a whole email; keep only the key, as one clean line.
        text = self._clipboard_text()
        if text:
            self.key_box.WriteText("".join(extract_key(text).split()))

    def _on_paste_and_activate(self, _event: Optional[wx.CommandEvent] = None) -> None:
        text = self._clipboard_text()
        if text is None:
            self._report(tr("The clipboard is busy. Try again."))
            return
        if not text.strip():
            self.status.say(tr("The clipboard is empty. Copy the license key from your email, then choose Paste key and activate again."), speak=False)
            notify(self, tr("The clipboard is empty. Copy the license key from your email, then choose Paste key and activate again."))
            self.paste_button.SetFocus()
            return
        self.key_box.ChangeValue("".join(extract_key(text).split()))
        self._on_activate(None)

    def _on_activate(self, _event: wx.CommandEvent) -> None:
        key = self.key_box.GetValue()
        if not key.strip():
            self._report(tr("Enter a license key first."))
            return
        result = self._service.activate(key)
        if result.is_valid:
            message = license_text.accepted_text(result)
            self.status.say(message, speak=False)
            notify(self, message)
            self.EndModal(wx.ID_OK)
            return
        self._report(license_text.problem_text(result))

    def _report(self, message: str) -> None:
        # A message box is announced by screen readers and moves focus; focus then returns to the key.
        self.status.say(message, speak=False)
        notify(self, message)
        self.key_box.SetFocus()

    def _on_remove(self, _event: wx.CommandEvent) -> None:
        if not confirm(self, tr("Remove the saved license from this computer? Pro features will be locked unless a trial is running.")):
            if self.remove_button is not None:
                self.remove_button.SetFocus()
            return
        self._service.deactivate()
        self.edition_box.ChangeValue(license_text.edition_text(self._service.snapshot))
        self.status.say(tr("The license was removed from this computer."))
        self.key_box.SetFocus()


def show_trial_ended(parent: Optional[wx.Window], announcer: Announcer) -> int:
    return show_modal(ProNoticeDialog(parent, license_text.trial_ended_text(), announcer))


def show_activation(parent: Optional[wx.Window], announcer: Announcer) -> int:
    return show_modal(ActivationDialog(parent, announcer))


class LicenseInformationDialog(AccessibleDialog):
    """A read-only summary of the edition, the trial, the licence and the offline limits."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer,
                 service: Optional[LicenseService] = None) -> None:
        super().__init__(parent, tr("License Information"), announcer)
        self._service = service or default_service()
        panel = wx.Panel(self)
        make_label(panel, tr("License information"))
        text = license_text.license_information_text(self._service.refresh(), self._service.machine_id)
        self.details = make_read_only_box(panel, tr("License information"), text, lines=16)
        self.copy_button = _make_button(panel, tr("Copy information"))
        self.close_button = _make_button(panel, tr("Close"))
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(panel.GetChildren()[0], 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.details, 1, wx.EXPAND | wx.ALL, 8)
        sizer.Add(_button_row(panel, self.copy_button, self.close_button), 0, wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.set_first_control(self.details)
        self.copy_button.Bind(wx.EVT_BUTTON, self._on_copy)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))

    def _on_copy(self, _event: wx.CommandEvent) -> None:
        # The information contains the licensed name and email on purpose, because the customer asked
        # to see it. The copy is local; nothing is sent anywhere.
        copy_to_clipboard(self.details.GetValue())


class ContactDialog(AccessibleDialog):
    """Shows how to reach the developer, with copy and email actions and no invented sales terms."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer) -> None:
        super().__init__(parent, tr("Buy or Contact the Developer"), announcer)
        panel = wx.Panel(self)
        make_label(panel, tr("Contact details"))
        self.contact_box = make_read_only_box(panel, tr("Contact details"), license_text.contact_details(), lines=4)
        self.status = StatusBox(panel, announcer)
        self.copy_button = _make_button(panel, tr("Copy contact details"))
        self.email_button = _make_button(panel, tr("Send email..."))
        self.close_button = _make_button(panel, tr("Close"))
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(panel.GetChildren()[0], 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.contact_box, 0, wx.EXPAND | wx.ALL, 8)
        sizer.Add(self.status.control, 0, wx.EXPAND | wx.ALL, 8)
        sizer.Add(_button_row(panel, self.copy_button, self.email_button, self.close_button), 0,
                  wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.set_first_control(self.contact_box)
        self.copy_button.Bind(wx.EVT_BUTTON, self._on_copy)
        self.email_button.Bind(wx.EVT_BUTTON, self._on_email)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))

    def _on_copy(self, _event: wx.CommandEvent) -> None:
        ok = copy_to_clipboard(self.contact_box.GetValue())
        self.status.say(tr("Contact details copied to the clipboard.") if ok else tr("The clipboard is busy. Try again."))

    def _on_email(self, _event: wx.CommandEvent) -> None:
        try:
            os.startfile("mailto:" + SUPPORT_EMAIL + "?subject=" + urllib.parse.quote("TextBridge Pro license"))
            self.status.say(tr("Your email program was opened."))
        except OSError:
            self.status.say(tr("Your email program could not be opened. Copy the contact details and write to the developer instead."))


class LicenseCenterDialog(AccessibleDialog):
    """One place for every licence action the customer needs."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer,
                 service: Optional[LicenseService] = None) -> None:
        super().__init__(parent, tr("License and Activation"), announcer)
        self._service = service or default_service()
        self.changed = False
        panel = wx.Panel(self)
        edition_label = make_label(panel, tr("Edition status"))
        self.status_box = make_read_only_box(panel, tr("Edition status"),
                                             self._status_text(), lines=6)
        machine_label = make_label(panel, tr("Machine ID"))
        self.machine_id_box = make_read_only_box(panel, tr("Machine ID"), self._service.machine_id, lines=1)
        self.machine_id_box.SetFont(wx.Font(wx.FontInfo(14).FaceName("Consolas")))
        self.status = StatusBox(panel, announcer)

        self.start_button = _make_button(panel, tr("Start Pro Trial"))
        self.activate_button = _make_button(panel, tr("Activate License..."))
        self.information_button = _make_button(panel, tr("License Information"))
        self.contact_button = _make_button(panel, tr("Buy or Contact Developer"))
        self.remove_button = _make_button(panel, tr("Remove License From This Computer"))
        self.close_button = _make_button(panel, tr("Close"))
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        self.activate_button.SetDefault()

        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(edition_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.status_box, 1, wx.EXPAND | wx.ALL, 8)
        sizer.Add(machine_label, 0, wx.LEFT | wx.RIGHT, 8)
        sizer.Add(self.machine_id_box, 0, wx.EXPAND | wx.ALL, 8)
        sizer.Add(self.status.control, 0, wx.EXPAND | wx.ALL, 8)
        rows = [
            (self.start_button, self.activate_button),
            (self.information_button, self.contact_button),
            (self.remove_button, self.close_button),
        ]
        for row in rows:
            sizer.Add(_button_row(panel, *row), 0, wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.set_first_control(self.status_box)

        self.start_button.Bind(wx.EVT_BUTTON, self._on_start_trial)
        self.activate_button.Bind(wx.EVT_BUTTON, self._on_activate)
        self.information_button.Bind(wx.EVT_BUTTON, self._on_information)
        self.contact_button.Bind(wx.EVT_BUTTON, self._on_contact)
        self.remove_button.Bind(wx.EVT_BUTTON, self._on_remove)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_OK if self.changed else wx.ID_CANCEL))
        self._refresh_buttons()

    def _status_text(self) -> str:
        snapshot = self._service.refresh()
        return license_text.edition_text(snapshot) + "\n\n" + tr(
            "Free features always work. Pro adds AI image descriptions. Batch OCR and batch export "
            "stay free. The trial starts only when you choose it and lasts 14 days.")

    def _refresh_buttons(self) -> None:
        snapshot = self._service.snapshot
        not_started = snapshot.trial.status is TrialStatus.NOT_STARTED
        self.start_button.Enable(not_started and snapshot.edition is Edition.FREE)
        self.remove_button.Enable(self._service.has_saved_license)
        if not not_started and snapshot.edition is Edition.FREE:
            self.start_button.SetLabel(tr("Start Pro Trial"))
        elif snapshot.edition is Edition.TRIAL:
            self.start_button.SetLabel(tr("Pro Trial Is Active"))

    def _refresh(self) -> None:
        self.status_box.ChangeValue(self._status_text())
        self._refresh_buttons()

    def _on_start_trial(self, _event: wx.CommandEvent) -> None:
        if not confirm(self, tr("Start the 14-day Pro trial on this computer now? The trial starts only "
                                "once and ends automatically. Free features keep working after it ends."),
                       tr("Start Pro Trial")):
            self.start_button.SetFocus()
            return
        state = self._service.start_trial()
        if state.is_active:
            self.changed = True
            self.status.say(tr("The Pro trial has started. Trial days remaining: {0}.", state.days_remaining))
            self._refresh()
        else:
            message = tr("The Pro trial could not start on this computer. Free features still work.")
            self.status.say(message, speak=False)
            notify(self, message)
        self.start_button.SetFocus()

    def _on_activate(self, _event: wx.CommandEvent) -> None:
        if show_modal(ActivationDialog(self, self.announcer, self._service)) == wx.ID_OK:
            self.changed = True
            self.status.say(license_text.edition_text(self._service.snapshot))
            self._refresh()
        self.activate_button.SetFocus()

    def _on_information(self, _event: wx.CommandEvent) -> None:
        show_modal(LicenseInformationDialog(self, self.announcer, self._service))
        self.information_button.SetFocus()

    def _on_contact(self, _event: wx.CommandEvent) -> None:
        show_modal(ContactDialog(self, self.announcer))
        self.contact_button.SetFocus()

    def _on_remove(self, _event: wx.CommandEvent) -> None:
        if not self._service.has_saved_license:
            self.status.say(tr("No license key is saved on this computer."))
            return
        if not confirm(self, tr("Remove the saved license from this computer? Pro features will be locked "
                                "unless a trial is running. You can activate the key again later.")):
            return
        self._service.deactivate()
        self.changed = True
        self.status.say(tr("The license was removed from this computer."))
        self._refresh()


def show_license_center(parent: Optional[wx.Window], announcer: Announcer) -> int:
    return show_modal(LicenseCenterDialog(parent, announcer))



def show_feature_locked(parent: Optional[wx.Window], announcer: Announcer, feature: str) -> bool:
    """The handler that pro_feature() uses. Returns True when the user activated a license."""
    return show_modal(ProNoticeDialog(parent, license_text.feature_locked_text(feature), announcer)) == wx.ID_OK
