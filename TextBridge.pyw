"""Launches TextBridge from this repository with pythonw.exe.

The application itself lives in python/textbridge. Double-click this file, or run
``pythonw TextBridge.pyw``. An installed copy uses the ``textbridge`` command instead.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "python"))

from textbridge.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
