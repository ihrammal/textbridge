"""Screen reader support shared by every window.

What is here
  Announcer           speaks status messages through the running screen reader (NVDA, JAWS and others)
  set_accessible_name gives a control a name that screen readers speak
  make_status_box     a read-only, focusable text area that keeps every message on screen
  AccessibleDialog    a dialog that moves focus to its first control and gives focus back when closed
  show_modal          opens a dialog from the main window and returns focus afterwards

Why this design: wxPython uses real Windows controls, so menus, buttons and text boxes work with
NVDA, JAWS and Narrator like any Windows program. Every message is also written into a normal
focusable text area, so it is never lost if speech is missed or no screen reader is running.
"""

from __future__ import annotations

import os
from typing import Callable, Optional

import wx

from .i18n import is_arabic, tr


class Announcer:
    """Sends short messages to the screen reader that is running, if any.

    Speech uses the prismatoid library, which talks to NVDA, JAWS and other screen readers.
    It never speaks through the plain Windows voice when no screen reader is running, so a
    sighted user without a screen reader is not surprised by speech. Set the environment
    variable TEXTBRIDGE_NO_SPEECH to 1 to switch speech off (the tests do this).
    """

    def __init__(self, enabled: Optional[bool] = None) -> None:
        self._backend = None
        self._enabled = (os.environ.get("TEXTBRIDGE_NO_SPEECH") != "1") if enabled is None else enabled
        self._tried = False

    @property
    def backend_name(self) -> str:
        self._connect()
        return getattr(self._backend, "name", "") if self._backend is not None else ""

    def _connect(self) -> None:
        if self._tried or not self._enabled:
            return
        self._tried = True
        try:
            import prism
            context = prism.Context()
            self._context = context  # keep the context alive as long as the backend is used
            backend = context.acquire_best()
            if "SAPI" in str(backend.name).upper():
                backend = None
            self._backend = backend
        except Exception:  # speech is a bonus; the text area always has the message
            self._backend = None

    def announce(self, text: str, interrupt: bool = False) -> bool:
        """Speaks the text. Returns False when no screen reader took it."""
        if not text or not self._enabled:
            return False
        self._connect()
        if self._backend is None:
            return False
        try:
            self._backend.output(text.replace("\x00", ""), interrupt)
            return True
        except Exception:
            self._backend = None
            return False


class _NameAccessible(wx.Accessible):
    """Reports a fixed accessible name for a control to screen readers."""

    def __init__(self, window: wx.Window, name: str) -> None:
        super().__init__(window)
        self._name = name

    def GetName(self, childId):  # noqa: N802 - wxPython naming
        if childId == 0:
            return wx.ACC_OK, self._name
        return wx.ACC_NOT_IMPLEMENTED, ""


def set_accessible_name(window: wx.Window, name: str) -> None:
    """Gives the control a name a screen reader speaks, and a matching wx name for tests."""
    window.SetName(name)
    accessible = _NameAccessible(window, name)
    window.SetAccessible(accessible)
    window._tb_accessible = accessible  # the window does not keep the object alive by itself


def accessible_name(window: wx.Window) -> str:
    return getattr(getattr(window, "_tb_accessible", None), "_name", "") or window.GetLabel() or ""


def make_label(parent: wx.Window, text: str) -> wx.StaticText:
    """A visible label. Create it right before the control it describes, so Windows pairs them."""
    return wx.StaticText(parent, label=text)


def make_read_only_box(parent: wx.Window, name: str, text: str, lines: int = 4, monospace: bool = False) -> wx.TextCtrl:
    """A read-only text area: focusable, selectable, copyable, and Tab moves on (Tab is never trapped)."""
    box = wx.TextCtrl(parent, value=text, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_WORDWRAP | wx.TE_NOHIDESEL)
    set_accessible_name(box, name)
    height = box.GetCharHeight() * (lines + 1) + 8
    box.SetMinSize(wx.Size(420, height))
    if monospace:
        font = wx.Font(wx.FontInfo(box.GetFont().GetPointSize()).FaceName("Consolas"))
        box.SetFont(font)
    return box


class StatusBox:
    """A focusable text area that keeps the latest status message, and announces each new one."""

    def __init__(self, parent: wx.Window, announcer: Announcer, name: Optional[str] = None) -> None:
        self.announcer = announcer
        self.control = make_read_only_box(parent, name or tr("Status"), tr("No new messages."), lines=2)

    def say(self, message: str, interrupt: bool = False, speak: bool = True) -> None:
        """Shows the message in the text area and tells MSAA the name changed.

        It also speaks the message, unless speak is False because a message box will read it.
        """
        self.control.ChangeValue(message)
        try:
            wx.Accessible.NotifyEvent(0x800C, self.control, wx.OBJID_CLIENT, 0)  # EVENT_OBJECT_NAMECHANGE
        except Exception:
            pass
        if speak:
            self.announcer.announce(message, interrupt)


class AccessibleDialog(wx.Dialog):
    """A dialog that follows the rules for keyboard and screen reader users.

    Focus moves to the first control when it opens, focus goes back to the control that had it
    before when it closes, Escape closes it, and it follows the interface direction.
    """

    def __init__(self, parent: Optional[wx.Window], title: str, announcer: Announcer) -> None:
        super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.announcer = announcer
        self._previous_focus: Optional[wx.Window] = None
        self._first_control: Optional[wx.Window] = None
        self.SetLayoutDirection(wx.Layout_RightToLeft if is_arabic() else wx.Layout_LeftToRight)
        self.Bind(wx.EVT_SHOW, self._on_show)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)

    def set_first_control(self, control: wx.Window) -> None:
        self._first_control = control

    def _on_show(self, event: wx.ShowEvent) -> None:
        if event.IsShown():
            if self._previous_focus is None:
                self._previous_focus = wx.Window.FindFocus()
            if self._first_control is not None:
                wx.CallAfter(self._focus_first)
        event.Skip()

    def _focus_first(self) -> None:
        if self._first_control is not None and self:
            self._first_control.SetFocus()

    def _escape_button(self) -> Optional[wx.Window]:
        """The button that Escape stands for: the dialog's Close or Cancel button."""
        escape_id = self.GetEscapeId()
        if escape_id in (wx.ID_ANY, wx.ID_NONE):
            escape_id = wx.ID_CANCEL
        button = self.FindWindow(escape_id)
        return button if isinstance(button, wx.Button) else None

    def _on_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() != wx.WXK_ESCAPE:
            event.Skip()
            return
        # Escape must do exactly what the Close button does. A dialog that is running a job
        # asks before stopping it there; ending the dialog directly would leave the job running
        # unseen in the background.
        button = self._escape_button()
        if button is not None:
            if button.IsEnabled():
                click = wx.CommandEvent(wx.wxEVT_BUTTON, button.GetId())
                click.SetEventObject(button)
                if button.GetEventHandler().ProcessEvent(click):
                    return
            else:
                return  # closing is switched off while the dialog is busy
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()

    def _on_close(self, event: wx.CloseEvent) -> None:
        button = self._escape_button()
        if button is not None and not button.IsEnabled() and event.CanVeto():
            event.Veto()  # the same rule as Escape, for Alt+F4 and the title bar button
            return
        self._restore_focus()
        event.Skip()

    def _restore_focus(self) -> None:
        previous = self._previous_focus
        if previous is not None:
            wx.CallAfter(lambda: previous.SetFocus() if previous and previous.IsShownOnScreen() else None)

    def Destroy(self) -> bool:  # noqa: N802 - wxPython naming
        self._tb_closed = True  # late results from worker threads are dropped from now on
        return super().Destroy()

    def ShowModal(self) -> int:  # noqa: N802 - wxPython naming
        self._previous_focus = wx.Window.FindFocus()
        result = super().ShowModal()
        self._restore_focus()
        return result


def call_after_if_alive(window: wx.Window, function: Callable, *args) -> None:
    """Queues a call for the window thread, and drops it when the window was closed meanwhile.

    Worker threads report back with this. A plain wx.CallAfter would run the call against a
    destroyed dialog when the person closed it before the work finished.
    """
    def run() -> None:
        # A destroyed window is false. A dialog that was closed is destroyed a moment later, so
        # it is marked as closed and left alone from then on.
        if window and not getattr(window, "_tb_closed", False):
            function(*args)

    try:
        wx.CallAfter(run)
    except Exception:  # the application is shutting down
        pass


def show_modal(dialog: AccessibleDialog, on_closed: Optional[Callable[[], None]] = None) -> int:
    """Shows a dialog, makes sure it is destroyed, and puts focus back where it was."""
    try:
        return dialog.ShowModal()
    finally:
        dialog.Destroy()
        if on_closed is not None:
            on_closed()


def confirm(parent: Optional[wx.Window], message: str, title: str = "TextBridge") -> bool:
    """A Yes/No question in a standard message box, which screen readers announce automatically."""
    box = wx.MessageDialog(parent, message, tr(title), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION)
    box.SetYesNoLabels(tr("Yes"), tr("No"))
    try:
        return box.ShowModal() == wx.ID_YES
    finally:
        box.Destroy()


def translate_buttons(dialog: wx.Dialog) -> wx.Dialog:
    """Put a stock dialog's OK and Cancel buttons in the interface language.

    wx labels them from the Windows language, so an Arabic TextBridge on English Windows
    would otherwise read "OK" and "Cancel" in English inside an Arabic dialog.
    """
    find = getattr(dialog, "FindWindowById", None)
    if find is None:
        return dialog
    for button_id, label in ((wx.ID_OK, "OK"), (wx.ID_CANCEL, "Cancel")):
        button = find(button_id)
        if button is not None:
            button.SetLabel(tr(label))
    return dialog


def notify(parent: Optional[wx.Window], message: str, title: str = "TextBridge") -> None:
    """An OK message box, which screen readers announce automatically."""
    box = wx.MessageDialog(parent, message, tr(title), wx.OK | wx.ICON_INFORMATION)
    box.SetOKLabel(tr("OK"))
    try:
        box.ShowModal()
    finally:
        box.Destroy()
