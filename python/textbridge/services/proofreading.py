"""Advanced, document-wide proofreading for the Pro edition.

This is separate from the Free online correction feature, which keeps its established behaviour
and limits. Proofreading here is local by default: it compares the recognized words, their
confidence and the recognized text for likely OCR problems and offers suggestions with an
explanation. It never changes text by itself. Every correction is shown first, and applying one
is a single undoable edit in the editor.

The checks are deliberately explainable. A heuristic that cannot explain itself is not used,
because a blind reader cannot glance at the page to decide whether a silent change was right.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional, Sequence

from ..i18n import tr
from ..paths import app_data_dir
from .language import detect_language, normalize_for_match
from .ocr_types import OcrWord, RecognizedPage

LOW_CONFIDENCE = "low_confidence"
NUMBER = "number"
PUNCTUATION = "punctuation"
ARABIC = "arabic"
REPEATED = "repeated_word"
BRACKET = "bracket"
DICTIONARY = "dictionary"

_ARABIC_LETTERS = re.compile(r"[\u0600-\u06ff]")
_LATIN_LETTERS = re.compile(r"[A-Za-z\u00c0-\u024f]")
_ARABIC_COMMA = "\u060c"
_ARABIC_SEMICOLON = "\u061b"
_ARABIC_QUESTION = "\u061f"
_LATIN_PUNCTUATION = ",;?!"
_ARABIC_PUNCTUATION = _ARABIC_COMMA + _ARABIC_SEMICOLON + _ARABIC_QUESTION
_TATWEEL = "\u0640"

_NUMBER_TOKEN = re.compile(r"(?<![\w\u0600-\u06ff])([0-9\u0660-\u0669\u06f0-\u06f9]+(?:[.,\u066b\u066c][0-9\u0660-\u0669\u06f0-\u06f9]+)*)(?![\w\u0600-\u06ff])")
_DATE = re.compile(r"(?<!\d)(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})(?!\d)")
# A letter O is only treated as a misread zero when digits come before it. "O2" and "CO2" are
# chemical formulas far more often than they are numbers.
_OCR_O_NUMBER = re.compile(r"(?<![\w])([0-9]+[oO\u041e][0-9oO\u041e.,]*)(?![\w])")
_LONG_ARABIC = re.compile(r"[\u0600-\u06ff]{22,}")
_MIXED_TOKEN = re.compile(r"[\u0600-\u06ff]+[A-Za-z\u00c0-\u024f]+[\u0600-\u06ff]*"
                          r"|[A-Za-z\u00c0-\u024f]+[\u0600-\u06ff]+[A-Za-z\u00c0-\u024f]*")
_REPEATED = re.compile(r"(?<![\w\u0600-\u06ff])([\w\u0600-\u06ff]{2,})\s+\1(?![\w\u0600-\u06ff])",
                       re.IGNORECASE)
# Only a letter after the mark means a missing space. A closing bracket or quotation mark, a
# slash in a web address or a digit in a time is correct as it stands.
_PUNCT_NO_SPACE = re.compile(r"([,;:!?\u060c\u061b\u061f])(?=[^\W\d_])")
_FRENCH_SPACED_MARKS = ";:!?"
_SPACE_BEFORE_PUNCT = re.compile(r"[ \t]+([,;:!?\u060c\u061b\u061f])")
_DOUBLE_PUNCT = re.compile(r"([,;:!?\u060c\u061b\u061f])\1+")


@dataclass(frozen=True)
class ProofIssue:
    """One problem with an explanation. `suggestion` is empty when a person must decide."""
    kind: str
    message: str
    text: str
    suggestion: str = ""
    start: int = 0
    end: int = 0
    page: int = 0
    severity: str = "warning"  # "information", "warning" or "serious"
    confidence: float = -1.0
    box: tuple[int, int, int, int] = (0, 0, 0, 0)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "message": self.message, "text": self.text,
                "suggestion": self.suggestion, "start": self.start, "end": self.end,
                "page": self.page, "severity": self.severity,
                "confidence": self.confidence, "box": list(self.box)}


@dataclass(frozen=True)
class ProofreadingOptions:
    threshold: float = 70.0
    check_low_confidence: bool = True
    check_numbers: bool = True
    check_punctuation: bool = True
    check_arabic: bool = True
    check_repeated: bool = True
    check_brackets: bool = True
    check_dictionary: bool = True
    dictionary: tuple[str, ...] = ()
    max_issues: int = 5000
    min_dictionary_length: int = 4


def default_dictionary_path() -> Path:
    return app_data_dir() / "user-dictionary.json"


def load_dictionary(path: Optional[Path] = None) -> list[str]:
    """Reads a user dictionary. A missing or unreadable file is an empty dictionary, not an error."""
    target = Path(path) if path is not None else default_dictionary_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    if isinstance(data, dict):
        data = data.get("words") or []
    if not isinstance(data, list):
        return []
    words: list[str] = []
    seen: set[str] = set()
    for value in data:
        word = str(value).strip()
        key = normalize_for_match(word)
        if word and key not in seen:
            seen.add(key)
            words.append(word)
    return words


def save_dictionary(words: Iterable[str], path: Optional[Path] = None) -> bool:
    target = Path(path) if path is not None else default_dictionary_path()
    cleaned: list[str] = []
    seen: set[str] = set()
    for value in words:
        word = str(value).strip()
        key = normalize_for_match(word)
        if word and key not in seen:
            seen.add(key)
            cleaned.append(word)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({"words": cleaned}, ensure_ascii=False, indent=2),
                          encoding="utf-8")
        return True
    except OSError:
        return False


def _page_at(offset: int, pages: Sequence[RecognizedPage]) -> int:
    for page in pages:
        if page.start <= offset < max(page.end, page.start + 1):
            return page.number
    return pages[0].number if pages else 0


# How far ahead a recognized word may be found before it is treated as edited away.
_WORD_SEARCH_WINDOW = 400


def _word_positions(text: str, words: Sequence[OcrWord]) -> list[tuple[OcrWord, int]]:
    """Finds each recognized word in the current text, in reading order.

    A word that was corrected or removed is skipped, and matching continues with the next word.
    A match is accepted only when it is close to the previous word, so an edited word can never
    pull the following words to a far-away place in the document.
    """
    found: list[tuple[OcrWord, int]] = []
    cursor = 0
    for word in words:
        if not word.text:
            continue
        start = text.find(word.text, cursor, cursor + _WORD_SEARCH_WINDOW + len(word.text))
        if start < 0:
            continue
        cursor = start + len(word.text)
        found.append((word, start))
    return found


def _line_language(text: str, offset: int) -> str:
    """The language of the line that holds one position in the text."""
    start = text.rfind("\n", 0, offset) + 1
    end = text.find("\n", offset)
    return detect_language(text[start:end if end >= 0 else len(text)])


def _edit_distance(left: str, right: str, limit: int = 2) -> int:
    if abs(len(left) - len(right)) > limit:
        return limit + 1
    previous = list(range(len(right) + 1))
    for row, left_character in enumerate(left, 1):
        current = [row]
        best = current[0]
        for column, right_character in enumerate(right, 1):
            cost = 0 if left_character == right_character else 1
            value = min(previous[column] + 1, current[column - 1] + 1,
                        previous[column - 1] + cost)
            current.append(value)
            best = min(best, value)
        if best > limit:
            return limit + 1
        previous = current
    return previous[-1]


def _dictionary_suggestion(token: str, dictionary: Sequence[str],
                           min_length: int) -> Optional[str]:
    if len(token) < min_length:
        return None
    token_key = normalize_for_match(token)
    if token_key in {normalize_for_match(word) for word in dictionary}:
        return None
    best: Optional[tuple[int, str]] = None
    for word in dictionary:
        if len(word) < min_length:
            continue
        # Only compare words in the same script; an Arabic word and a Latin name are not a typo
        # of each other.
        if bool(_ARABIC_LETTERS.search(token)) != bool(_ARABIC_LETTERS.search(word)):
            continue
        limit = 1 if len(token) <= 6 else 2
        distance = _edit_distance(token_key, normalize_for_match(word), limit)
        if distance <= limit and (best is None or distance < best[0]):
            best = (distance, word)
    return best[1] if best is not None else None


def _issue(kind: str, message: str, text: str, start: int, end: int,
           pages: Sequence[RecognizedPage], suggestion: str = "",
           severity: str = "warning", confidence: float = -1.0,
           box: tuple[int, int, int, int] = (0, 0, 0, 0)) -> ProofIssue:
    return ProofIssue(kind, message, text, suggestion, start, end, _page_at(start, pages),
                      severity, confidence, box)


def analyze(text: str, words: Sequence[OcrWord] = (), pages: Sequence[RecognizedPage] = (),
            options: Optional[ProofreadingOptions] = None,
            dictionary: Optional[Sequence[str]] = None) -> list[ProofIssue]:
    """Finds likely OCR problems. Returns issues in text order; nothing is modified."""
    options = options or ProofreadingOptions()
    dictionary_words = list(dictionary if dictionary is not None else options.dictionary)
    issues: list[ProofIssue] = []

    def add(issue: ProofIssue) -> None:
        if len(issues) < options.max_issues:
            issues.append(issue)

    positions = _word_positions(text, words) if options.check_low_confidence else []
    if options.check_low_confidence:
        for word, start in positions:
            if 0 <= word.confidence < options.threshold:
                add(_issue(
                    LOW_CONFIDENCE,
                    tr("Low recognition confidence ({0} percent). Compare this word with the "
                       "source image before changing it.", max(0, int(round(word.confidence)))),
                    word.text, start, start + len(word.text), pages,
                    severity="serious" if word.confidence < options.threshold * 0.6 else "warning",
                    confidence=word.confidence,
                    box=(word.left, word.top, word.left + word.width, word.top + word.height)))

    if options.check_numbers:
        for match in _NUMBER_TOKEN.finditer(text):
            token = match.group(1)
            if token.count(",") + token.count(".") + token.count("\u066b") + token.count("\u066c") > 1:
                separators = [character for character in token
                              if character in ".,\u066b\u066c"]
                if len(separators) > 1:
                    add(_issue(
                        NUMBER,
                        tr("This number has more than one decimal separator. Check whether the "
                           "source separates thousands and decimals differently."),
                        token, match.start(1), match.end(1), pages, severity="serious"))
            if re.search(r"[oO\u041e]", token):
                add(_issue(
                    NUMBER,
                    tr("The number contains a letter that looks like a zero. It is probably an "
                       "OCR confusion between O and 0."),
                    token, match.start(1), match.end(1), pages,
                    suggestion=re.sub(r"[oO\u041e]", "0", token), severity="serious"))
            western = any("0" <= character <= "9" for character in token)
            arabic_indic = any("\u0660" <= character <= "\u0669" or "\u06f0" <= character <= "\u06f9"
                               for character in token)
            if western and arabic_indic:
                add(_issue(
                    NUMBER,
                    tr("This number mixes Western and Arabic-Indic digits. Check which form the "
                       "document uses."),
                    token, match.start(1), match.end(1), pages))
        for match in _DATE.finditer(text):
            first, second = int(match.group(1)), int(match.group(2))
            if first > 31 or second > 12:
                add(_issue(
                    NUMBER,
                    tr("This date has an impossible day or month. The digits may have been "
                       "recognized incorrectly."),
                    match.group(0), match.start(), match.end(), pages, severity="serious"))
        for match in _OCR_O_NUMBER.finditer(text):
            token = match.group(1)
            if not any(character.isdigit() for character in token):
                continue
            add(_issue(
                NUMBER,
                tr("A letter O appears inside a number. It is probably an OCR confusion with "
                   "the digit zero."),
                token, match.start(1), match.end(1), pages,
                suggestion=re.sub(r"[oO\u041e]", "0", token), severity="serious"))

    if options.check_punctuation:
        for match in _SPACE_BEFORE_PUNCT.finditer(text):
            # French typography puts a space before ; : ! and ?, so that space is correct there.
            if match.group(1) in _FRENCH_SPACED_MARKS and _line_language(text, match.start()) == "fr":
                continue
            add(_issue(
                PUNCTUATION,
                tr("There is a space before punctuation. Check the source; if the space is "
                   "wrong, apply the suggestion."),
                text[match.start():match.end()], match.start(), match.end(), pages,
                suggestion=match.group(1), severity="information"))
        for match in _PUNCT_NO_SPACE.finditer(text):
            # A full stop in an abbreviation or a decimal number is not a missing space.
            before = text[max(0, match.start() - 1):match.start()]
            after = text[match.end():match.end() + 1]
            if match.group(1) == "." and (before.isalpha() and before.isupper() and after.isalpha()):
                continue
            add(_issue(
                PUNCTUATION,
                tr("A punctuation mark is directly followed by a letter. A space may be "
                   "missing, or the punctuation may belong to a decimal number."),
                match.group(1), match.start(1), match.end(1), pages,
                suggestion=match.group(1) + " ", severity="information"))
        for match in _DOUBLE_PUNCT.finditer(text):
            if match.group(0).startswith(".."):
                continue  # an ellipsis is not a repeated full stop
            add(_issue(
                PUNCTUATION,
                tr("The same punctuation mark is repeated. Check whether this is intentional."),
                match.group(0), match.start(), match.end(), pages,
                suggestion=match.group(1), severity="information"))
        for match in re.finditer(r"[\u0621-\u064a][,;?]", text):
            wrong = match.group(0)[1]
            right = {",": _ARABIC_COMMA, ";": _ARABIC_SEMICOLON, "?": _ARABIC_QUESTION}[wrong]
            add(_issue(
                PUNCTUATION,
                tr("Arabic text uses the Latin punctuation mark '{0}'. The Arabic mark '{1}' is "
                   "usually expected.", wrong, right),
                match.group(0)[1], match.start() + 1, match.end(), pages,
                suggestion=right, severity="information"))
        for match in re.finditer(r"[A-Za-z][\u060c\u061b\u061f]", text):
            wrong = match.group(0)[1]
            right = {_ARABIC_COMMA: ",", _ARABIC_SEMICOLON: ";", _ARABIC_QUESTION: "?"}[wrong]
            add(_issue(
                PUNCTUATION,
                tr("Latin text uses an Arabic punctuation mark. Check which form the document "
                   "uses."),
                match.group(0)[1], match.start() + 1, match.end(), pages,
                suggestion=right, severity="information"))

    if options.check_arabic:
        for match in _MIXED_TOKEN.finditer(text):
            add(_issue(
                ARABIC,
                tr("Arabic and Latin letters are joined without a space. A space or a missing "
                   "Arabic character may have been lost during recognition."),
                match.group(0), match.start(), match.end(), pages, severity="serious"))
        for match in _LONG_ARABIC.finditer(text):
            add(_issue(
                ARABIC,
                tr("This is a very long Arabic word with no space. Two words may have been "
                   "joined. Compare it with the source image."),
                match.group(0), match.start(), match.end(), pages, severity="information"))
        for match in re.finditer(_TATWEEL, text):
            add(_issue(
                ARABIC,
                tr("The Arabic stretching character (tatweel) was recognized. It may be a real "
                   "styling character or an OCR artifact."),
                match.group(0), match.start(), match.end(), pages,
                suggestion="", severity="information"))

    if options.check_repeated:
        for match in _REPEATED.finditer(text):
            add(_issue(
                REPEATED,
                tr("The same word appears twice in a row. Check whether one is an OCR "
                   "duplicate."),
                match.group(0), match.start(), match.end(), pages,
                suggestion=match.group(1), severity="information"))

    if options.check_brackets:
        pairs = (("(", ")"), ("[", "]"), ("{", "}"), ("\u201c", "\u201d"), ("\u00ab", "\u00bb"))
        for opening, closing in pairs:
            if text.count(opening) != text.count(closing):
                add(_issue(
                    BRACKET,
                    tr("The brackets {0} {1} do not match. A bracket may be missing or "
                       "misrecognized.", opening, closing),
                    opening if text.count(opening) > text.count(closing) else closing,
                    0, 0, pages, severity="information"))

    if options.check_dictionary and dictionary_words:
        for match in re.finditer(r"[A-Za-z\u0600-\u06ff\u00c0-\u024f]{3,}", text):
            token = match.group(0)
            suggestion = _dictionary_suggestion(token, dictionary_words,
                                                options.min_dictionary_length)
            if suggestion is not None:
                add(_issue(
                    DICTIONARY,
                    tr("'{0}' is close to a word in your user dictionary. Check whether it is an "
                       "OCR error.", token),
                    token, match.start(), match.end(), pages,
                    suggestion=suggestion, severity="warning"))

    issues.sort(key=lambda issue: (issue.start, issue.kind))
    return issues


def apply_suggestion(text: str, issue: ProofIssue) -> str:
    """Returns text with one suggestion applied. Stale positions are refused, not guessed."""
    if not issue.suggestion:
        raise ValueError(tr("This issue has no automatic suggestion. Review it manually."))
    if text[issue.start:issue.end] != issue.text:
        raise ValueError(tr("The text changed after this suggestion was made. Review it again."))
    return text[:issue.start] + issue.suggestion + text[issue.end:]


def apply_suggestions(text: str, issues: Sequence[ProofIssue]) -> tuple[str, list[ProofIssue]]:
    """Applies non-overlapping suggestions from the end, so earlier positions stay valid."""
    candidates = [issue for issue in issues if issue.suggestion and issue.start >= 0]
    candidates.sort(key=lambda issue: issue.start, reverse=True)
    applied: list[ProofIssue] = []
    result = text
    last_start = len(text) + 1
    for issue in candidates:
        if issue.end > last_start:
            continue  # overlaps a later change already applied
        if result[issue.start:issue.end] != issue.text:
            continue  # stale
        result = result[:issue.start] + issue.suggestion + result[issue.end:]
        applied.append(issue)
        last_start = issue.start
    applied.reverse()
    return result, applied


def quality_summary(issues: Sequence[ProofIssue]) -> dict[str, int]:
    summary: dict[str, int] = {}
    for issue in issues:
        summary[issue.kind] = summary.get(issue.kind, 0) + 1
    return summary


def kind_label(kind: str) -> str:
    """The readable, translated name of an issue kind, for lists, reports and speech."""
    labels = {
        LOW_CONFIDENCE: tr("Low confidence"),
        NUMBER: tr("Number"),
        PUNCTUATION: tr("Punctuation"),
        ARABIC: tr("Arabic text"),
        REPEATED: tr("Repeated word"),
        BRACKET: tr("Bracket"),
        DICTIONARY: tr("Dictionary"),
    }
    return labels.get(kind, kind)


def summary_text(issues: Sequence[ProofIssue]) -> str:
    if not issues:
        return tr("No likely OCR problems were found by the local checks.")
    counts = quality_summary(issues)
    parts = [f"{kind_label(kind)}: {count}" for kind, count in sorted(counts.items())]
    serious = sum(1 for issue in issues if issue.severity == "serious")
    return tr("{0} possible problems: {1}. {2} need extra care.", len(issues), ", ".join(parts),
              serious)
