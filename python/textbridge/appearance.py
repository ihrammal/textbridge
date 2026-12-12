"""Reading appearance: the document font, its size and the colour contrast choices.

The settings are stored in settings.json. Windows high contrast keeps priority: when the user has
high contrast turned on, the System setting follows it, and the explicit high contrast preset uses
the system colours as well.
"""

from __future__ import annotations

from typing import Iterable

import wx

# A short list of fonts that ship with Windows and cover Arabic and Latin text.
FONT_FAMILIES = (
    "Segoe UI",
    "Arial",
    "Tahoma",
    "Verdana",
    "Times New Roman",
    "Consolas",
    "Traditional Arabic",
    "Simplified Arabic",
)

# (stored value, English label). Callers translate the label before showing it.
CONTRASTS = (
    ("system", "Windows default"),
    ("white_on_black", "White on black"),
    ("black_on_white", "Black on white"),
    ("black_on_cream", "Black on cream"),
    ("yellow_on_black", "Yellow on black"),
)


def document_font(family: str, size: float, bold: bool) -> wx.Font:
    """Builds the font used by the document area."""
    info = wx.FontInfo(float(size))
    if bold:
        info = info.Bold()
    font = wx.Font(info)
    if family:
        font.SetFaceName(family)
    return font


def contrast_colours(value: str) -> tuple[wx.Colour, wx.Colour]:
    """Returns (foreground, background) for a stored reading colours value."""
    presets = {
        "white_on_black": (wx.Colour(255, 255, 255), wx.Colour(0, 0, 0)),
        "black_on_white": (wx.Colour(0, 0, 0), wx.Colour(255, 255, 255)),
        "black_on_cream": (wx.Colour(0, 0, 0), wx.Colour(255, 251, 235)),
        "yellow_on_black": (wx.Colour(255, 255, 0), wx.Colour(0, 0, 0)),
    }
    if value in presets:
        return presets[value]
    return (wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOWTEXT),
            wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOW))


def apply_document_appearance(control: wx.TextCtrl, family: str, size: float, bold: bool,
                              colours: str) -> None:
    """Applies the saved reading appearance to an editable document control."""
    control.SetFont(document_font(family, size, bold))
    foreground, background = contrast_colours(colours)
    control.SetForegroundColour(foreground)
    control.SetBackgroundColour(background)
    control.Refresh()


def contrast_index(value: str) -> int:
    for index, (stored, _label) in enumerate(CONTRASTS):
        if stored == value:
            return index
    return 0


def contrast_values() -> Iterable[str]:
    return (stored for stored, _label in CONTRASTS)
