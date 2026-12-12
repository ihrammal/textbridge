"""Accessible dialogs for the Pro tools: structure, tables, proofreading, translation,
advanced batch and watched folders.

Every dialog follows the same rules as the rest of TextBridge: each control has an accessible
name, every status message is announced, nothing changes the recognized text until the person
confirms it, and closing a window never deletes a document or an unfinished export.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Optional

import wx

from ..a11y import (AccessibleDialog, Announcer, StatusBox, confirm, make_label, make_read_only_box,
                    notify, set_accessible_name)
from ..a11y import call_after_if_alive, translate_buttons
from ..credentials import CredentialError, delete_secret, get_secret, set_secret
from ..i18n import tr
from ..paths import temp_dir
from ..services import ai_descriptions, automation
from ..services.advanced_batch import (DONE, FAILED, STOPPED, WORKING, AdvancedBatchRunner,
                                       BatchProfile, BatchQueue, ProfileStore, QueueJob,
                                       default_queue_path)
from ..services.batch import status_label
from ..services.cancellation import CancellationToken, OperationCancelled
from ..services.documents import supported_wildcard
from ..services.exporters import ExportError
from ..services.folder_monitor import (FolderMonitor, MonitorOptions, default_log_path,
                                       default_state_path, load_monitor_settings,
                                       save_monitor_settings)
from ..services.language import detect_languages, language_profile
from ..services.ocr_types import RecognitionDocument
from ..services.paddle_engine import PaddleEngine
from ..services.resources import (check_disk_space, checkpoint_folder, cleanup_temp, peak_memory_hint,
                                  temp_usage)
from ..services.proofreading import (ProofreadingOptions, analyze, apply_suggestion,
                                     apply_suggestions, kind_label, load_dictionary, quality_summary,
                                     save_dictionary)
from ..services.structure import (HEADING, PARAGRAPH, TABLE, TITLE, analyze_document, blocks_to_text,
                                  move_block, rebuild_outline, set_block_kind)
from ..services.tables import (detect_tables, export_csv, export_xlsx, set_cell_text,
                               table_to_text)
from ..services.translation import (LANGUAGES, MODES, TranslationOptions, bilingual_text,
                                    translate)

_BLOCK_KINDS = (TITLE, HEADING, PARAGRAPH, "ListItem", TABLE, "Caption", "Header", "Footer",
                "PageNumber", "Footnote")
def _block_kind_label(kind: str) -> str:
    """The readable, translated name of a structure block kind."""
    labels = {
        "Title": tr("Title"),
        "Heading": tr("Heading"),
        "Paragraph": tr("Paragraph"),
        "ListItem": tr("List item"),
        "Table": tr("Table"),
        "Caption": tr("Caption"),
        "Header": tr("Page header"),
        "Footer": tr("Page footer"),
        "PageNumber": tr("Page number"),
        "Footnote": tr("Footnote"),
        "Image": tr("Image"),
    }
    return labels.get(kind, kind)


_FORMATS = (("txt", "Plain text (.txt)"), ("docx", "Accessible Word (.docx)"),
            ("html", "HTML"), ("markdown", "Markdown"), ("pdf", "Searchable PDF"),
            ("epub", "Accessible EPUB"), ("semantic-docx", "Semantic Word"),
            ("csv", "Table CSV"), ("xlsx", "Table Excel (.xlsx)"))


def _label(parent: wx.Window, text: str, name: Optional[str] = None) -> wx.StaticText:
    control = make_label(parent, text)
    set_accessible_name(control, name or text)
    return control


def _button(parent: wx.Window, text: str) -> wx.Button:
    control = wx.Button(parent, label=text)
    set_accessible_name(control, text)
    return control


def _list(parent: wx.Window, name: str, height: int = 180) -> wx.ListBox:
    control = wx.ListBox(parent, choices=[], style=wx.LB_SINGLE)
    control.SetMinSize(wx.Size(-1, height))
    set_accessible_name(control, name)
    return control


def _open_folder(folder: str, status: StatusBox) -> None:
    """Opens an output folder in File Explorer, or says why it cannot."""
    if not folder or not Path(folder).is_dir():
        status.say(tr("The output folder does not exist yet. It is created when the first file "
                      "is written."))
        return
    try:
        os.startfile(folder)
    except OSError as error:
        status.say(tr("The folder could not be opened: {0}", error), speak=False)
        return
    status.say(tr("The output folder was opened in File Explorer."))


def _outline_text(entries) -> str:
    """Renders an outline the same way StructureResult.outline_text does."""
    if not entries:
        return tr("No headings were detected. The document may have no headings, or they may be "
                  "body text only.")
    lines = []
    for number, entry in enumerate(entries, 1):
        lines.append(f"{number}. {'  ' * max(0, entry.level - 1)}{entry.text} "
                     f"(page {entry.page}, {entry.kind.lower()})")
    return "\n".join(lines)


class StructureDialog(AccessibleDialog):
    """Shows headings and reading order, and lets the person reorder or reclassify blocks."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer,
                 document: RecognitionDocument) -> None:
        super().__init__(parent, tr("Document Structure and Outline"), announcer)
        self._document = document
        self._result = analyze_document(document)
        self._blocks = self._result.blocks
        self.result_text: Optional[str] = None

        panel = wx.Panel(self)
        outline_label = _label(panel, tr("Document outline"))
        self.outline = make_read_only_box(panel, tr("Document outline"),
                                          self._result.outline_text(), lines=7, monospace=False)
        blocks_label = _label(panel, tr("Blocks in reading order"))
        self.blocks = _list(panel, tr("Blocks in reading order"), 230)
        self.blocks.SetHelpText(tr("Move a block with the Move Up and Move Down buttons, or change "
                                   "its kind. The recognized words themselves are not changed."))
        self.kind_label = _label(panel, tr("Block kind"))
        self.kind = wx.Choice(panel, choices=[_block_kind_label(kind) for kind in _BLOCK_KINDS])
        set_accessible_name(self.kind, tr("Block kind"))
        self.move_up_button = _button(panel, tr("Move Up"))
        self.move_down_button = _button(panel, tr("Move Down"))
        self.apply_kind_button = _button(panel, tr("Change Kind"))
        self.warnings = make_read_only_box(panel, tr("Structure warnings"),
                                           "\n".join(self._result.warnings) or tr("No warnings."),
                                           lines=4)
        self.status = StatusBox(panel, announcer)
        self.apply_button = _button(panel, tr("Apply Reading Order and Close"))
        self.close_button = _button(panel, tr("Close"))
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)

        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(outline_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.outline, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        sizer.Add(blocks_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.blocks, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        kind_row = wx.BoxSizer(wx.HORIZONTAL)
        kind_row.Add(self.kind_label, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        kind_row.Add(self.kind, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        for control in (self.apply_kind_button, self.move_up_button, self.move_down_button):
            kind_row.Add(control, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        sizer.Add(kind_row, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.warnings, 0, wx.EXPAND | wx.ALL, 8)
        sizer.Add(self.status.control, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        actions = wx.BoxSizer(wx.HORIZONTAL)
        for control in (self.apply_button, self.close_button):
            actions.Add(control, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 8)
        sizer.Add(actions, 0, wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(760, 680))
        self.set_first_control(self.blocks)

        self.blocks.Bind(wx.EVT_LISTBOX, self._on_select)
        self.apply_kind_button.Bind(wx.EVT_BUTTON, self._on_apply_kind)
        self.move_up_button.Bind(wx.EVT_BUTTON, self._on_move_up)
        self.move_down_button.Bind(wx.EVT_BUTTON, self._on_move_down)
        self.apply_button.Bind(wx.EVT_BUTTON, self._on_apply)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))
        self._refresh()
        if self._blocks:
            self.blocks.SetSelection(0)

    def _refresh(self, selection: int = 0) -> None:
        labels = []
        for block in self._blocks:
            text = block.text.strip().replace("\n", " ")
            labels.append(f"{_block_kind_label(block.kind)}: {text[:110]}")
        self.blocks.Set(labels)
        if labels:
            self.blocks.SetSelection(max(0, min(selection, len(labels) - 1)))
            self._select_kind(self.blocks.GetSelection())
        self.outline.ChangeValue(_outline_text(rebuild_outline(self._blocks)))
        if not self._blocks:
            self.status.say(tr("No text blocks were found. Read a document first."))

    def _select_kind(self, index: int) -> None:
        if 0 <= index < len(self._blocks):
            kind = self._blocks[index].kind
            if kind in _BLOCK_KINDS:
                self.kind.SetSelection(_BLOCK_KINDS.index(kind))

    def _selected(self) -> int:
        return self.blocks.GetSelection()

    def _on_select(self, _event: wx.CommandEvent) -> None:
        self._select_kind(self._selected())

    def _on_apply_kind(self, _event: wx.CommandEvent) -> None:
        index = self._selected()
        selection = self.kind.GetSelection()
        if index == wx.NOT_FOUND or selection == wx.NOT_FOUND or index >= len(self._blocks):
            self.status.say(tr("Choose a block and a kind first."))
            return
        kind = _BLOCK_KINDS[selection]
        self._blocks = set_block_kind(self._blocks, index, kind,
                                       1 if kind in (TITLE, HEADING) else 0)
        self._refresh(index)
        self.status.say(tr("The block kind was changed. Choose Apply Reading Order to keep it."))

    def _on_move_up(self, _event: wx.CommandEvent) -> None:
        index = self._selected()
        if index == wx.NOT_FOUND or index <= 0:
            self.status.say(tr("This block is already first, or no block is selected."))
            return
        target = move_block(self._blocks, index, -1)
        self._blocks = target
        self._refresh(max(0, index - 1))
        self.status.say(tr("The block was moved up."))

    def _on_move_down(self, _event: wx.CommandEvent) -> None:
        index = self._selected()
        if index == wx.NOT_FOUND or index >= len(self._blocks) - 1:
            self.status.say(tr("This block is already last, or no block is selected."))
            return
        self._blocks = move_block(self._blocks, index, 1)
        self._refresh(min(len(self._blocks) - 1, index + 1))
        self.status.say(tr("The block was moved down."))

    def _on_apply(self, _event: wx.CommandEvent) -> None:
        if not self._blocks:
            self.EndModal(wx.ID_CANCEL)
            return
        if not confirm(self, tr("Replace the document text with this block order? You can undo it "
                                "with Ctrl+Z.")):
            return
        self.result_text = blocks_to_text(self._blocks)
        self.EndModal(wx.ID_OK)


class TablesDialog(AccessibleDialog):
    """Detects tables, exposes every cell, and writes CSV or Excel without changing the source."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer,
                 document: RecognitionDocument, title: str = "") -> None:
        super().__init__(parent, tr("Advanced Table Extraction"), announcer)
        self._document = document
        self._title = title or tr("Tables")
        self._tables = detect_tables(document)
        self.result_text: Optional[str] = None
        panel = wx.Panel(self)
        tables_label = _label(panel, tr("Detected tables"))
        self.table_list = _list(panel, tr("Detected tables"), 130)
        cells_label = _label(panel, tr("Cells in the selected table"))
        self.cell_list = _list(panel, tr("Cells in the selected table"), 240)
        self.cell_list.SetHelpText(tr("Each cell is announced with its row, column and, when "
                                      "detected, its column heading."))
        self.warning_box = make_read_only_box(panel, tr("Table warnings"), "", lines=4)
        self.status = StatusBox(panel, announcer)
        self.edit_button = _button(panel, tr("Edit Cell Text..."))
        self.csv_button = _button(panel, tr("Export CSV..."))
        self.xlsx_button = _button(panel, tr("Export Excel Workbook..."))
        self.insert_button = _button(panel, tr("Insert Table Text"))
        self.close_button = _button(panel, tr("Close"))
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.AddMany([
            (tables_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.table_list, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
            (cells_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.cell_list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
            (self.warning_box, 0, wx.EXPAND | wx.ALL, 8),
            (self.status.control, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
        ])
        actions = wx.BoxSizer(wx.HORIZONTAL)
        for control in (self.edit_button, self.csv_button, self.xlsx_button, self.insert_button,
                        self.close_button):
            actions.Add(control, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 8)
        sizer.Add(actions, 0, wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(820, 700))
        self.set_first_control(self.table_list)
        self.table_list.Bind(wx.EVT_LISTBOX, self._on_table)
        self.cell_list.Bind(wx.EVT_LISTBOX, self._on_cell)
        self.edit_button.Bind(wx.EVT_BUTTON, self._on_edit)
        self.csv_button.Bind(wx.EVT_BUTTON, self._on_csv)
        self.xlsx_button.Bind(wx.EVT_BUTTON, self._on_xlsx)
        self.insert_button.Bind(wx.EVT_BUTTON, self._on_insert)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))
        self._refresh_tables()

    def _refresh_tables(self) -> None:
        labels = [tr("Table {0}: {1} rows, {2} columns, page {3}", number, table.rows,
                     table.columns, table.page)
                  for number, table in enumerate(self._tables, 1)]
        self.table_list.Set(labels)
        if labels:
            self.table_list.SetSelection(0)
            self._on_table(None)
        else:
            self.cell_list.Set([])
            self.warning_box.ChangeValue(tr("No tables were detected. The document may have none, "
                                            "or the table may be an image without text."))
            self.status.say(tr("No tables were detected."))
            self.edit_button.Enable(False)
            self.csv_button.Enable(False)
            self.xlsx_button.Enable(False)
            self.insert_button.Enable(False)

    def _table(self):
        index = self.table_list.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self._tables):
            return None
        return self._tables[index]

    def _on_table(self, _event) -> None:
        table = self._table()
        if table is None:
            return
        labels = []
        for row in range(table.rows):
            for column in range(table.columns):
                cell = table.cells[row][column]
                heading = ""
                if table.header_rows and row >= table.header_rows and column < len(table.cells[0]):
                    heading = table.cells[0][column].text.strip()
                label = tr("Row {0}, column {1}", row + 1, column + 1)
                if heading:
                    label += tr(", heading {0}", heading)
                labels.append(label + ": " + (cell.text or tr("empty")))
        self.cell_list.Set(labels)
        warnings = list(table.warnings)
        if table.confidence:
            warnings.insert(0, tr("Reconstruction confidence: {0} percent.",
                                  int(round(table.confidence * 100))))
        warnings.append(tr("Table reconstruction is approximate. Compare every cell with the source "
                           "image before relying on it."))
        self.warning_box.ChangeValue("\n".join(warnings))
        if labels:
            self.cell_list.SetSelection(0)
            self.status.say(tr("Table {0} has {1} rows and {2} columns.",
                               self.table_list.GetSelection() + 1, table.rows, table.columns))
        else:
            self.status.say(tr("This table has no readable cells."))

    def _on_cell(self, _event) -> None:
        table = self._table()
        index = self.cell_list.GetSelection()
        if table is None or index == wx.NOT_FOUND:
            return
        row, column = divmod(index, max(1, table.columns))
        if row < table.rows and column < table.columns:
            cell = table.cells[row][column]
            self.status.say(tr("Row {0}, column {1}: {2}", row + 1, column + 1,
                               cell.text or tr("empty")))

    def _selected_cell(self):
        table = self._table()
        index = self.cell_list.GetSelection()
        if table is None or index == wx.NOT_FOUND:
            return None, None, None
        row, column = divmod(index, max(1, table.columns))
        if row >= table.rows or column >= table.columns:
            return None, None, None
        return table, row, column

    def _on_edit(self, _event: wx.CommandEvent) -> None:
        table, row, column = self._selected_cell()
        if table is None:
            self.status.say(tr("Choose a cell first."))
            return
        current = table.cells[row][column].text
        with wx.TextEntryDialog(self, tr("Correct the cell text after checking the source image."),
                                tr("Edit Cell Text"), current) as dialog:
            translate_buttons(dialog)
            if dialog.ShowModal() != wx.ID_OK:
                return
            updated = set_cell_text(table, row, column, dialog.GetValue())
        index = self.table_list.GetSelection()
        self._tables[index] = updated
        self._on_table(None)
        self.status.say(tr("The cell was corrected in this window only. The source image is unchanged."))

    def _on_csv(self, _event: wx.CommandEvent) -> None:
        if not self._tables:
            return
        with wx.FileDialog(self, tr("Export Tables as CSV"), defaultFile=self._title + "-tables.csv",
                           wildcard=tr("CSV files") + " (*.csv)|*.csv",
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            target = Path(dialog.GetPath())
        if not target.suffix:
            target = target.with_suffix(".csv")
        try:
            export_csv(target, self._tables, source=self._document.pages[0].source
                       if self._document.pages else None)
        except (ExportError, OSError) as error:
            self.status.say(tr("The table file could not be saved: {0}", error), speak=False)
            return
        self.status.say(tr("Saved {0}.", target))

    def _on_xlsx(self, _event: wx.CommandEvent) -> None:
        if not self._tables:
            return
        with wx.FileDialog(self, tr("Export Tables as Excel"), defaultFile=self._title + "-tables.xlsx",
                           wildcard=tr("Excel files") + " (*.xlsx)|*.xlsx",
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            target = Path(dialog.GetPath())
        if not target.suffix:
            target = target.with_suffix(".xlsx")
        try:
            export_xlsx(target, self._tables, source=self._document.pages[0].source
                        if self._document.pages else None)
        except (ExportError, OSError) as error:
            self.status.say(tr("The Excel file could not be saved: {0}", error), speak=False)
            return
        self.status.say(tr("Saved {0}.", target))

    def _on_insert(self, _event: wx.CommandEvent) -> None:
        table = self._table()
        if table is None:
            self.status.say(tr("Choose a table first."))
            return
        index = self.table_list.GetSelection() + 1
        if not confirm(self, tr("Insert the accessible text of table {0} at the cursor? You can undo "
                                "it with Ctrl+Z.", index)):
            return
        self.result_text = table_to_text(table, index)
        self.EndModal(wx.ID_OK)


class ProofreadingDialog(AccessibleDialog):
    """Lists likely OCR problems with an explanation and an optional, reviewable suggestion."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer, text: str,
                 document: Optional[RecognitionDocument] = None,
                 options: Optional[ProofreadingOptions] = None) -> None:
        super().__init__(parent, tr("Professional Proofreading"), announcer)
        self._text = text
        self._original = text
        self._document = document
        self._options = options or ProofreadingOptions()
        self._dictionary = load_dictionary()
        self._issues = []
        self.result_text: Optional[str] = None
        panel = wx.Panel(self)
        problems_label = _label(panel, tr("Possible problems"))
        self.issue_list = _list(panel, tr("Possible problems"), 260)
        self.issue_list.SetHelpText(tr("Select a problem to hear its explanation. Nothing is "
                                       "changed until you choose Apply."))
        self.detail = make_read_only_box(panel, tr("Problem detail"), "", lines=7)
        self.summary = make_read_only_box(panel, tr("Proofreading summary"), "", lines=3)
        self.status = StatusBox(panel, announcer)
        self.apply_button = _button(panel, tr("Apply Suggestion"))
        self.apply_all_button = _button(panel, tr("Apply All Safe Suggestions"))
        self.dictionary_button = _button(panel, tr("Add Word to Dictionary"))
        self.report_button = _button(panel, tr("Save Report..."))
        self.close_button = _button(panel, tr("Use Corrected Text"))
        self.cancel_button = _button(panel, tr("Close Without Changes"))
        self.cancel_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.AddMany([
            (problems_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.issue_list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
            (_label(panel, tr("Problem detail")), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.detail, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
            (self.summary, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.status.control, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
        ])
        actions = wx.BoxSizer(wx.HORIZONTAL)
        for control in (self.apply_button, self.apply_all_button, self.dictionary_button,
                        self.report_button, self.close_button, self.cancel_button):
            actions.Add(control, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 8)
        sizer.Add(actions, 0, wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(860, 700))
        self.set_first_control(self.issue_list)
        self.issue_list.Bind(wx.EVT_LISTBOX, self._on_select)
        self.apply_button.Bind(wx.EVT_BUTTON, self._on_apply)
        self.apply_all_button.Bind(wx.EVT_BUTTON, self._on_apply_all)
        self.dictionary_button.Bind(wx.EVT_BUTTON, self._on_dictionary)
        self.report_button.Bind(wx.EVT_BUTTON, self._on_report)
        self.close_button.Bind(wx.EVT_BUTTON, self._on_use_text)
        self.cancel_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))
        self._reanalyze()

    def _reanalyze(self) -> None:
        words = self._document.words if self._document is not None else ()
        pages = self._document.pages if self._document is not None else ()
        self._issues = analyze(self._text, words, pages, self._options, self._dictionary)
        labels = []
        for issue in self._issues:
            prefix = tr("Page {0}: ", issue.page) if issue.page else ""
            labels.append(f"{prefix}{kind_label(issue.kind)}: {issue.text[:70]} - {issue.message}")
        self.issue_list.Set(labels)
        counts = quality_summary(self._issues)
        parts = [f"{kind_label(kind)}: {count}" for kind, count in sorted(counts.items())]
        self.summary.ChangeValue(tr("{0} possible problems. {1}", len(self._issues),
                                    ", ".join(parts) or tr("None.")))
        if labels:
            self.issue_list.SetSelection(0)
            self._on_select(None)
        else:
            self.detail.ChangeValue(tr("No likely OCR problems were found by the local checks. "
                                       "Nothing was changed."))
            self.apply_button.Enable(False)
            self.apply_all_button.Enable(False)
            self.dictionary_button.Enable(False)
        self.status.say(tr("{0} possible problems were found. Nothing was changed.",
                           len(self._issues)))

    def _selected(self):
        index = self.issue_list.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self._issues):
            return None
        return self._issues[index]

    def _on_select(self, _event) -> None:
        issue = self._selected()
        if issue is None:
            return
        lines = [issue.message, "", tr("Text: {0}", issue.text)]
        if issue.suggestion:
            lines.append(tr("Suggestion: {0}", issue.suggestion))
        else:
            lines.append(tr("This problem needs a person to decide. No automatic suggestion is "
                            "offered."))
        if issue.confidence >= 0:
            lines.append(tr("Recognition confidence: {0} percent.", int(round(issue.confidence))))
        self.detail.ChangeValue("\n".join(lines))
        self.status.say(issue.message, speak=False)

    def _on_apply(self, _event: wx.CommandEvent) -> None:
        issue = self._selected()
        if issue is None:
            self.status.say(tr("Select a problem first."))
            return
        if not issue.suggestion:
            self.status.say(tr("This problem has no automatic suggestion. Correct it in the "
                               "document after checking the source image."))
            return
        try:
            self._text = apply_suggestion(self._text, issue)
        except ValueError as error:
            self.status.say(str(error))
            self._reanalyze()
            return
        self._reanalyze()
        self.status.say(tr("The suggestion was applied to this review copy. The source image is "
                           "unchanged."))

    def _on_apply_all(self, _event: wx.CommandEvent) -> None:
        if not confirm(self, tr("Apply every non-overlapping suggestion in this review copy? "
                                "Nothing is saved until you choose Use Corrected Text.")):
            return
        self._text, applied = apply_suggestions(self._text, self._issues)
        self._reanalyze()
        self.status.say(tr("{0} suggestions were applied. Review the remaining problems.",
                           len(applied)))

    def _on_dictionary(self, _event: wx.CommandEvent) -> None:
        issue = self._selected()
        token = issue.text.strip() if issue is not None else ""
        if not token:
            self.status.say(tr("Select a word to add to your dictionary."))
            return
        words = list(self._dictionary)
        if token not in words:
            words.append(token)
            if not save_dictionary(words):
                self.status.say(tr("The dictionary could not be saved. Check that the Alpha profile "
                                   "folder is writable."), speak=False)
                return
            self._dictionary = words
        self.status.say(tr("'{0}' was added to your dictionary.", token))

    def _on_report(self, _event: wx.CommandEvent) -> None:
        with wx.FileDialog(self, tr("Save Proofreading Report"),
                           defaultFile="proofreading-report.txt",
                           wildcard=tr("Text files") + " (*.txt)|*.txt",
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            target = Path(dialog.GetPath())
        if not target.suffix:
            target = target.with_suffix(".txt")
        lines = [tr("TextBridge proofreading report"), "=" * 40, ""]
        lines.append(tr("Possible problems: {0}", len(self._issues)))
        for number, issue in enumerate(self._issues, 1):
            lines.append(f"{number}. {kind_label(issue.kind)}. {issue.message}")
            lines.append(f"   {tr('Text: {0}', issue.text)}")
            if issue.suggestion:
                lines.append(f"   {tr('Suggestion: {0}', issue.suggestion)}")
        lines.extend(["", tr("Nothing was changed by this report."), ""])
        try:
            target.write_text("\n".join(lines), encoding="utf-8")
        except OSError as error:
            self.status.say(tr("The report could not be saved: {0}", error), speak=False)
            return
        self.status.say(tr("Saved {0}.", target))

    def _on_use_text(self, _event: wx.CommandEvent) -> None:
        if self._text == self._original:
            self.EndModal(wx.ID_CANCEL)
            return
        if not confirm(self, tr("Use the corrected text in the document? You can undo it with "
                                "Ctrl+Z.")):
            return
        self.result_text = self._text
        self.EndModal(wx.ID_OK)


class TranslationDialog(AccessibleDialog):
    """Optional online translation with the customer's key, consent and an editable review copy."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer, text: str) -> None:
        super().__init__(parent, tr("Translate Document"), announcer)
        self._text = text
        self._token: Optional[CancellationToken] = None
        self._busy = False
        self._confirmed = False
        self._thread: Optional[threading.Thread] = None
        self.result_text: Optional[str] = None
        panel = wx.Panel(self)
        self.language_label = _label(panel, tr("Translation languages"))
        self.source = wx.Choice(panel, choices=[tr("Detect automatically")] +
                                [tr(name) for _code, name in LANGUAGES])
        set_accessible_name(self.source, tr("Source language"))
        self.target = wx.Choice(panel, choices=[tr(name) for _code, name in LANGUAGES])
        set_accessible_name(self.target, tr("Translation language"))
        self.source.SetSelection(0)
        self.target.SetSelection(1)
        self.provider_label = _label(panel, tr("Provider and model"))
        self.provider = wx.Choice(panel, choices=[tr(name) for name in ("Gemini", "OpenAI", "Groq")])
        set_accessible_name(self.provider, tr("Provider"))
        self.provider.SetSelection(0)
        self.model_box = wx.TextCtrl(panel)
        set_accessible_name(self.model_box, tr("Model name"))
        self.mode_label = _label(panel, tr("What to write"))
        self.mode = wx.Choice(panel, choices=[tr(label) for _value, label in MODES])
        set_accessible_name(self.mode, tr("What to write"))
        self.mode.SetSelection(2)
        self.key_label = _label(panel, tr("Provider API key"))
        self.key_box = wx.TextCtrl(panel, style=wx.TE_PASSWORD | wx.TE_PROCESS_ENTER)
        set_accessible_name(self.key_box, tr("Provider API key"))
        self.save_key_button = _button(panel, tr("Save Key Securely"))
        self.remove_key_button = _button(panel, tr("Remove Saved Key"))
        self.key_note = wx.StaticText(panel, label="")
        set_accessible_name(self.key_note, tr("Key storage status"))
        self.consent_check = wx.CheckBox(panel, label="")
        set_accessible_name(self.consent_check, tr("Consent to send document text online"))
        self.privacy = make_read_only_box(panel, tr("Privacy and cost"), tr(
            "Translation is optional. The recognized text is sent to the provider you choose and "
            "your provider may charge your account. Only the text is sent, never the source image "
            "or its location. The key is stored only in Windows Credential Manager. Nothing is "
            "sent until you select consent and choose Translate."), lines=5)
        self.review_label = _label(panel, tr("Translation to review"))
        self.review = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.TE_WORDWRAP | wx.TE_READONLY)
        set_accessible_name(self.review, tr("Translation to review"))
        self.status = StatusBox(panel, announcer)
        self.translate_button = _button(panel, tr("Translate"))
        self.use_button = _button(panel, tr("Insert Translation"))
        self.close_button = _button(panel, tr("Close"))
        self.use_button.Enable(False)
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.AddMany([
            (self.language_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.source, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.target, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.provider_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.provider, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.model_box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.mode_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.mode, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.key_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.key_box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.key_note, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.consent_check, 0, wx.ALL, 8),
            (self.privacy, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
            (self.review_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.review, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
            (self.status.control, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
        ])
        key_row = wx.BoxSizer(wx.HORIZONTAL)
        key_row.Add(self.save_key_button, 0, wx.RIGHT, 8)
        key_row.Add(self.remove_key_button, 0, wx.RIGHT, 8)
        actions = wx.BoxSizer(wx.HORIZONTAL)
        actions.Add(self.translate_button, 0, wx.RIGHT, 8)
        actions.Add(self.use_button, 0, wx.RIGHT, 8)
        actions.Add(self.close_button, 0, wx.RIGHT, 8)
        sizer.Add(key_row, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(actions, 0, wx.ALL, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(780, 760))
        self.set_first_control(self.source)
        self.provider.Bind(wx.EVT_CHOICE, self._on_provider)
        self.save_key_button.Bind(wx.EVT_BUTTON, self._on_save_key)
        self.remove_key_button.Bind(wx.EVT_BUTTON, self._on_remove_key)
        self.translate_button.Bind(wx.EVT_BUTTON, self._on_translate)
        self.use_button.Bind(wx.EVT_BUTTON, self._on_use)
        self.close_button.Bind(wx.EVT_BUTTON, self._on_close)
        self.Bind(wx.EVT_CLOSE, self._on_window_close)
        self._on_provider(None)

    def _provider_name(self) -> str:
        selection = self.provider.GetSelection()
        names = ("Gemini", "OpenAI", "Groq")
        return names[selection if selection != wx.NOT_FOUND else 0]

    def _on_provider(self, _event) -> None:
        provider = self._provider_name()
        self.model_box.ChangeValue(ai_descriptions.PROVIDERS[provider]["model"])
        try:
            saved = bool(get_secret(provider))
        except CredentialError:
            self.key_note.SetLabel(tr("Secure key storage is not available on this computer."))
        else:
            self.key_note.SetLabel(
                tr("A key is saved for {0} in Windows Credential Manager.", provider) if saved
                else tr("No key is saved for {0} yet.", provider))
        self.consent_check.SetLabel(tr("I agree to send the recognized text to {0}.", provider))
        self.consent_check.SetValue(False)
        self._confirmed = False

    def _on_save_key(self, _event: wx.CommandEvent) -> None:
        key = self.key_box.GetValue().strip()
        if not key:
            self.status.say(tr("Type the provider API key first."))
            return
        try:
            set_secret(self._provider_name(), key)
        except CredentialError as error:
            self.status.say(tr("The key could not be saved securely: {0}", error), speak=False)
            return
        self.key_box.ChangeValue("")
        self.key_note.SetLabel(tr("A key is saved for {0} in Windows Credential Manager.",
                                  self._provider_name()))
        self.status.say(tr("The key was saved for this Windows user."))

    def _on_remove_key(self, _event: wx.CommandEvent) -> None:
        provider = self._provider_name()
        if not confirm(self, tr("Remove the saved API key for {0}?", provider)):
            return
        try:
            removed = delete_secret(provider)
        except CredentialError as error:
            self.status.say(tr("The saved key could not be removed: {0}", error), speak=False)
            return
        self.key_note.SetLabel(tr("No key is saved for {0} yet.", provider))
        self.status.say(tr("The saved API key was removed.") if removed
                        else tr("No saved key was found for this provider."))

    def _api_key(self) -> str:
        typed = self.key_box.GetValue().strip()
        if typed:
            try:
                set_secret(self._provider_name(), typed)
            except CredentialError:
                pass
            else:
                self.key_box.ChangeValue("")
            return typed
        try:
            return get_secret(self._provider_name()) or ""
        except CredentialError:
            return ""

    def _options(self) -> TranslationOptions:
        source = "auto" if self.source.GetSelection() <= 0 else LANGUAGES[self.source.GetSelection() - 1][0]
        target_index = max(0, self.target.GetSelection())
        target = LANGUAGES[target_index][0]
        return TranslationOptions(provider=self._provider_name(), model=self.model_box.GetValue(),
                                  source_language=source, target_language=target)

    def _mode(self) -> str:
        index = self.mode.GetSelection()
        return MODES[index][0] if index != wx.NOT_FOUND else "both"

    def _on_translate(self, _event: wx.CommandEvent) -> None:
        if self._busy:
            return
        if not self._text.strip():
            self.status.say(tr("There is no recognized text to translate."))
            return
        if not self.consent_check.GetValue():
            self.status.say(tr("Select the consent check box first. Nothing was sent."))
            self.consent_check.SetFocus()
            return
        key = self._api_key()
        if not key:
            self.status.say(tr("Enter your provider API key first."))
            self.key_box.SetFocus()
            return
        provider = self._provider_name()
        if not self._confirmed:
            if not confirm(self, tr("Send the recognized text to {0} now? Your provider may charge "
                                    "your account. Nothing else is sent.", provider)):
                return
            self._confirmed = True
        options = self._options()
        token = CancellationToken()
        self._token = token
        self._set_busy(True)
        self.status.say(tr("Translating..."))
        text = self._text

        def work() -> None:
            try:
                result = translate(text, options, key, consent=True, token=token)
                call_after_if_alive(self, self._finished, result, None)
            except OperationCancelled:
                call_after_if_alive(self, self._finished, None, "cancelled")
            except Exception as error:  # noqa: BLE001 - never let a provider response crash the window
                message = ai_descriptions.redact(str(error), key)
                call_after_if_alive(self, self._finished, None, message)

        self._thread = threading.Thread(target=work, name="TextBridgeTranslate", daemon=True)
        self._thread.start()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for control in (self.source, self.target, self.provider, self.model_box, self.mode,
                        self.key_box, self.save_key_button, self.remove_key_button,
                        self.consent_check, self.translate_button):
            control.Enable(not busy)
        self.close_button.SetLabel(tr("Cancel Request") if busy else tr("Close"))

    def _finished(self, result, error: Optional[str]) -> None:
        self._thread = None
        self._token = None
        self._set_busy(False)
        if error == "cancelled":
            self.status.say(tr("The translation was cancelled. Nothing was inserted."))
            return
        if error:
            self.status.say(error, speak=False)
            notify(self, error)
            return
        self._result = result
        self._translated = result.text
        self._source_language = result.source_language
        self._target_language = result.target_language
        self.review.ChangeValue(bilingual_text(self._text, result.text, self._mode(),
                                               result.source_language, result.target_language))
        self.use_button.Enable(True)
        self.status.say(tr("The translation is ready. Review it, then choose Insert Translation."))
        self.review.SetFocus()

    def _on_use(self, _event: wx.CommandEvent) -> None:
        if not getattr(self, "_translated", ""):
            self.status.say(tr("Translate the text first."))
            return
        if not confirm(self, tr("Insert the reviewed translation at the cursor? The original "
                                "recognized text stays in the document. You can undo it with "
                                "Ctrl+Z.")):
            return
        self.result_text = bilingual_text(self._text, self._translated, self._mode(),
                                          self._source_language, self._target_language)
        self.EndModal(wx.ID_OK)

    def _on_close(self, _event: wx.CommandEvent) -> None:
        if self._busy:
            if self._token is not None:
                self._token.cancel()
            return
        self.EndModal(wx.ID_CANCEL)

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        if self._busy and not confirm(self, tr("A translation request is running. Cancel it and "
                                               "close?")):
            event.Veto()
            return
        if self._token is not None:
            self._token.cancel()
        event.Skip()


class AdvancedBatchDialog(AccessibleDialog):
    """Runs the persistent Pro queue with profiles, retries, naming, combination and a report."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer,
                 initial_paths: Optional[list[Path]] = None,
                 message_language: Optional[str] = None) -> None:
        super().__init__(parent, tr("Advanced Batch Queue"), announcer)
        self._message_language = message_language
        self._queue = BatchQueue(default_queue_path())
        self._profiles = ProfileStore()
        self._token: Optional[CancellationToken] = None
        self._pause = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._engine: Optional[PaddleEngine] = None
        self._last_report: Optional[Path] = None
        panel = wx.Panel(self)
        queue_label = _label(panel, tr("Queue"))
        self.job_list = _list(panel, tr("Queue"), 220)
        self.job_list.SetHelpText(tr("The queue survives a restart. Finished jobs are kept in the "
                                     "report until you clear them."))
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.add_files_button = _button(panel, tr("Add Files..."))
        self.add_folder_button = _button(panel, tr("Add Folder..."))
        self.remove_button = _button(panel, tr("Remove Selected"))
        self.clear_finished_button = _button(panel, tr("Clear Finished"))
        self.up_button = _button(panel, tr("Move Up"))
        self.down_button = _button(panel, tr("Move Down"))
        for control in (self.add_files_button, self.add_folder_button, self.remove_button,
                        self.clear_finished_button, self.up_button, self.down_button):
            buttons.Add(control, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 6)
        profile_label = _label(panel, tr("Profile"))
        profile_row = wx.BoxSizer(wx.HORIZONTAL)
        self.profile_choice = wx.Choice(panel, choices=self._profiles.names())
        set_accessible_name(self.profile_choice, tr("Saved profile"))
        self.profile_name = wx.TextCtrl(panel)
        set_accessible_name(self.profile_name, tr("Profile name"))
        self.save_profile_button = _button(panel, tr("Save Profile"))
        self.load_profile_button = _button(panel, tr("Load Profile"))
        self.delete_profile_button = _button(panel, tr("Delete Profile"))
        for control in (self.profile_choice, self.profile_name, self.save_profile_button,
                        self.load_profile_button, self.delete_profile_button):
            profile_row.Add(control, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 6)
        output_label = _label(panel, tr("Output folder"))
        output_row = wx.BoxSizer(wx.HORIZONTAL)
        self.output_box = wx.TextCtrl(panel)
        set_accessible_name(self.output_box, tr("Output folder"))
        self.browse_button = _button(panel, tr("Choose Output Folder..."))
        output_row.Add(self.output_box, 1, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        output_row.Add(self.browse_button, 0, wx.ALIGN_CENTER_VERTICAL)
        formats_label = _label(panel, tr("Export formats"))
        formats_row = wx.BoxSizer(wx.HORIZONTAL)
        self.format_checks = {}
        for value, label in _FORMATS:
            check = wx.CheckBox(panel, label=tr(label))
            set_accessible_name(check, tr(label))
            check.SetValue(value in ("txt", "docx", "pdf"))
            self.format_checks[value] = check
            formats_row.Add(check, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 10)
        options_label = _label(panel, tr("Queue options"))
        options_row = wx.BoxSizer(wx.HORIZONTAL)
        self.retry_label = wx.StaticText(panel, label=tr("Retries"))
        self.retry = wx.SpinCtrl(panel, min=0, max=10, initial=1)
        set_accessible_name(self.retry, tr("Retries"))
        self.naming_label = wx.StaticText(panel, label=tr("Output name template"))
        self.naming = wx.TextCtrl(panel, value="{name}")
        set_accessible_name(self.naming, tr("Output name template"))
        self.combine_check = wx.CheckBox(panel, label=tr("Also write one combined text file"))
        set_accessible_name(self.combine_check, self.combine_check.GetLabel())
        for control in (self.retry_label, self.retry, self.naming_label, self.naming,
                        self.combine_check):
            options_row.Add(control, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        self.progress = wx.Gauge(panel, range=100)
        set_accessible_name(self.progress, tr("Batch progress"))
        self.status = StatusBox(panel, announcer)
        self.start_button = _button(panel, tr("Start Queue"))
        self.pause_button = _button(panel, tr("Pause"))
        self.cancel_button = _button(panel, tr("Stop Queue"))
        self.report_button = _button(panel, tr("Read Last Report"))
        self.open_folder_button = _button(panel, tr("Open Output Folder"))
        self.close_button = _button(panel, tr("Close"))
        self.report_button.Enable(False)
        self.pause_button.Enable(False)
        self.cancel_button.Enable(False)
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.AddMany([
            (queue_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.job_list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
            (buttons, 0, wx.LEFT | wx.RIGHT, 8),
            (profile_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (profile_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
            (output_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (output_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
            (formats_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (formats_row, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (options_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (options_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
            (self.progress, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.status.control, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
        ])
        actions = wx.BoxSizer(wx.HORIZONTAL)
        for control in (self.start_button, self.pause_button, self.cancel_button,
                        self.report_button, self.open_folder_button, self.close_button):
            actions.Add(control, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 8)
        sizer.Add(actions, 0, wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(920, 820))
        self.set_first_control(self.job_list)
        self.add_files_button.Bind(wx.EVT_BUTTON, self._on_add_files)
        self.add_folder_button.Bind(wx.EVT_BUTTON, self._on_add_folder)
        self.remove_button.Bind(wx.EVT_BUTTON, self._on_remove)
        self.clear_finished_button.Bind(wx.EVT_BUTTON, self._on_clear_finished)
        self.up_button.Bind(wx.EVT_BUTTON, lambda _e: self._on_move(-1))
        self.down_button.Bind(wx.EVT_BUTTON, lambda _e: self._on_move(1))
        self.save_profile_button.Bind(wx.EVT_BUTTON, self._on_save_profile)
        self.load_profile_button.Bind(wx.EVT_BUTTON, self._on_load_profile)
        self.delete_profile_button.Bind(wx.EVT_BUTTON, self._on_delete_profile)
        self.browse_button.Bind(wx.EVT_BUTTON, self._on_browse)
        self.start_button.Bind(wx.EVT_BUTTON, self._on_start)
        self.pause_button.Bind(wx.EVT_BUTTON, self._on_pause)
        self.cancel_button.Bind(wx.EVT_BUTTON, self._on_cancel)
        self.close_button.Bind(wx.EVT_BUTTON, self._on_close)
        self.report_button.Bind(wx.EVT_BUTTON, self._on_report)
        self.open_folder_button.Bind(wx.EVT_BUTTON, self._on_open_folder)
        self.output_box.SetValue(str(Path.home() / "Documents" / "TextBridge output"))
        if initial_paths:
            self._queue.add(initial_paths)
        self._refresh()

    def _refresh(self, selection: int = 0) -> None:
        labels = []
        for job in self._queue.jobs:
            label = f"[{status_label(job.status)}] {job.path.name}"
            if job.error:
                label += " - " + job.error
            labels.append(label)
        self.job_list.Set(labels)
        if labels:
            self.job_list.SetSelection(max(0, min(selection, len(labels) - 1)))
        self.profile_choice.Set(self._profiles.names())

    def _on_add_files(self, _event: wx.CommandEvent) -> None:
        with wx.FileDialog(self, tr("Add Documents"), wildcard=supported_wildcard(),
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST | wx.FD_MULTIPLE) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                added = self._queue.add([Path(name) for name in dialog.GetPaths()])
                self._refresh()
                self.status.say(tr("{0} document(s) were added.", len(added)))

    def _on_add_folder(self, _event: wx.CommandEvent) -> None:
        with wx.DirDialog(self, tr("Add Folder")) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                added = self._queue.add([Path(dialog.GetPath())])
                self._refresh()
                self.status.say(tr("{0} document(s) were added.", len(added)))

    def _on_remove(self, _event: wx.CommandEvent) -> None:
        index = self.job_list.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self._queue.jobs):
            return
        job = self._queue.jobs[index]
        if job.status == WORKING:
            self.status.say(tr("A running job cannot be removed."))
            return
        self._queue.remove([job.id])
        self._refresh()

    def _on_clear_finished(self, _event: wx.CommandEvent) -> None:
        removed = self._queue.clear_finished()
        self._refresh()
        self.status.say(tr("{0} finished job(s) were cleared from the queue. Exported files were "
                           "kept.", removed))

    def _on_move(self, delta: int) -> None:
        index = self.job_list.GetSelection()
        if index != wx.NOT_FOUND:
            self._refresh(self._queue.move(index, delta))

    def _formats(self) -> tuple[str, ...]:
        return tuple(value for value, check in self.format_checks.items() if check.GetValue())

    def _profile(self) -> BatchProfile:
        return BatchProfile(
            name=self.profile_name.GetValue().strip() or "Default",
            formats=self._formats(),
            dpi=300,
            retry_count=max(0, self.retry.GetValue()),
            naming=self.naming.GetValue().strip() or "{name}",
            combine=self.combine_check.GetValue(),
        )

    def _on_save_profile(self, _event: wx.CommandEvent) -> None:
        profile = self._profile()
        if self._profiles.save(profile):
            self._refresh()
            self.status.say(tr("Profile '{0}' was saved.", profile.name))
        else:
            self.status.say(tr("The profile could not be saved."), speak=False)

    def _on_load_profile(self, _event: wx.CommandEvent) -> None:
        selection = self.profile_choice.GetSelection()
        names = self._profiles.names()
        if selection == wx.NOT_FOUND or selection >= len(names):
            self.status.say(tr("Choose a saved profile first."))
            return
        profile = self._profiles.load(names[selection])
        if profile is None:
            self.status.say(tr("That profile could not be read."), speak=False)
            return
        self.profile_name.SetValue(profile.name)
        self.naming.SetValue(profile.naming)
        self.retry.SetValue(profile.retry_count)
        self.combine_check.SetValue(profile.combine)
        for value, check in self.format_checks.items():
            check.SetValue(value in profile.formats)
        self.status.say(tr("Profile '{0}' was loaded.", profile.name))

    def _on_delete_profile(self, _event: wx.CommandEvent) -> None:
        name = self.profile_name.GetValue().strip()
        if not name:
            self.status.say(tr("Choose a saved profile first."))
            return
        if not confirm(self, tr("Delete the saved profile '{0}'? Queue jobs and exported files are "
                                "not affected.", name)):
            return
        self._profiles.delete(name)
        self._refresh()
        self.status.say(tr("Profile deleted."))

    def _on_browse(self, _event: wx.CommandEvent) -> None:
        with wx.DirDialog(self, tr("Choose Output Folder")) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self.output_box.SetValue(dialog.GetPath())

    def _on_start(self, _event: wx.CommandEvent) -> None:
        if self._thread is not None:
            return
        if not any(job.status != DONE for job in self._queue.jobs):
            self.status.say(tr("Add at least one unfinished document to the queue."))
            return
        formats = self._formats()
        if not formats:
            self.status.say(tr("Choose at least one export format."))
            return
        output_text = self.output_box.GetValue().strip()
        if not output_text:
            self.status.say(tr("Choose an output folder first."))
            return
        try:
            output = automation.ensure_output_folder(Path(output_text))
        except automation.AutomationError as error:
            self.status.say(str(error), speak=False)
            return
        profile = self._profile()
        self._token = CancellationToken()
        self._pause.clear()
        self.start_button.Enable(False)
        self.pause_button.Enable(True)
        self.cancel_button.Enable(True)
        for control in (self.add_files_button, self.add_folder_button, self.remove_button,
                        self.clear_finished_button, self.up_button, self.down_button):
            control.Enable(False)
        self.progress.SetValue(0)
        self.status.say(tr("Advanced batch started."))
        self._engine = PaddleEngine()
        thread = threading.Thread(target=self._work, args=(output, profile), name="TextBridgeProBatch",
                                  daemon=True)
        self._thread = thread
        thread.start()

    def _work(self, output: Path, profile: BatchProfile) -> None:
        try:
            assert self._engine is not None and self._token is not None
            runner = AdvancedBatchRunner(self._engine, output, profile,
                                         message_language=self._message_language,
                                         pause_event=self._pause)
            report = runner.run(self._queue, self._token,
                                on_item=lambda job: call_after_if_alive(self, self._on_item, job),
                                progress=lambda progress: call_after_if_alive(self, self._on_progress, progress))
            call_after_if_alive(self, self._finished, report, None)
        except OperationCancelled:
            call_after_if_alive(self, self._finished, None, "cancelled")
        except Exception as error:  # noqa: BLE001 - report without crashing the window
            call_after_if_alive(self, self._finished, None, str(error))
        finally:
            if self._engine is not None:
                self._engine.close()

    def _on_item(self, job: QueueJob) -> None:
        self._refresh()
        self.status.say(f"{status_label(job.status)}: {job.path.name}" + (f" - {job.error}" if job.error else ""))

    def _on_progress(self, progress) -> None:
        self.progress.SetValue(int(progress.percent))

    def _finished(self, report, error: Optional[str]) -> None:
        self._thread = None
        self._token = None
        self.pause_button.Enable(False)
        self.pause_button.SetLabel(tr("Pause"))
        self.cancel_button.Enable(False)
        self.close_button.Enable(True)
        self.start_button.Enable(True)
        for control in (self.add_files_button, self.add_folder_button, self.remove_button,
                        self.clear_finished_button, self.up_button, self.down_button):
            control.Enable(True)
        self._refresh()
        if error == "cancelled":
            self.progress.SetValue(0)
            self.status.say(tr("The queue was stopped. Finished files and checkpoints were kept."))
            return
        if error:
            self.status.say(tr("The queue stopped: {0}", error), speak=False)
            notify(self, tr("The queue stopped: {0}", error))
            return
        self.progress.SetValue(100)
        self._last_report = report.report_path
        self.report_button.Enable(report.report_path is not None)
        self.status.say(tr("Queue finished. {0} completed, {1} failed. Report: {2}", report.done,
                           report.failed, report.report_path or tr("not saved")))

    def _on_report(self, _event: wx.CommandEvent) -> None:
        try:
            text = self._last_report.read_text(encoding="utf-8-sig") if self._last_report else ""
        except OSError:
            text = ""
        if not text:
            self.status.say(tr("There is no batch report to read yet. Run the queue first."))
            return
        show_report(self, self.announcer, tr("Advanced Batch Report"), text)

    def _on_open_folder(self, _event: wx.CommandEvent) -> None:
        _open_folder(self.output_box.GetValue().strip(), self.status)

    def _on_pause(self, _event: wx.CommandEvent) -> None:
        if self._pause.is_set():
            self._pause.clear()
            self.pause_button.SetLabel(tr("Pause"))
            self.status.say(tr("The queue will continue."))
        else:
            self._pause.set()
            self.pause_button.SetLabel(tr("Resume"))
            self.status.say(tr("The queue will pause after the current page."))

    def _on_cancel(self, _event: wx.CommandEvent) -> None:
        if self._token is not None:
            self._token.cancel()
            self.status.say(tr("Stopping the queue. Finished files are kept."))

    def _on_close(self, _event: wx.CommandEvent) -> None:
        if self._thread is not None:
            if not confirm(self, tr("Stop the queue and close? Finished files are kept.")):
                return
            if self._token is not None:
                self._token.cancel()
        self.EndModal(wx.ID_CANCEL)


class FolderMonitorDialog(AccessibleDialog):
    """Watches chosen folders and sends each new stable document through the advanced queue."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer,
                 message_language: Optional[str] = None) -> None:
        super().__init__(parent, tr("Watch Folders"), announcer)
        self._message_language = message_language
        self._token: Optional[CancellationToken] = None
        self._thread: Optional[threading.Thread] = None
        self._monitor: Optional[FolderMonitor] = None
        panel = wx.Panel(self)
        folders_label = _label(panel, tr("Watched folders"))
        self.folder_list = _list(panel, tr("Watched folders"), 130)
        folder_buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.add_folder_button = _button(panel, tr("Add Folder..."))
        self.remove_folder_button = _button(panel, tr("Remove Folder"))
        self.reset_button = _button(panel, tr("Reset Seen Files..."))
        for control in (self.add_folder_button, self.remove_folder_button, self.reset_button):
            folder_buttons.Add(control, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 6)
        output_label = _label(panel, tr("Output folder"))
        output_row = wx.BoxSizer(wx.HORIZONTAL)
        self.output_box = wx.TextCtrl(panel)
        set_accessible_name(self.output_box, tr("Output folder"))
        self.browse_button = _button(panel, tr("Choose Output Folder..."))
        output_row.Add(self.output_box, 1, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        output_row.Add(self.browse_button, 0, wx.ALIGN_CENTER_VERTICAL)
        options_label = _label(panel, tr("Monitor options"))
        options_row = wx.BoxSizer(wx.HORIZONTAL)
        self.settle_label = wx.StaticText(panel, label=tr("Settle seconds"))
        self.settle = wx.SpinCtrl(panel, min=0, max=3600, initial=10)
        set_accessible_name(self.settle, tr("Settle seconds"))
        self.interval_label = wx.StaticText(panel, label=tr("Scan interval seconds"))
        self.interval = wx.SpinCtrl(panel, min=5, max=3600, initial=30)
        set_accessible_name(self.interval, tr("Scan interval seconds"))
        self.recursive_check = wx.CheckBox(panel, label=tr("Include subfolders"))
        set_accessible_name(self.recursive_check, self.recursive_check.GetLabel())
        self.recursive_check.SetValue(True)
        for control in (self.settle_label, self.settle, self.interval_label, self.interval,
                        self.recursive_check):
            options_row.Add(control, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        activity_label = _label(panel, tr("Activity log"))
        self.activity = _list(panel, tr("Activity log"), 180)
        self.summary = make_read_only_box(panel, tr("Monitoring summary"), "", lines=3)
        self.status = StatusBox(panel, announcer)
        self.start_button = _button(panel, tr("Start Monitoring"))
        self.cancel_button = _button(panel, tr("Stop Monitoring"))
        self.open_folder_button = _button(panel, tr("Open Output Folder"))
        self.close_button = _button(panel, tr("Close"))
        self.cancel_button.Enable(False)
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.AddMany([
            (folders_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.folder_list, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
            (folder_buttons, 0, wx.LEFT | wx.RIGHT, 8),
            (output_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (output_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
            (options_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (options_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
            (activity_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8),
            (self.activity, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
            (self.summary, 0, wx.EXPAND | wx.ALL, 8),
            (self.status.control, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8),
        ])
        actions = wx.BoxSizer(wx.HORIZONTAL)
        for control in (self.start_button, self.cancel_button, self.open_folder_button,
                        self.close_button):
            actions.Add(control, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 8)
        sizer.Add(actions, 0, wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(820, 720))
        self.set_first_control(self.folder_list)
        self.add_folder_button.Bind(wx.EVT_BUTTON, self._on_add_folder)
        self.remove_folder_button.Bind(wx.EVT_BUTTON, self._on_remove_folder)
        self.reset_button.Bind(wx.EVT_BUTTON, self._on_reset)
        self.browse_button.Bind(wx.EVT_BUTTON, self._on_browse)
        self.start_button.Bind(wx.EVT_BUTTON, self._on_start)
        self.cancel_button.Bind(wx.EVT_BUTTON, self._on_cancel)
        self.close_button.Bind(wx.EVT_BUTTON, self._on_close)
        self.open_folder_button.Bind(wx.EVT_BUTTON, self._on_open_folder)
        self.output_box.SetValue(str(Path.home() / "Documents" / "TextBridge monitored output"))
        self._folders: list[Path] = []
        self._load_saved_choices()
        self._refresh_summary()
        # Show what happened in earlier sessions, so the result of unattended work can be read.
        recent = FolderMonitor(MonitorOptions(), default_state_path(),
                               default_log_path()).recent_activity(20)
        if recent:
            self.activity.Set(recent)

    def _load_saved_choices(self) -> None:
        """Brings back the folders and options of the last session. Monitoring is not started."""
        saved = load_monitor_settings()
        self._folders = [Path(item) for item in saved.get("folders", []) if Path(item).is_dir()]
        if saved.get("output"):
            self.output_box.SetValue(saved["output"])
        self.settle.SetValue(saved.get("settle_seconds", 10))
        self.interval.SetValue(saved.get("interval_seconds", 30))
        self.recursive_check.SetValue(saved.get("recursive", True))

    def _save_choices(self) -> None:
        save_monitor_settings({
            "folders": [str(path) for path in self._folders],
            "output": self.output_box.GetValue().strip(),
            "settle_seconds": max(0, self.settle.GetValue()),
            "interval_seconds": max(5, self.interval.GetValue()),
            "recursive": self.recursive_check.GetValue(),
        })

    def _on_open_folder(self, _event: wx.CommandEvent) -> None:
        _open_folder(self.output_box.GetValue().strip(), self.status)

    def _refresh_summary(self) -> None:
        options = MonitorOptions(tuple(self._folders), (Path(self.output_box.GetValue()),),
                                 self.recursive_check.GetValue(),
                                 max(0, self.settle.GetValue()))
        self.summary.ChangeValue(tr("Watching {0} folder(s). A file is processed after it has not "
                                    "changed for {1} second(s). Output folders are excluded.",
                                    len(self._folders), options.settle_seconds))
        self.folder_list.Set([str(path) for path in self._folders])

    def _on_add_folder(self, _event: wx.CommandEvent) -> None:
        with wx.DirDialog(self, tr("Add Watched Folder")) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                path = Path(dialog.GetPath()).resolve()
                if path not in self._folders:
                    self._folders.append(path)
                self._refresh_summary()
                self.status.say(tr("Watching {0}.", path))

    def _on_remove_folder(self, _event: wx.CommandEvent) -> None:
        index = self.folder_list.GetSelection()
        if index != wx.NOT_FOUND and index < len(self._folders):
            del self._folders[index]
            self._refresh_summary()

    def _on_reset(self, _event: wx.CommandEvent) -> None:
        if not confirm(self, tr("Forget every file already seen? Documents that are still in the "
                                "watched folders will be processed again. No source file is "
                                "changed or deleted.")):
            return
        FolderMonitor(MonitorOptions(tuple(self._folders)),
                      default_state_path(), default_log_path()).reset()
        self.status.say(tr("Seen files were reset."))

    def _on_browse(self, _event: wx.CommandEvent) -> None:
        with wx.DirDialog(self, tr("Choose Output Folder")) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self.output_box.SetValue(dialog.GetPath())
                self._refresh_summary()

    def _on_start(self, _event: wx.CommandEvent) -> None:
        if self._thread is not None:
            return
        if not self._folders:
            self.status.say(tr("Add at least one folder to watch."))
            return
        output_text = self.output_box.GetValue().strip()
        if not output_text:
            self.status.say(tr("Choose an output folder first."))
            return
        try:
            output = automation.ensure_output_folder(Path(output_text), self._folders)
        except automation.AutomationError as error:
            self.status.say(str(error), speak=False)
            return
        options = MonitorOptions(tuple(self._folders), (output,),
                                 self.recursive_check.GetValue(),
                                 max(0, self.settle.GetValue()))
        self._monitor = FolderMonitor(options, default_state_path(), default_log_path())
        self._token = CancellationToken()
        self.start_button.Enable(False)
        self.cancel_button.Enable(True)
        self._save_choices()
        self.status.say(tr("Monitoring started. New stable documents will be processed into {0}.",
                           output))
        self._thread = threading.Thread(target=self._work,
                                        args=(output, options, max(5, self.interval.GetValue())),
                                        name="TextBridgeMonitor", daemon=True)
        self._thread.start()

    def _work(self, output: Path, options: MonitorOptions, interval: int) -> None:
        try:
            assert self._monitor is not None and self._token is not None
            while True:
                self._token.raise_if_cancelled()
                new_files = self._monitor.scan(self._token)
                if new_files:
                    call_after_if_alive(self, self._activity, tr("{0} new document(s) found.", len(new_files)))
                    profile = BatchProfile(formats=("txt", "docx"))
                    report = automation.batch_run(new_files, output, profile, token=self._token)
                    automation.mark_monitor_results(self._monitor, new_files, report)
                    call_after_if_alive(self, self._activity, tr("Processed {0} document(s). Report: {1}",
                                                    len(new_files), report.report_path or
                                                    tr("not saved")))
                self._token.wait(max(5, interval))
        except OperationCancelled:
            call_after_if_alive(self, self._finished, "cancelled")
        except Exception as error:  # noqa: BLE001 - report without crashing the window
            call_after_if_alive(self, self._finished, str(error))

    def _activity(self, message: str) -> None:
        self.status.say(message)
        self.activity.Append(message)
        self.activity.SetSelection(self.activity.GetCount() - 1)

    def _finished(self, error: Optional[str]) -> None:
        self._thread = None
        self._token = None
        self.start_button.Enable(True)
        self.cancel_button.Enable(False)
        self.close_button.Enable(True)
        if error == "cancelled":
            self.status.say(tr("Monitoring stopped. No source file was changed."))
        else:
            self.status.say(str(error), speak=False)

    def _on_cancel(self, _event: wx.CommandEvent) -> None:
        if self._token is not None:
            self._token.cancel()
            self.status.say(tr("Stopping monitoring after the current scan."))

    def _on_close(self, _event: wx.CommandEvent) -> None:
        if self._thread is not None:
            if not confirm(self, tr("Stop monitoring and close? No source file is changed.")):
                return
            if self._token is not None:
                self._token.cancel()
        self._save_choices()
        self.EndModal(wx.ID_CANCEL)


def show_structure(parent: Optional[wx.Window], announcer: Announcer,
                   document: RecognitionDocument) -> Optional[str]:
    dialog = StructureDialog(parent, announcer, document)
    try:
        return dialog.result_text if dialog.ShowModal() == wx.ID_OK else None
    finally:
        dialog.Destroy()


def show_tables(parent: Optional[wx.Window], announcer: Announcer,
                document: RecognitionDocument, title: str = "") -> Optional[str]:
    dialog = TablesDialog(parent, announcer, document, title)
    try:
        return dialog.result_text if dialog.ShowModal() == wx.ID_OK else None
    finally:
        dialog.Destroy()


def show_proofreading(parent: Optional[wx.Window], announcer: Announcer, text: str,
                      document: Optional[RecognitionDocument] = None,
                      options: Optional[ProofreadingOptions] = None) -> Optional[str]:
    dialog = ProofreadingDialog(parent, announcer, text, document, options)
    try:
        return dialog.result_text if dialog.ShowModal() == wx.ID_OK else None
    finally:
        dialog.Destroy()


def show_translation(parent: Optional[wx.Window], announcer: Announcer,
                     text: str) -> Optional[str]:
    dialog = TranslationDialog(parent, announcer, text)
    try:
        return dialog.result_text if dialog.ShowModal() == wx.ID_OK else None
    finally:
        dialog.Destroy()


def show_advanced_batch(parent: Optional[wx.Window], announcer: Announcer,
                        initial_paths: Optional[list[Path]] = None,
                        message_language: Optional[str] = None) -> None:
    dialog = AdvancedBatchDialog(parent, announcer, initial_paths, message_language)
    try:
        dialog.ShowModal()
    finally:
        dialog.Destroy()


def show_folder_monitor(parent: Optional[wx.Window], announcer: Announcer,
                        message_language: Optional[str] = None) -> None:
    dialog = FolderMonitorDialog(parent, announcer, message_language)
    try:
        dialog.ShowModal()
    finally:
        dialog.Destroy()

class ReportDialog(AccessibleDialog):
    """Shows a long, read-only report (verification, accessibility or diagnostics) accessibly."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer, title: str,
                 text: str) -> None:
        super().__init__(parent, title, announcer)
        panel = wx.Panel(self)
        self.report = make_read_only_box(panel, title, text, lines=22, monospace=True)
        self.status = StatusBox(panel, announcer)
        self.close_button = _button(panel, tr("Close"))
        self.close_button.SetId(wx.ID_OK)
        self.SetEscapeId(wx.ID_OK)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(self.report, 1, wx.EXPAND | wx.ALL, 8)
        sizer.Add(self.status.control, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        actions = wx.BoxSizer(wx.HORIZONTAL)
        actions.Add(self.close_button, 0, wx.ALL, 8)
        sizer.Add(actions, 0, wx.ALIGN_RIGHT)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(760, 620))
        self.set_first_control(self.report)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_OK))
        self.status.say(tr("{0} is ready. Read the report, then close this window.", title))


class LanguageProfileDialog(AccessibleDialog):
    """Detects the scripts in the recognized text and chooses recognition languages."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer, text: str,
                 current: str) -> None:
        super().__init__(parent, tr("Recognition Language Profile"), announcer)
        self._selected = current or "ara+eng+fra"
        counts = detect_languages(text)
        self._choices = (("ara", tr("Arabic")), ("eng", tr("English")), ("fra", tr("French")))
        panel = wx.Panel(self)
        found_label = _label(panel, tr("Languages found in the recognized text"))
        self.detected = make_read_only_box(
            panel, tr("Languages found in the recognized text"),
            tr("Arabic lines: {0}; English lines: {1}; French lines: {2}; unclear lines: {3}.",
               counts.get("ar", 0), counts.get("en", 0), counts.get("fr", 0),
               counts.get("unknown", 0)), lines=3)
        next_label = _label(panel, tr("Use these recognition languages next time"))
        self.checks: dict[str, wx.CheckBox] = {}
        check_sizer = wx.BoxSizer(wx.VERTICAL)
        for code, label in self._choices:
            check = wx.CheckBox(panel, label=label)
            set_accessible_name(check, label)
            check.SetValue(code in self._selected.split("+"))
            self.checks[code] = check
            check_sizer.Add(check, 0, wx.TOP, 6)
        self._suggested = language_profile(text)
        self.suggestion = wx.StaticText(panel, label=tr("Suggested profile: {0}", self._suggested))
        self.suggestion.Wrap(620)
        self.status = StatusBox(panel, announcer)
        self.detected_button = _button(panel, tr("Select Suggested Profile"))
        self.ok_button = _button(panel, tr("Use These Languages"))
        self.cancel_button = _button(panel, tr("Cancel"))
        self.cancel_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(found_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.detected, 0, wx.EXPAND | wx.ALL, 8)
        sizer.Add(next_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(check_sizer, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.suggestion, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.status.control, 0, wx.EXPAND | wx.ALL, 8)
        actions = wx.BoxSizer(wx.HORIZONTAL)
        for control in (self.detected_button, self.ok_button, self.cancel_button):
            actions.Add(control, 0, wx.RIGHT | wx.BOTTOM, 8)
        sizer.Add(actions, 0, wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(700, 440))
        self.set_first_control(self.detected)
        self.detected_button.Bind(wx.EVT_BUTTON, self._on_suggest)
        self.ok_button.Bind(wx.EVT_BUTTON, self._on_ok)
        self.cancel_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))

    def _on_suggest(self, _event: wx.CommandEvent) -> None:
        for code, check in self.checks.items():
            check.SetValue(code in self._suggested.split("+"))
        self.status.say(tr("The suggested language profile was selected. Choose Use These "
                           "Languages to keep it."))

    def _on_ok(self, _event: wx.CommandEvent) -> None:
        chosen = [code for code, check in self.checks.items() if check.GetValue()]
        if not chosen:
            self.status.say(tr("Choose at least one recognition language."))
            return
        self._selected = "+".join(chosen)
        self.EndModal(wx.ID_OK)

    def languages(self) -> str:
        return self._selected


class LargeDocumentDialog(AccessibleDialog):
    """Checks disk space, temporary usage and the checkpoints used by a long job."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer,
                 pages: int, dpi: int = 300) -> None:
        super().__init__(parent, tr("Large Document Workspace"), announcer)
        self._pages = max(1, int(pages))
        self._dpi = max(72, int(dpi))
        panel = wx.Panel(self)
        self.summary = make_read_only_box(panel, tr("Workspace summary"), "", lines=10)
        self.status = StatusBox(panel, announcer)
        self.refresh_button = _button(panel, tr("Check Again"))
        self.cleanup_button = _button(panel, tr("Clean Old Temporary Files"))
        self.close_button = _button(panel, tr("Close"))
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(self.summary, 1, wx.EXPAND | wx.ALL, 8)
        sizer.Add(self.status.control, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        actions = wx.BoxSizer(wx.HORIZONTAL)
        for control in (self.refresh_button, self.cleanup_button, self.close_button):
            actions.Add(control, 0, wx.RIGHT | wx.BOTTOM, 8)
        sizer.Add(actions, 0, wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(720, 480))
        self.set_first_control(self.summary)
        self.refresh_button.Bind(wx.EVT_BUTTON, lambda _e: self._refresh(True))
        self.cleanup_button.Bind(wx.EVT_BUTTON, self._on_cleanup)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))
        self._refresh(False)

    def _refresh(self, announce: bool) -> None:
        space = check_disk_space(temp_dir(), self._pages, self._dpi)
        count, size = temp_usage()
        lines = [
            tr("Pages to estimate: {0}. Resolution: {1} dpi.", self._pages, self._dpi),
            space.message(),
            tr("Temporary folder: {0}", space.folder),
            tr("Temporary files: {0}, using {1} MB.", count, size // (1024 * 1024)),
            tr("Checkpoints: {0}", checkpoint_folder()),
            "",
            peak_memory_hint(self._pages, self._dpi),
            tr("Only files TextBridge created and that are older than one day can be removed. "
               "Source documents, checkpoints and exported files are never touched."),
        ]
        self.summary.ChangeValue("\n".join(lines))
        if announce:
            self.status.say(space.message())

    def _on_cleanup(self, _event: wx.CommandEvent) -> None:
        if not confirm(self, tr("Delete temporary files that TextBridge created and that are "
                                "older than one day? Source documents are never touched.")):
            return
        freed = cleanup_temp()
        self._refresh(False)
        self.status.say(tr("{0} MB of old temporary files were removed.", freed // (1024 * 1024)))


def show_report(parent: Optional[wx.Window], announcer: Announcer, title: str,
                text: str) -> None:
    dialog = ReportDialog(parent, announcer, title, text)
    try:
        dialog.ShowModal()
    finally:
        dialog.Destroy()


def show_language_profile(parent: Optional[wx.Window], announcer: Announcer, text: str,
                          current: str) -> Optional[str]:
    dialog = LanguageProfileDialog(parent, announcer, text, current)
    try:
        return dialog.languages() if dialog.ShowModal() == wx.ID_OK else None
    finally:
        dialog.Destroy()


def show_large_documents(parent: Optional[wx.Window], announcer: Announcer, pages: int,
                         dpi: int = 300) -> None:
    dialog = LargeDocumentDialog(parent, announcer, pages, dpi)
    try:
        dialog.ShowModal()
    finally:
        dialog.Destroy()
