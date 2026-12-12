"""Where TextBridge finds its bundled programs, help pages and sounds.

When TextBridge is installed (or built into a single program with PyInstaller) the folders
pdf, image and paddle sit next to the program. While developing, they are in the project's
runtime folder. Set the environment variable TEXTBRIDGE_HOME to use another folder.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent  # the folder that holds python/, runtime/, help/ ...


def is_frozen() -> bool:
    """True when running as an installed program built by PyInstaller."""
    return bool(getattr(sys, "frozen", False))


def install_dir() -> Path:
    """The folder that holds the pdf, image and paddle folders."""
    override = os.environ.get("TEXTBRIDGE_HOME")
    if override:
        return Path(override)
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return _PROJECT_ROOT / "runtime"


def _asset_dir(name: str) -> Path:
    override = os.environ.get("TEXTBRIDGE_HOME")
    if override:
        return Path(override) / name
    if is_frozen():
        return Path(sys.executable).resolve().parent / name
    return _PROJECT_ROOT / ("resources/sounds" if name == "sounds" else name)


def help_dir() -> Path:
    return _asset_dir("help")


def sounds_dir() -> Path:
    return _asset_dir("sounds") if (is_frozen() or os.environ.get("TEXTBRIDGE_HOME")) else _PROJECT_ROOT / "resources" / "sounds"


def pdf_tool(name: str) -> str:
    """Path of a bundled Poppler program such as pdftoppm; the bare name when it is not bundled."""
    bundled = install_dir() / "pdf" / (name + ".exe")
    return str(bundled) if bundled.exists() else name


def magick_path() -> Path:
    return install_dir() / "image" / "magick.exe"


def paddle_folder() -> Path:
    return install_dir() / "paddle"


def paddle_python() -> Path:
    return paddle_folder() / "python" / "python.exe"


def paddle_installed() -> bool:
    return paddle_python().exists()


# The Alpha is installed beside the published 1.1.0.1 build, so the two must never share
# settings, licenses or trial records. Alpha keeps its own profile and local data folders.
# The final 2.0 release sets PROFILE_FOLDER_NAME back to "TextBridge"; the documented upgrade
# then reads the old TextBridge folder once, without changing or deleting it.
PROFILE_FOLDER_NAME = "TextBridge Alpha"
LEGACY_PROFILE_FOLDER_NAME = "TextBridge"


def _roaming_root() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")


def _local_root() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")


def app_data_dir() -> Path:
    override = os.environ.get("TEXTBRIDGE_DATA_DIR")
    if override:
        return Path(override)
    return _roaming_root() / PROFILE_FOLDER_NAME


def local_data_dir() -> Path:
    override = os.environ.get("TEXTBRIDGE_LOCAL_DATA_DIR")
    if override:
        return Path(override)
    return _local_root() / PROFILE_FOLDER_NAME


def legacy_app_data_dir() -> Path:
    """The published application's profile folder. Read only, never written by the Alpha."""
    return _roaming_root() / LEGACY_PROFILE_FOLDER_NAME


def temp_dir() -> Path:
    """A private folder for temporary page images. Callers delete what they create."""
    folder = Path(os.environ.get("TEMP") or Path.home()) / "AccessibleOCRStudio"
    folder.mkdir(parents=True, exist_ok=True)
    return folder
