"""Review-before-apply window for optional online correction.

The request runs in the background, so the window never freezes. The answer is shown in a read-only
box next to the original; the customer applies it or cancels. Applying is done by the main window as
one undoable edit, so the exact original can be restored with Ctrl+Z.
"""

from __future__ import annotations

import threading
from typing import Optional

import wx

from ..a11y import (AccessibleDialog, Announcer, StatusBox, make_label, make_read_only_box,
                    set_accessible_name)
from ..a11y import call_after_if_alive
from ..i18n import tr
from ..services import text_correction
from ..services.cancellation import CancellationToken


class CorrectionDialog(AccessibleDialog):
    """Sends the selected text, then shows the corrected text for review."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer, text: str,
                 options: text_correction.CorrectionOptions, api_key: str,
                 token: Optional[CancellationToken] = None, consent: bool = False) -> None:
        super().__init__(parent, tr("Review corrected text"), announcer)
        self._text = text
        self._options = options
        self._api_key = api_key
        self._token = token or CancellationToken()
        self._consent = consent
        self._busy = False
        self._alive = True
        self.result: Optional[str] = None
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)

        intro = wx.StaticText(panel, label=tr(
            "The selected text ({0} characters) is sent to {1} using your own account. "
            "Quotas or charges from that provider may apply. Review the answer before applying it.",
            len(text), options.provider))
        intro.Wrap(560)
        sizer.Add(intro, 0, wx.ALL, 8)

        status_label = make_label(panel, tr("Corrected text status"))
        self.status_box = make_read_only_box(panel, tr("Corrected text status"),
                                             tr("Sending the selected text for correction..."), lines=2)
        sizer.Add(status_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.status_box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        original_label = make_label(panel, tr("Text you selected"))
        self.original = make_read_only_box(panel, tr("Text you selected"), text, lines=7)
        sizer.Add(original_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.original, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        corrected_label = make_label(panel, tr("Proposed correction"))
        self.corrected = make_read_only_box(panel, tr("Proposed correction"), "", lines=7)
        sizer.Add(corrected_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.corrected, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        self.progress = wx.Gauge(panel, range=100)
        set_accessible_name(self.progress, tr("Correction progress"))
        self.progress.SetValue(10)
        sizer.Add(self.progress, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)

        self.status = StatusBox(panel, announcer)
        sizer.Add(self.status.control, 0, wx.EXPAND | wx.ALL, 8)

        self.apply_button = wx.Button(panel, label=tr("Apply Correction"))
        self.cancel_button = wx.Button(panel, label=tr("Cancel"))
        for button in (self.apply_button, self.cancel_button):
            set_accessible_name(button, button.GetLabel())
        self.apply_button.Enable(False)
        self.cancel_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        row = wx.BoxSizer(wx.HORIZONTAL)
        for button in (self.apply_button, self.cancel_button):
            row.Add(button, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 8)
        sizer.Add(row, 0, wx.LEFT | wx.RIGHT, 8)

        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(700, 640))
        self.set_first_control(self.original)

        self.apply_button.Bind(wx.EVT_BUTTON, self._on_apply)
        self.cancel_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))
        self.Bind(wx.EVT_WINDOW_DESTROY, self._on_destroy, self)
        call_after_if_alive(self, self._start)

    def _on_destroy(self, event: wx.WindowDestroyEvent) -> None:
        self._alive = False
        self._token.cancel()
        event.Skip()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.cancel_button.SetLabel(tr("Stop Request") if busy else tr("Cancel"))
        set_accessible_name(self.cancel_button, self.cancel_button.GetLabel())

    def _start(self) -> None:
        if not self._alive:
            return
        self._set_busy(True)
        self.status.say(tr("Sending the selected text for correction..."), speak=False)
        text, options, key, token, consent = (
            self._text, self._options, self._api_key, self._token, self._consent)

        def work() -> None:
            try:
                result = text_correction.correct(text, options, key, consent, token=token)
            except Exception as error:  # noqa: BLE001 - report safely, keep local text
                call_after_if_alive(self, self._finished, None, str(error))
            else:
                call_after_if_alive(self, self._finished, result, None)

        threading.Thread(target=work, name="TextBridgeCorrection", daemon=True).start()

    def _finished(self, result: Optional[str], error: Optional[str]) -> None:
        if not self._alive:
            return
        self._set_busy(False)
        if error:
            self.progress.SetValue(0)
            self.status_box.ChangeValue(error)
            self.status.say(error, speak=False)
            self.cancel_button.SetFocus()
            return
        self.result = result
        self.progress.SetValue(100)
        self.corrected.ChangeValue(result or "")
        message = tr("The proposed correction is ready to review. Choose Apply Correction to replace "
                     "only the text you selected, or Cancel to keep your text unchanged.")
        self.status_box.ChangeValue(message)
        self.status.say(message)
        self.apply_button.Enable(True)
        self.apply_button.SetFocus()

    def _on_apply(self, _event: wx.CommandEvent) -> None:
        if self.result is None:
            return
        self.EndModal(wx.ID_OK)

    def EndModal(self, result: int) -> int:  # noqa: N802 - wxPython naming
        self._token.cancel()
        return super().EndModal(result)


def show_correction(parent: Optional[wx.Window], announcer: Announcer, text: str,
                    options: text_correction.CorrectionOptions, api_key: str,
                    token: Optional[CancellationToken] = None,
                    consent: bool = False) -> Optional[str]:
    """Shows the review window. Returns the accepted text, or None when nothing was applied."""
    dialog = CorrectionDialog(parent, announcer, text, options, api_key, token, consent)
    try:
        if dialog.ShowModal() != wx.ID_OK:
            return None
        return dialog.result
    finally:
        dialog.Destroy()
