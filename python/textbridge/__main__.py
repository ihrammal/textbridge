"""Starts TextBridge:  python -m textbridge"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Iterable, Sequence

import wx

from . import i18n
from .a11y import Announcer
from .credentials import migrate_legacy_keys
from .licensing import set_locked_message_handler
from .settings import Settings
from .ui.license_dialogs import show_feature_locked
from .ui.main_frame import MainFrame


def startup_paths(argv: Iterable[str] | None = None) -> list[Path]:
    """Return document paths passed by "Open with" or typed after TextBridge.exe.

    Switches such as -psn_... (which macOS may add) are ignored. The window opens the first
    document; the rest stay available to a later session rather than being merged silently.
    """
    values = sys.argv[1:] if argv is None else list(argv)
    return [Path(value) for value in values if value and not value.startswith("-")]


def main() -> int:
    paths = startup_paths()
    settings = Settings()
    # Copy any Clear Read / Accessible OCR Studio keys into Credential Manager before the main
    # window can read them. Failure never stops the app or blocks offline OCR.
    migrate_legacy_keys(settings)
    i18n.configure(str(settings.get("InterfaceLanguage") or "auto"))
    app = wx.App(False)
    announcer = Announcer()
    frame = MainFrame(settings, announcer)
    # Pro features call require_pro(); this shows the accessible "Pro feature" message for them.
    set_locked_message_handler(lambda feature: show_feature_locked(frame, announcer, feature))
    frame.Show()
    if paths:
        # An "Open with" invocation must show the document, not an empty window. Defer the open
        # until the main loop is running: a missing or unsupported file shows a message box, and
        # opening a modal before MainLoop() can leave the process with no visible window.
        wx.CallAfter(frame.open_path, paths[0])
    frame.check_updates_on_startup()
    app.MainLoop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
