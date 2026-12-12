"""Language and script helpers for mixed Arabic, English and French documents.

Recognition itself is left to the OCR engine. This module only describes what was recognized:
which scripts appear, which language a line is most likely written in, and in which order the
lines of a right-to-left page should be read. It never changes recognized text; callers decide
whether to use the suggestions.

The detection is deliberately conservative. It reports "unknown" rather than guessing when a
line contains too little evidence, because a wrong automatic choice is worse for the reader
than asking for a language.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

# Arabic letters, presentation forms and supplement.
_ARABIC = ((0x0600, 0x06FF), (0x0750, 0x077F), (0x08A0, 0x08FF),
           (0xFB50, 0xFDFF), (0xFE70, 0xFEFF))
_LATIN = ((0x0041, 0x005A), (0x0061, 0x007A), (0x00C0, 0x024F),
          (0x1E00, 0x1EFF))

_FRENCH_HINTS = frozenset({
    "le", "la", "les", "un", "une", "des", "du", "de", "et", "est", "dans", "pour",
    "avec", "sur", "pas", "que", "qui", "au", "aux", "ce", "cette", "ces", "son", "sa",
    "ses", "il", "elle", "nous", "vous", "ils", "elles", "être", "avoir", "plus", "moins",
    "ainsi", "donc", "mais", "ou", "où", "très", "tout", "tous", "toute", "comme",
})
_ENGLISH_HINTS = frozenset({
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "is", "are",
    "was", "were", "be", "been", "this", "that", "these", "those", "it", "its", "as",
    "at", "by", "from", "not", "but", "if", "then", "than", "there", "their", "they",
    "we", "you", "he", "she", "his", "her", "our", "your", "will", "can", "should",
})
_FRENCH_CHARACTERS = frozenset("àâäçéèêëîïôöùûüÿœæÀÂÄÇÉÈÊËÎÏÔÖÙÛÜŸŒÆ")
_ARABIC_DIACRITICS = frozenset("\u064b\u064c\u064d\u064e\u064f\u0650\u0651\u0652\u0653"
                               "\u0654\u0655\u0670\u06d6\u06d7\u06d8\u06d9\u06da"
                               "\u06db\u06dc\u06df\u06e0\u06e1\u06e2\u06e3\u06e4"
                               "\u06e7\u06e8\u06ea\u06eb\u06ec\u06ed")

_TATWEEL = "\u0640"
_PAGE_NUMBER = re.compile(
    r"^\s*[-–—]?\s*(?:page|p\.|صفحة|الصفحة)?\s*[\d٠-٩]+(?:\s*(?:of|/|من)\s*[\d٠-٩]+)?\s*[-–—]?\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ScriptCounts:
    arabic: int = 0
    latin: int = 0
    digits: int = 0
    other: int = 0

    @property
    def letters(self) -> int:
        return self.arabic + self.latin

    @property
    def is_empty(self) -> bool:
        return self.letters == 0 and self.digits == 0


def _in_ranges(character: str, ranges: Sequence[tuple[int, int]]) -> bool:
    value = ord(character)
    return any(start <= value <= end for start, end in ranges)


def is_arabic_character(character: str) -> bool:
    return _in_ranges(character, _ARABIC)


def is_latin_character(character: str) -> bool:
    return _in_ranges(character, _LATIN)


def is_rtl_character(character: str) -> bool:
    """True for Arabic and Hebrew letters, the scripts Windows lays out right to left."""
    if is_arabic_character(character):
        return True
    value = ord(character)
    return 0x0590 <= value <= 0x05FF or 0xFB1D <= value <= 0xFDFF or 0xFE70 <= value <= 0xFEFF


def counts(text: str) -> ScriptCounts:
    arabic = latin = digits = other = 0
    for character in text:
        if is_arabic_character(character):
            arabic += 1
        elif is_latin_character(character):
            latin += 1
        elif character.isdigit() or "\u0660" <= character <= "\u0669" or "\u06f0" <= character <= "\u06f9":
            digits += 1
        elif character.isalpha():
            other += 1
    return ScriptCounts(arabic, latin, digits, other)


def dominant_script(text: str) -> str:
    """'rtl', 'ltr' or 'neutral' when there is not enough evidence."""
    value = counts(text)
    if value.arabic > value.latin:
        return "rtl"
    if value.latin > value.arabic:
        return "ltr"
    if value.arabic and value.latin:
        return "mixed"
    return "neutral"


def line_direction(text: str) -> str:
    """The direction of the first strong character, as the Unicode bidi algorithm uses it."""
    for character in text:
        if is_rtl_character(character):
            return "rtl"
        if is_latin_character(character):
            return "ltr"
    return "rtl" if counts(text).arabic else "ltr"


def detect_language(text: str) -> str:
    """'ar', 'en', 'fr' or 'unknown', from script and common function words.

    Arabic is decided by script. English and French share the Latin script, so accents and
    very common short words decide between them. A line with no useful evidence returns
    'unknown' instead of a guess.
    """
    value = counts(text)
    if value.arabic and value.arabic >= max(2, value.latin):
        return "ar"
    if value.latin == 0:
        return "unknown"
    if any(character in _FRENCH_CHARACTERS for character in text):
        return "fr"
    words = re.findall(r"[A-Za-zÀ-ÿ']+", text.lower())
    if not words:
        return "unknown"
    french = sum(1 for word in words if word in _FRENCH_HINTS)
    english = sum(1 for word in words if word in _ENGLISH_HINTS)
    if french > english:
        return "fr"
    if english > french:
        return "en"
    return "unknown"


def detect_languages(text: str) -> dict[str, int]:
    """Language counts for each non-empty line, used to describe a mixed-language document."""
    found = {"ar": 0, "en": 0, "fr": 0, "unknown": 0}
    for line in text.splitlines():
        if line.strip():
            found[detect_language(line)] += 1
    return found


def language_profile(text: str) -> str:
    """A PaddleOCR language profile such as 'ara+eng+fra' for the scripts that are present."""
    value = counts(text)
    codes: list[str] = []
    if value.arabic:
        codes.append("ara")
    if value.latin:
        # French and English share the Latin model. Keep French first when accents or words
        # clearly indicate it, because the engine still uses the order as a hint.
        if detect_language(text) == "fr":
            codes.extend(["fra", "eng"])
        else:
            codes.extend(["eng", "fra"])
    return "+".join(dict.fromkeys(codes)) or "ara+eng+fra"


def is_page_number(text: str) -> bool:
    return bool(_PAGE_NUMBER.match(text.strip()))


def normalize_arabic(text: str) -> str:
    """A matching form for Arabic: removes tatweel and diacritics and unifies alef forms.

    This is for comparing words, never for displaying or exporting them.
    """
    out: list[str] = []
    for character in text:
        if character == _TATWEEL or character in _ARABIC_DIACRITICS:
            continue
        if character in "أإآٱ":
            character = "ا"
        elif character == "ى":
            character = "ي"
        elif character == "ؤ":
            character = "و"
        elif character == "ئ":
            character = "ي"
        out.append(character)
    return "".join(out)


def normalize_for_match(text: str) -> str:
    """Case-folded text with Arabic normalization, for duplicate and dictionary comparisons."""
    return unicodedata.normalize("NFC", normalize_arabic(text)).casefold()


def reading_order(lines: Iterable, key_y=None, key_x=None, key_bottom=None) -> list:
    """Orders lines into rows and reads each row in its own direction.

    The objects may be any sequence-like item; by default line[1] is (left, top, right, bottom),
    matching OcrLine. A row is a group of lines whose vertical spans overlap. Rows are ordered
    from top to bottom. Inside a row, right-to-left rows are ordered from right to left.
    """
    items = list(lines)
    if not items:
        return []
    get_y = key_y or (lambda item: item[1][1])
    get_x = key_x or (lambda item: item[1][0])
    get_bottom = key_bottom or (lambda item: item[1][3])
    ordered = sorted(items, key=lambda item: (get_y(item), get_x(item)))
    rows: list[list] = []
    for item in ordered:
        placed = False
        for row in rows:
            top = min(get_y(member) for member in row)
            bottom = max(get_bottom(member) for member in row)
            height = max(1, bottom - top)
            overlap = min(bottom, get_bottom(item)) - max(top, get_y(item))
            if overlap >= height * 0.4:
                row.append(item)
                placed = True
                break
        if not placed:
            rows.append([item])
    result: list = []
    for row in rows:
        text = " ".join(str(getattr(member, "text", "")) for member in row).strip()
        direction = line_direction(text)
        row.sort(key=get_x, reverse=(direction == "rtl"))
        result.extend(row)
    return result


def mixed_line_segments(text: str) -> list[tuple[str, str]]:
    """Splits a line into (direction, text) runs without reordering the characters.

    A screen reader can use the runs to announce where the language changes, while the
    visible text stays exactly as recognized.
    """
    segments: list[tuple[str, str]] = []
    current = ""
    current_direction = ""
    for character in text:
        if is_rtl_character(character):
            direction = "rtl"
        elif is_latin_character(character):
            direction = "ltr"
        else:
            direction = current_direction
        if direction and current_direction and direction != current_direction and current:
            segments.append((current_direction, current))
            current = ""
        current += character
        if direction:
            current_direction = direction
    if current:
        segments.append((current_direction or "neutral", current))
    return segments
