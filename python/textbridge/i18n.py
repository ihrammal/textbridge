"""Interface language: English and Arabic.

Texts are written in English in the code. When the interface language is Arabic, each text is
looked up in resources/ar.json. Placeholders such as {0} are filled in after the lookup, so a
translator can move them. Menu labels use an underscore before the access letter, like the
C# version; menu_label() turns it into the "&" that Windows menus use.
"""

from __future__ import annotations

import ctypes
import json
from pathlib import Path

_ARABIC: dict[str, str] = {}
_is_arabic = False


def _load() -> dict[str, str]:
    path = Path(__file__).with_name("resources") / "ar.json"
    with path.open(encoding="utf-8-sig") as handle:
        return json.load(handle)


def system_language_is_arabic() -> bool:
    """True when the Windows display language is Arabic."""
    try:
        return (ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF) == 0x01
    except (AttributeError, OSError):
        return False


def configure(interface_language: str = "auto") -> None:
    """Sets the language: "en", "ar" or "auto" (follow Windows)."""
    global _is_arabic, _ARABIC
    if not _ARABIC:
        _ARABIC = _load()
    _is_arabic = interface_language == "ar" or (interface_language == "auto" and system_language_is_arabic())


def is_arabic() -> bool:
    return _is_arabic


def tr(text: str, *values: object) -> str:
    """Translates a text, then fills in {0}, {1}... with the given values."""
    translated = _ARABIC.get(text, text) if _is_arabic else text
    return translated.format(*values) if values else translated


def menu_label(text: str) -> str:
    """Translates a menu label written with an underscore access letter and returns the Windows form."""
    translated = tr(text).replace("&", "&&")
    out, i = [], 0
    while i < len(translated):
        if translated[i] == "_":
            if i + 1 < len(translated) and translated[i + 1] == "_":
                out.append("_")
                i += 2
                continue
            out.append("&")
        else:
            out.append(translated[i])
        i += 1
    return "".join(out)


configure("en")
