"""Runtime diagnostics: what this Python build can see, without documents, keys or logs."""

from __future__ import annotations

import platform
from typing import Optional

import wx

from .. import __version__, license_text
from ..a11y import AccessibleDialog, Announcer, StatusBox, make_label, make_read_only_box, set_accessible_name
from ..i18n import tr
from ..licensing import default_service
from ..paths import app_data_dir, help_dir, paddle_installed, temp_dir
from ..settings import Settings


def build_diagnostics(settings: Settings) -> str:
    """A short report that is safe to share. It never includes document text, API keys or logs."""
    try:
        # The state only: diagnostics are copied and shared, so no customer name or email.
        edition = license_text.edition_state_text(default_service().snapshot)
    except Exception:
        edition = tr("License status is unavailable.")
    lines = [
        "TextBridge " + __version__,
        tr("Python version: {0}", platform.python_version()),
        tr("wxPython version: {0}", wx.version()),
        tr("Windows version: {0}", platform.platform()),
        "",
        tr("Settings file: {0}", settings.path if settings.path else app_data_dir() / "settings.json"),
        tr("Help folder: {0}", help_dir()),
        tr("Temporary folder: {0}", temp_dir()),
        tr("PaddleOCR runtime: {0}", tr("Available") if paddle_installed() else tr("Not found")),
        "",
        tr("License status"),
        edition,
        "",
        tr("This report contains no document text, API keys or logs."),
    ]
    return "\n".join(lines)


def copy_to_clipboard(text: str) -> bool:
    if not wx.TheClipboard.Open():
        return False
    try:
        wx.TheClipboard.SetData(wx.TextDataObject(text))
        return True
    finally:
        wx.TheClipboard.Close()


class DiagnosticsDialog(AccessibleDialog):
    def __init__(self, parent: Optional[wx.Window], announcer: Announcer, settings: Settings) -> None:
        super().__init__(parent, tr("Runtime Diagnostics"), announcer)
        panel = wx.Panel(self)
        self.report_label = make_label(panel, tr("Diagnostics report"))
        self.details = make_read_only_box(panel, tr("Diagnostics report"), build_diagnostics(settings), lines=13,
                                          monospace=True)
        self.status = StatusBox(panel, announcer)
        self.copy_button = wx.Button(panel, label=tr("Copy details"))
        set_accessible_name(self.copy_button, tr("Copy details"))
        self.close_button = wx.Button(panel, id=wx.ID_CANCEL, label=tr("Close"))
        set_accessible_name(self.close_button, tr("Close"))
        self.close_button.SetDefault()
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(self.copy_button, 0, wx.RIGHT, 8)
        row.Add(self.close_button, 0)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(self.report_label, 0, wx.ALL, 8)
        sizer.Add(self.details, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        sizer.Add(self.status.control, 0, wx.EXPAND | wx.ALL, 8)
        sizer.Add(row, 0, wx.ALL | wx.ALIGN_RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(620, 480))
        self.set_first_control(self.details)
        self.copy_button.Bind(wx.EVT_BUTTON, self._on_copy)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))

    def _on_copy(self, _event: wx.CommandEvent) -> None:
        message = (tr("Diagnostics copied to the clipboard.") if copy_to_clipboard(self.details.GetValue())
                   else tr("The clipboard is busy. Try again."))
        self.status.say(message)
