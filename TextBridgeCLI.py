"""Console entry point for the TextBridge Pro command line.

An installed copy runs this through ``textbridge-cli.exe`` (or the ``textbridge.cmd`` wrapper).
From the repository, run ``python TextBridgeCLI.py`` or ``python -m textbridge.cli``.

The command line never opens a window and never needs wxPython.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "python"))

from textbridge.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
