"""The review window: uncertain words in reading order, with the line around each one."""

from __future__ import annotations

from typing import Callable, Optional

import wx

from ..a11y import AccessibleDialog, Announcer, make_label, set_accessible_name
from ..i18n import tr
from ..services.ocr_types import OcrWord


def context_for(text: str, word: OcrWord, offset: int, width: int = 60) -> str:
    start = max(0, offset - width)
    end = min(len(text), offset + len(word.text) + width)
    snippet = text[start:end].replace("\n", " ").replace("\r", " ")
    snippet = " ".join(snippet.split())
    return snippet


class ReviewDialog(AccessibleDialog):
    """Lists every word whose confidence is below the threshold and selects it in the document."""

    def __init__(self, parent: Optional[wx.Window], announcer: Announcer, text: str,
                 locations: list[tuple[OcrWord, int]], threshold: float,
                 on_select: Callable[[OcrWord, int], None]) -> None:
        super().__init__(parent, tr("Review text to check"), announcer)
        self._locations = locations
        self._on_select = on_select
        self._text = text
        panel = wx.Panel(self)
        summary = tr("{0} words are below {1} percent confidence. Choose one and press Go to text. "
                     "Edit the word in the document, then come back.", len(locations), int(threshold))
        make_label(panel, tr("Words to check"))
        self.summary = wx.TextCtrl(panel, value=summary,
                                   style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_WORDWRAP)
        set_accessible_name(self.summary, tr("Words to check"))
        self.list = wx.ListBox(panel, choices=[self._label(item, index)
                                               for index, item in enumerate(locations)],
                               style=wx.LB_SINGLE)
        set_accessible_name(self.list, tr("Words to check"))
        self.list.SetHelpText(tr("Press Enter or Go to text to move to the word in the document."))
        self.previous_button = wx.Button(panel, label=tr("Previous word"))
        self.next_button = wx.Button(panel, label=tr("Next word"))
        self.go_button = wx.Button(panel, label=tr("Go to text"))
        self.close_button = wx.Button(panel, label=tr("Close"))
        for button in (self.previous_button, self.next_button, self.go_button, self.close_button):
            set_accessible_name(button, button.GetLabel())
        self.go_button.SetDefault()
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        if locations:
            self.list.SetSelection(0)

        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(panel.GetChildren()[0], 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.summary, 0, wx.EXPAND | wx.ALL, 8)
        sizer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        row = wx.BoxSizer(wx.HORIZONTAL)
        for button in (self.previous_button, self.next_button, self.go_button, self.close_button):
            row.Add(button, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 8)
        sizer.Add(row, 0, wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(620, 460))
        self.set_first_control(self.list)

        self.previous_button.Bind(wx.EVT_BUTTON, lambda _e: self._move(-1))
        self.next_button.Bind(wx.EVT_BUTTON, lambda _e: self._move(1))
        self.go_button.Bind(wx.EVT_BUTTON, self._on_go)
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, self._on_go)
        self.list.Bind(wx.EVT_KEY_DOWN, self._on_key)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))

    def _label(self, item: tuple[OcrWord, int], index: int) -> str:
        word, offset = item
        snippet = context_for(self._text, word, offset)
        return tr("{0}. {1} — {2} percent confidence. Context: {3}",
                  index + 1, word.text, max(0, int(round(word.confidence))), snippet)

    def _move(self, step: int) -> None:
        if not self._locations:
            return
        current = self.list.GetSelection()
        current = 0 if current == wx.NOT_FOUND else current + step
        current = max(0, min(len(self._locations) - 1, current))
        self.list.SetSelection(current)
        self.list.EnsureVisible(current)

    def _on_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._on_go(event)
            return
        event.Skip()

    def _on_go(self, _event: wx.CommandEvent) -> None:
        selection = self.list.GetSelection()
        if selection == wx.NOT_FOUND or not self._locations:
            return
        word, offset = self._locations[selection]
        self._on_select(word, offset)
        self.EndModal(wx.ID_OK)


def show_review(parent: Optional[wx.Window], announcer: Announcer, text: str,
                locations: list[tuple[OcrWord, int]], threshold: float,
                on_select: Callable[[OcrWord, int], None]) -> int:
    dialog = ReviewDialog(parent, announcer, text, locations, threshold, on_select)
    try:
        return dialog.ShowModal()
    finally:
        dialog.Destroy()
