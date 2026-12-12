"""Access letters for every menu item, in English and Arabic.

Most TextBridge menu labels carry a hand-picked letter ("_Open" becomes Alt+O). A
few groups had none (the Export and Document language submenus, Review) and the
Recognize menu used three letters twice, so one key press could not reach every
item. This fills those gaps after the menus are built in the interface language:

* a letter already chosen is kept, unless an earlier item in the same menu uses it;
* an item without a letter gets the first free letter of one of its words;
* in the Arabic interface the letter is Arabic, never a Latin letter of a product name.

BrailleBuddy uses the same rules, so the three programs behave alike.
"""
from __future__ import annotations

import re

import wx

_ARABIC = re.compile(r"[؀-ۿ]")
_ARABIC_ARTICLE = "ال"
#: Letters that need Shift on an Arabic keyboard, or only end words: used last.
_HARD_LETTERS = frozenset("إأآؤئءةى")


def _plain(text: str) -> str:
    return text.replace("&&", "\0").replace("&", "").replace("\0", "&&")


def _current_letter(text: str) -> str | None:
    match = re.search(r"&([^&])", text)
    return match.group(1).lower() if match else None


def _candidates(text: str, arabic: bool) -> list[int]:
    starts: list[int] = []
    at_start = True
    for index, char in enumerate(text):
        if char.isalpha():
            if at_start:
                if text.startswith(_ARABIC_ARTICLE, index) and index + 2 < len(text) and text[index + 2].isalpha():
                    starts.append(index + 2)
                starts.append(index)
            at_start = False
        else:
            at_start = True
    ordered = starts + [i for i, c in enumerate(text) if c.isalpha()]
    if arabic and _ARABIC.search(text):
        ordered = [i for i in ordered if _ARABIC.match(text[i])]
    easy = [i for i in ordered if text[i] not in _HARD_LETTERS]
    return easy + [i for i in ordered if text[i] in _HARD_LETTERS]


def _with_letter(text: str, used: set[str], arabic: bool) -> str:
    text = _plain(text)
    for index in _candidates(text, arabic):
        letter = text[index].lower()
        if letter not in used:
            used.add(letter)
            return text[:index] + "&" + text[index:]
    return text


def fill_menu(menu: wx.Menu, arabic: bool) -> None:
    """Give every item of *menu* (and of its submenus) its own letter."""
    items = [item for item in menu.GetMenuItems() if not item.IsSeparator()]
    used: set[str] = set()
    needs: list[wx.MenuItem] = []
    for item in items:
        label, _tab, accel = item.GetItemLabel().partition("\t")
        letter = _current_letter(label)
        latin_in_arabic = arabic and letter is not None and _ARABIC.search(_plain(label)) and not _ARABIC.match(letter)
        if letter is None or letter in used or latin_in_arabic:
            needs.append(item)
        else:
            used.add(letter)
    for item in needs:
        label, tab, accel = item.GetItemLabel().partition("\t")
        item.SetItemLabel(_with_letter(label, used, arabic) + tab + accel)
    for item in items:
        if item.GetSubMenu() is not None:
            fill_menu(item.GetSubMenu(), arabic)


def fill_menu_bar(bar: wx.MenuBar, arabic: bool) -> None:
    for index in range(bar.GetMenuCount()):
        fill_menu(bar.GetMenu(index), arabic)
