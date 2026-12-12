"""The About window: version, author, edition and remaining trial days."""

from __future__ import annotations

from typing import Optional

import wx

from .. import __version__, license_text
from ..a11y import AccessibleDialog, Announcer, make_label, make_read_only_box, set_accessible_name
from ..i18n import tr
from ..licensing import SUPPORT_EMAIL, default_service


PROJECT_URL = "https://github.com/ihrammal/textbridge"

#: (label, address) for every link button in the About window.
LINKS = (
    ("Project page on GitHub", PROJECT_URL),
    ("Email", "mailto:" + SUPPORT_EMAIL),
    ("YouTube", "https://www.youtube.com/@ihrammal"),
    ("Telegram", "https://t.me/ihrammal"),
    ("Facebook", "https://www.facebook.com/sawaaccess"),
    ("X", "https://x.com/ihrammal"),
    ("TikTok", "https://www.tiktok.com/@ihrammal"),
)


def build_details() -> str:
    """The text of the About window. A licensing fault must never break it."""
    try:
        edition = license_text.edition_text(default_service().snapshot)
    except Exception:
        edition = ""
    return "\n".join([
        "TextBridge " + __version__,
        tr("By Iman Rammal"),
        edition,
        "",
        tr("Braille Training Specialist"),
        tr("NVDA Certified Expert"),
        tr("Microsoft Word with NVDA Certified Expert"),
        tr("JAWS Certified"),
        tr("Assistive technology trainer"),
        tr("Translator / interpreter"),
        "",
        tr("Project page on GitHub") + ": " + PROJECT_URL,
        tr("Email") + ": " + SUPPORT_EMAIL,
        tr("YouTube") + ": https://www.youtube.com/@ihrammal",
        tr("Telegram") + ": https://t.me/ihrammal",
        tr("Facebook") + ": https://www.facebook.com/sawaaccess",
        tr("X") + ": https://x.com/ihrammal",
        tr("TikTok") + ": https://www.tiktok.com/@ihrammal",
    ])


class AboutDialog(AccessibleDialog):
    def __init__(self, parent: Optional[wx.Window], announcer: Announcer) -> None:
        super().__init__(parent, tr("About TextBridge"), announcer)
        panel = wx.Panel(self)
        make_label(panel, tr("Author and contact information"))
        self.details = make_read_only_box(panel, tr("Author and contact information"), build_details(), lines=14)
        self.details.SetFont(wx.Font(wx.FontInfo(12)))
        # The addresses above can be read and copied; these buttons open them.
        links_label = make_label(panel, tr("Links"))
        self.link_buttons = []
        links = wx.WrapSizer(wx.HORIZONTAL)
        for label, url in LINKS:
            button = wx.Button(panel, label=tr(label))
            set_accessible_name(button, tr(label))
            button.SetToolTip(url.replace("mailto:", ""))
            button.SetHelpText(tr("Opens {0} in your web browser or email program.", url.replace("mailto:", "")))
            button.Bind(wx.EVT_BUTTON, lambda _e, target=url: wx.LaunchDefaultBrowser(target))
            links.Add(button, 0, wx.ALL, 4)
            self.link_buttons.append(button)
        self.close_button = wx.Button(panel, id=wx.ID_CANCEL, label=tr("Close"))
        set_accessible_name(self.close_button, tr("Close"))
        self.close_button.SetDefault()
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(panel.GetChildren()[0], 0, wx.ALL, 8)
        sizer.Add(self.details, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        sizer.Add(links_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        sizer.Add(links, 0, wx.LEFT | wx.RIGHT, 4)
        sizer.Add(self.close_button, 0, wx.ALL | wx.ALIGN_RIGHT, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize(wx.Size(520, 420))
        self.set_first_control(self.details)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))
