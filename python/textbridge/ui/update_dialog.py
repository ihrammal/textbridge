"""Checking for updates with explicit consent, verified downloads and safe failure."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Optional

import wx

from ..a11y import AccessibleDialog, Announcer, StatusBox, confirm, make_label, make_read_only_box, notify, set_accessible_name
from ..i18n import tr
from ..paths import local_data_dir
from ..services import updates
from ..a11y import call_after_if_alive


class UpdateDialog(AccessibleDialog):
    """Checks, then lets the customer choose whether to download and install."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer, feed_url: str,
                 *, prefetched_info: Optional[updates.UpdateInfo] = None,
                 auto_download: bool = False) -> None:
        super().__init__(parent, tr("Check for Updates"), announcer)
        self._feed_url = feed_url
        self._info: Optional[updates.UpdateInfo] = prefetched_info
        self._download: Optional[Path] = None
        self._auto_download = auto_download
        self._busy = False
        panel = wx.Panel(self)
        status_label = make_label(panel, tr("Update status"))
        self.status_box = make_read_only_box(panel, tr("Update status"), tr("Checking for updates..."), lines=3)
        details_label = make_label(panel, tr("Version and notes"))
        self.details = make_read_only_box(panel, tr("Version and notes"), "", lines=12)
        self.progress = wx.Gauge(panel, range=100)
        set_accessible_name(self.progress, tr("Update progress"))
        self.status = StatusBox(panel, announcer)
        self.download_button = wx.Button(panel, label=tr("Update Now"))
        self.install_button = wx.Button(panel, label=tr("Run Installer"))
        self.install_button.Hide()
        self.close_button = wx.Button(panel, label=tr("Close"))
        for button in (self.download_button, self.install_button, self.close_button):
            set_accessible_name(button, button.GetLabel())
        self.download_button.Enable(False)
        self.install_button.Enable(False)
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)

        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(status_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.status_box, 0, wx.EXPAND | wx.ALL, 8)
        sizer.Add(details_label, 0, wx.LEFT | wx.RIGHT, 8)
        sizer.Add(self.details, 1, wx.EXPAND | wx.ALL, 8)
        sizer.Add(self.progress, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.status.control, 0, wx.EXPAND | wx.ALL, 8)
        row = wx.BoxSizer(wx.HORIZONTAL)
        for button in (self.download_button, self.install_button, self.close_button):
            row.Add(button, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 8)
        sizer.Add(row, 0, wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(680, 560))
        self.set_first_control(self.status_box)

        self.download_button.Bind(wx.EVT_BUTTON, self._on_download)
        self.install_button.Bind(wx.EVT_BUTTON, self._on_install)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))
        if self._info is not None:
            if self._auto_download and self._info.can_verify:
                call_after_if_alive(self, self._begin_download)
            else:
                call_after_if_alive(self, self._checked, self._info, None)
        else:
            call_after_if_alive(self, self._start_check)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.close_button.Enable(not busy)

    def _start_check(self) -> None:
        self._set_busy(True)
        self.status.say(tr("Checking for updates..."), speak=False)

        def work() -> None:
            try:
                info = updates.check_for_update(self._feed_url)
                call_after_if_alive(self, self._checked, info, None)
            except Exception as error:
                call_after_if_alive(self, self._checked, None, str(error))

        threading.Thread(target=work, name="TextBridgeUpdateCheck", daemon=True).start()

    def _checked(self, info: Optional[updates.UpdateInfo], error: Optional[str]) -> None:
        self._set_busy(False)
        self.progress.SetValue(0)
        if error:
            self.status_box.ChangeValue(error)
            self.status.say(error, speak=False)
            return
        if info is None:
            message = tr("You have the latest version of TextBridge.")
            self.status_box.ChangeValue(message)
            self.status.say(message)
            return
        self._info = info
        self.status_box.ChangeValue(tr("Version {0} is available.", info.version))
        notes = info.notes.strip()
        if not info.can_verify:
            notes += "\n\n" + tr("This update does not publish a SHA-256 fingerprint, so it cannot be "
                                  "downloaded safely. Contact the developer.")
        elif info.size > 0:
            notes += "\n\n" + tr("Download size: {0} megabytes.", round(info.size / (1024 * 1024), 1))
        self.details.ChangeValue(notes.strip())
        self.download_button.Enable(info.can_verify)
        if info.can_verify:
            self.download_button.SetFocus()
        else:
            self.status.say(tr("This update cannot be verified. It was not downloaded."), speak=False)

    def _on_download(self, _event: wx.CommandEvent) -> None:
        if self._info is None:
            return
        if not confirm(self, tr("Update TextBridge to version {0} now? TextBridge will download it, "
                                "check its SHA-256 fingerprint, install it automatically, and restart. "
                                "Your settings, files and license are kept.", self._info.version),
                       tr("Update Now")):
            return
        self._begin_download()

    def _begin_download(self) -> None:
        if self._info is None:
            return
        self._set_busy(True)
        self.download_button.Enable(False)
        self.progress.SetValue(10)
        message = tr("Downloading and installing version {0}. TextBridge will restart automatically.",
                     self._info.version)
        self.status_box.ChangeValue(message)
        self.status.say(message)
        info = self._info
        suffix = os.path.splitext(info.download_url.split("?")[0])[1] or ".exe"
        target = local_data_dir() / "updates" / f"TextBridge-{info.version}{suffix}"

        def work() -> None:
            try:
                path = updates.download_update(info, target)
                call_after_if_alive(self, self._downloaded, path, None)
            except Exception as error:
                call_after_if_alive(self, self._downloaded, None, str(error))

        threading.Thread(target=work, name="TextBridgeUpdateDownload", daemon=True).start()

    def _downloaded(self, path: Optional[Path], error: Optional[str]) -> None:
        self._set_busy(False)
        if error:
            self.progress.SetValue(0)
            self.download_button.Enable(True)
            self.status_box.ChangeValue(error)
            self.status.say(error, speak=False)
            return
        self._download = path
        self.progress.SetValue(100)
        message = tr("Update verified. Installing and restarting TextBridge now.")
        self.status_box.ChangeValue(message)
        self.status.say(message)
        self._launch_and_close()

    def _launch_and_close(self) -> None:
        if self._download is None:
            return
        log_path = self._download.parent / "update.log"
        try:
            updates.launch_installer(self._download, silent=True, relaunch=True, log_path=log_path)
            self.EndModal(wx.ID_OK)
        except Exception as error:
            self.install_button.Show()
            self.install_button.Enable(True)
            self.status_box.ChangeValue(str(error))
            notify(self, str(error))

    def _on_install(self, _event: wx.CommandEvent) -> None:
        self._launch_and_close()


def show_update_dialog(parent: Optional[wx.Window], announcer: Announcer, feed_url: str,
                       *, prefetched_info: Optional[updates.UpdateInfo] = None,
                       auto_download: bool = False) -> int:
    dialog = UpdateDialog(parent, announcer, feed_url,
                          prefetched_info=prefetched_info, auto_download=auto_download)
    try:
        return dialog.ShowModal()
    finally:
        dialog.Destroy()
