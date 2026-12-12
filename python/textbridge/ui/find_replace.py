"""Find and Replace for the editable document.

The window is keyboard-first: Enter searches, Tab reaches every control, Escape closes it, and the
result is reported in a focusable status area as well as spoken. Matching wraps around the end.
"""

from __future__ import annotations

import re
from typing import Optional

import wx

from ..a11y import AccessibleDialog, Announcer, StatusBox, make_label, set_accessible_name, show_modal
from ..i18n import tr


def _make_button(parent: wx.Window, label: str) -> wx.Button:
    button = wx.Button(parent, label=label)
    set_accessible_name(button, label)
    return button


class FindReplaceDialog(AccessibleDialog):
    def __init__(self, parent: Optional[wx.Window], document: wx.TextCtrl, announcer: Announcer,
                 replace: bool = False) -> None:
        super().__init__(parent, tr("Find and Replace"), announcer)
        self.document = document
        self.replace_mode = replace
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)

        self.find_label = make_label(panel, tr("Find text:"))
        self.find_box = wx.TextCtrl(panel, style=wx.TE_PROCESS_ENTER)
        set_accessible_name(self.find_box, tr("Find text"))
        self.find_box.SetHelpText(tr("Enter text to find."))

        self.replace_label = make_label(panel, tr("Replace with:"))
        self.replace_box = wx.TextCtrl(panel)
        set_accessible_name(self.replace_box, tr("Replacement text"))

        self.match_case = wx.CheckBox(panel, label=tr("Match case"))
        set_accessible_name(self.match_case, tr("Match case"))

        self.find_button = _make_button(panel, tr("Find Next"))
        self.replace_button = _make_button(panel, tr("Replace"))
        self.replace_all_button = _make_button(panel, tr("Replace All"))
        self.close_button = _make_button(panel, tr("Close"))
        self.close_button.SetId(wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)
        self.find_button.SetDefault()

        sizer.Add(self.find_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.find_box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        sizer.Add(self.replace_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.replace_box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        sizer.Add(self.match_case, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.status = StatusBox(panel, announcer)
        sizer.Add(self.status.control, 0, wx.EXPAND | wx.ALL, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        for button in (self.find_button, self.replace_button, self.replace_all_button, self.close_button):
            buttons.Add(button, 0, wx.RIGHT | wx.TOP | wx.BOTTOM, 8)
        sizer.Add(buttons, 0, wx.LEFT | wx.RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(560, 360))
        self.set_first_control(self.find_box)

        selection = document.GetStringSelection()
        if selection:
            self.find_box.SetValue(selection)
            self.find_box.SetSelection(0, len(selection))

        if not replace:
            self.replace_label.Hide()
            self.replace_box.Hide()
            self.replace_button.Hide()
            self.replace_all_button.Hide()
            sizer.Layout()
            self.SetSizerAndFit(outer)

        self.find_box.Bind(wx.EVT_TEXT_ENTER, self._on_find)
        self.find_button.Bind(wx.EVT_BUTTON, self._on_find)
        self.replace_button.Bind(wx.EVT_BUTTON, self._on_replace)
        self.replace_all_button.Bind(wx.EVT_BUTTON, self._on_replace_all)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))

    # ------------------------------------------------------------------ search

    def _needle(self) -> str:
        return self.find_box.GetValue()

    def _find_next(self, announce: bool = True) -> bool:
        needle = self._needle()
        if not needle:
            self.status.say(tr("Enter text to find."), speak=False)
            self.find_box.SetFocus()
            return False
        text = self.document.GetValue()
        start = self.document.GetInsertionPoint()
        if self.document.GetStringSelection():
            start = self.document.GetSelection()[1]
        haystack = text if self.match_case.GetValue() else text.casefold()
        target = needle if self.match_case.GetValue() else needle.casefold()
        position = haystack.find(target, start)
        if position < 0:
            position = haystack.find(target, 0)
        if position < 0:
            if announce:
                self.status.say(tr("Text not found."), speak=False)
            return False
        self.document.SetSelection(position, position + len(needle))
        self.document.ShowPosition(position)
        self.document.SetFocus()
        self.status.say(tr("Match selected in the document."), speak=False)
        return True

    # ------------------------------------------------------------------ replace

    def _selection_is_match(self, needle: str) -> bool:
        selected = self.document.GetStringSelection()
        return bool(selected) and (selected == needle if self.match_case.GetValue()
                                   else selected.casefold() == needle.casefold())

    def _on_find(self, _event: wx.CommandEvent) -> None:
        self._find_next()

    def _on_replace(self, _event: wx.CommandEvent) -> None:
        needle = self._needle()
        if not needle:
            self.status.say(tr("Enter text to find."), speak=False)
            self.find_box.SetFocus()
            return
        if not self._selection_is_match(needle):
            if not self._find_next():
                return
        start, end = self.document.GetSelection()
        self.document.Replace(start, end, self.replace_box.GetValue())
        more = self._find_next(announce=False)
        message = tr("One occurrence replaced.") if more else tr("One occurrence replaced. No further matches.")
        self.status.say(message, speak=False)

    def _on_replace_all(self, _event: wx.CommandEvent) -> None:
        needle = self._needle()
        if not needle:
            self.status.say(tr("Enter text to find."), speak=False)
            self.find_box.SetFocus()
            return
        text = self.document.GetValue()
        flags = 0 if self.match_case.GetValue() else re.IGNORECASE
        pattern = re.compile(re.escape(needle), flags)
        replacement = self.replace_box.GetValue()
        new_text, count = pattern.subn(lambda _match: replacement, text)
        if count == 0:
            self.status.say(tr("Text not found."), speak=False)
            return
        self.document.Replace(0, self.document.GetLastPosition(), new_text)
        if count == 1:
            self.status.say(tr("1 occurrence replaced."), speak=False)
        else:
            self.status.say(tr("{0} occurrences replaced.", count), speak=False)


def show_find_replace(parent: Optional[wx.Window], document: wx.TextCtrl, announcer: Announcer,
                      replace: bool = False) -> int:
    return show_modal(FindReplaceDialog(parent, document, announcer, replace))
