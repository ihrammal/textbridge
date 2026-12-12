"""Accessible batch recognition and export for many files or a whole folder.

The batch runs in a background thread, reports progress for each file, can be paused between
pages, can be stopped without losing completed results, and keeps going when one file fails.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Optional

import wx

from ..a11y import AccessibleDialog, Announcer, StatusBox, confirm, make_label, set_accessible_name
from ..i18n import tr
from ..services.batch import BatchItem, BatchRunner, collect_documents, status_label
from ..services.cancellation import CancellationToken, OperationCancelled
from ..services.documents import supported_wildcard
from ..services.paddle_engine import PaddleEngine
from ..services.recognition import RecognitionOptions
from ..a11y import call_after_if_alive


class BatchDialog(AccessibleDialog):
    def __init__(self, parent: Optional[wx.Window], announcer: Announcer,
                 options: RecognitionOptions, message_language: Optional[str],
                 initial_paths: Optional[list[Path]] = None) -> None:
        super().__init__(parent, tr("Batch OCR and Export"), announcer)
        self._options = options
        self._message_language = message_language
        self._paths: list[Path] = list(initial_paths or [])
        self._items: list[BatchItem] = []
        self._token: Optional[CancellationToken] = None
        self._pause = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._engine: Optional[PaddleEngine] = None

        panel = wx.Panel(self)
        documents_label = make_label(panel, tr("Documents to process"))
        self.list = wx.ListBox(panel, choices=[], style=wx.LB_SINGLE)
        set_accessible_name(self.list, tr("Documents to process"))
        self.add_files_button = wx.Button(panel, label=tr("Add Files..."))
        self.add_folder_button = wx.Button(panel, label=tr("Add Folder..."))
        self.remove_button = wx.Button(panel, label=tr("Remove Selected"))
        self.clear_button = wx.Button(panel, label=tr("Clear List"))
        for button in (self.add_files_button, self.add_folder_button, self.remove_button, self.clear_button):
            set_accessible_name(button, button.GetLabel())
        output_label = make_label(panel, tr("Output folder"))
        self.output_box = wx.TextCtrl(panel)
        set_accessible_name(self.output_box, tr("Output folder"))
        self.browse_button = wx.Button(panel, label=tr("Choose Output Folder..."))
        set_accessible_name(self.browse_button, self.browse_button.GetLabel())
        formats_label = make_label(panel, tr("Export formats"))
        self.txt_check = wx.CheckBox(panel, label=tr("Plain text (.txt)"))
        self.docx_check = wx.CheckBox(panel, label=tr("Accessible Word (.docx)"))
        self.pdf_check = wx.CheckBox(panel, label=tr("Searchable PDF"))
        for check in (self.txt_check, self.docx_check, self.pdf_check):
            set_accessible_name(check, check.GetLabel())
        self.txt_check.SetValue(True)
        self.progress = wx.Gauge(panel, range=100)
        set_accessible_name(self.progress, tr("Batch progress"))
        self.status = StatusBox(panel, announcer)
        self.start_button = wx.Button(panel, label=tr("Start Batch"))
        self.pause_button = wx.Button(panel, label=tr("Pause"))
        self.cancel_button = wx.Button(panel, label=tr("Cancel Batch"))
        self.close_button = wx.Button(panel, label=tr("Close"))
        for button in (self.start_button, self.pause_button, self.cancel_button, self.close_button):
            set_accessible_name(button, button.GetLabel())
        self.pause_button.Enable(False)
        self.cancel_button.Enable(False)
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)

        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(documents_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        for button in (self.add_files_button, self.add_folder_button, self.remove_button, self.clear_button):
            buttons.Add(button, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 6)
        sizer.Add(buttons, 0, wx.LEFT | wx.RIGHT, 8)
        sizer.Add(output_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        output_row = wx.BoxSizer(wx.HORIZONTAL)
        output_row.Add(self.output_box, 1, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        output_row.Add(self.browse_button, 0, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(output_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(formats_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        formats = wx.BoxSizer(wx.HORIZONTAL)
        for check in (self.txt_check, self.docx_check, self.pdf_check):
            formats.Add(check, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 12)
        sizer.Add(formats, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.progress, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.status.control, 0, wx.EXPAND | wx.ALL, 8)
        actions = wx.BoxSizer(wx.HORIZONTAL)
        for button in (self.start_button, self.pause_button, self.cancel_button, self.close_button):
            actions.Add(button, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 8)
        sizer.Add(actions, 0, wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(760, 640))
        self.set_first_control(self.list)

        self.add_files_button.Bind(wx.EVT_BUTTON, self._on_add_files)
        self.add_folder_button.Bind(wx.EVT_BUTTON, self._on_add_folder)
        self.remove_button.Bind(wx.EVT_BUTTON, self._on_remove)
        self.clear_button.Bind(wx.EVT_BUTTON, self._on_clear)
        self.browse_button.Bind(wx.EVT_BUTTON, self._on_browse)
        self.start_button.Bind(wx.EVT_BUTTON, self._on_start)
        self.pause_button.Bind(wx.EVT_BUTTON, self._on_pause)
        self.cancel_button.Bind(wx.EVT_BUTTON, self._on_cancel)
        self.close_button.Bind(wx.EVT_BUTTON, self._on_close)
        self.output_box.SetValue(str(Path.home() / "Documents" / "TextBridge output"))
        if self._paths:
            self._refresh_list()

    # ------------------------------------------------------------------ list

    def _refresh_list(self) -> None:
        labels = []
        for index, path in enumerate(self._paths):
            status = ""
            if index < len(self._items):
                item = self._items[index]
                status = f"[{status_label(item.status)}] "
                if item.error:
                    status += item.error + " — "
            labels.append(status + str(path))
        self.list.Set(labels)
        if labels:
            self.list.SetSelection(min(self.list.GetSelection(), len(labels) - 1)
                                   if self.list.GetSelection() != wx.NOT_FOUND else 0)

    def _on_add_files(self, _event: wx.CommandEvent) -> None:
        with wx.FileDialog(self, tr("Add Documents"), wildcard=supported_wildcard(),
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST | wx.FD_MULTIPLE) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            for name in dialog.GetPaths():
                path = Path(name)
                if path not in self._paths:
                    self._paths.append(path)
        self._refresh_list()

    def _on_add_folder(self, _event: wx.CommandEvent) -> None:
        with wx.DirDialog(self, tr("Add Folder")) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            for path in collect_documents([Path(dialog.GetPath())]):
                if path not in self._paths:
                    self._paths.append(path)
        self._refresh_list()

    def _on_remove(self, _event: wx.CommandEvent) -> None:
        selection = self.list.GetSelection()
        if selection != wx.NOT_FOUND and selection < len(self._paths):
            del self._paths[selection]
            self._refresh_list()

    def _on_clear(self, _event: wx.CommandEvent) -> None:
        self._paths.clear()
        self._items.clear()
        self._refresh_list()

    def _on_browse(self, _event: wx.CommandEvent) -> None:
        with wx.DirDialog(self, tr("Choose Output Folder")) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self.output_box.SetValue(dialog.GetPath())

    # ------------------------------------------------------------------ running

    def _formats(self) -> tuple[str, ...]:
        formats = []
        if self.txt_check.GetValue():
            formats.append("txt")
        if self.docx_check.GetValue():
            formats.append("docx")
        if self.pdf_check.GetValue():
            formats.append("pdf")
        return tuple(formats)

    def _on_start(self, _event: wx.CommandEvent) -> None:
        if self._thread is not None:
            return
        if not self._paths:
            self.status.say(tr("Add at least one document or folder first."))
            return
        formats = self._formats()
        if not formats:
            self.status.say(tr("Choose at least one export format."))
            return
        output = Path(self.output_box.GetValue().strip() or "")
        if not str(output):
            self.status.say(tr("Choose an output folder first."))
            return
        try:
            output.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.status.say(tr("The output folder could not be created. Choose a writable folder."))
            return
        self._items = [BatchItem(path) for path in self._paths]
        self._refresh_list()
        self._token = CancellationToken()
        self._pause.clear()
        self.progress.SetValue(0)
        self.start_button.Enable(False)
        self.pause_button.Enable(True)
        self.cancel_button.Enable(True)
        self.add_files_button.Enable(False)
        self.add_folder_button.Enable(False)
        self.remove_button.Enable(False)
        self.clear_button.Enable(False)
        self.status.say(tr("Batch processing started."))
        self._engine = PaddleEngine()
        thread = threading.Thread(target=self._work, args=(output, formats), name="TextBridgeBatch",
                                  daemon=True)
        self._thread = thread
        thread.start()

    def _work(self, output: Path, formats: tuple[str, ...]) -> None:
        try:
            assert self._engine is not None and self._token is not None
            runner = BatchRunner(self._engine, output, self._options, formats=formats,
                                 message_language=self._message_language, pause_event=self._pause)
            items = runner.run(self._paths, self._token,
                               on_item=lambda item: call_after_if_alive(self, self._on_item, item),
                               progress=lambda progress: call_after_if_alive(self, self._on_progress, progress))
            call_after_if_alive(self, self._finished, items, None)
        except OperationCancelled:
            call_after_if_alive(self, self._finished, self._items, "cancelled")
        except Exception as error:
            call_after_if_alive(self, self._finished, self._items, str(error))
        finally:
            if self._engine is not None:
                self._engine.close()

    def _on_item(self, item: BatchItem) -> None:
        for index, existing in enumerate(self._items):
            if existing.path == item.path:
                self._items[index] = item
                break
        self._refresh_list()

    def _on_progress(self, progress) -> None:
        self.progress.SetValue(int(progress.percent))
        self.status.say(progress.message(self._message_language))

    def _finished(self, items: list[BatchItem], error: Optional[str]) -> None:
        self._thread = None
        self._items = items
        self._refresh_list()
        self.start_button.Enable(True)
        self.pause_button.Enable(False)
        self.pause_button.SetLabel(tr("Pause"))
        self.cancel_button.Enable(False)
        self.close_button.Enable(True)
        self.add_files_button.Enable(True)
        self.add_folder_button.Enable(True)
        self.remove_button.Enable(True)
        self.clear_button.Enable(True)
        completed = sum(1 for item in items if item.status == "Done")
        failed = sum(1 for item in items if item.status == "Failed")
        if error == "cancelled":
            self.progress.SetValue(0)
            self.status.say(tr("Batch processing was stopped. Finished files were kept; the next run "
                               "continues from the saved pages."))
        elif error:
            self.status.say(tr("Batch processing stopped: {0}", error), speak=False)
        else:
            self.progress.SetValue(100)
            self.status.say(tr("Batch finished. {0} files completed, {1} failed.", completed, failed))

    def _on_pause(self, _event: wx.CommandEvent) -> None:
        if self._pause.is_set():
            self._pause.clear()
            self.pause_button.SetLabel(tr("Pause"))
            self.status.say(tr("Batch processing will continue."))
        else:
            self._pause.set()
            self.pause_button.SetLabel(tr("Resume"))
            self.status.say(tr("Batch processing will pause after the current page."))

    def _on_cancel(self, _event: wx.CommandEvent) -> None:
        if self._token is not None:
            self._token.cancel()
            self.status.say(tr("Stopping batch processing. Finished files are kept."))

    def _on_close(self, _event: wx.CommandEvent) -> None:
        if self._thread is not None:
            if not confirm(self, tr("Stop the batch and close this window? Finished files are kept.")):
                return
            if self._token is not None:
                self._token.cancel()
        self.EndModal(wx.ID_CANCEL)
