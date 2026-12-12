"""Data shared by the recognition services and the windows: words, lines, pages, progress and documents."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Iterable, Optional

from .. import messages
from ..settings import normalize_progress_interval


@dataclass(frozen=True)
class OcrWord:
    """One word for review. confidence is -1 when the engine gives no score (Windows OCR)."""
    text: str
    confidence: float
    page: int
    line: int
    left: int
    top: int
    width: int
    height: int


@dataclass(frozen=True)
class DocumentBlock:
    kind: str  # "Heading", "ListItem" or "Paragraph"
    text: str
    page: int = 1
    right_to_left: bool = False


@dataclass(frozen=True)
class OcrSpan:
    text: str
    box: tuple[int, int, int, int]  # left, top, right, bottom


@dataclass(frozen=True)
class OcrLine:
    text: str
    confidence: float
    box: tuple[int, int, int, int]
    words: tuple[OcrSpan, ...] = ()


@dataclass(frozen=True)
class OcrPageResult:
    text: str
    lines: tuple[OcrLine, ...]
    width: int
    height: int
    angle: int = 0

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "OcrPageResult":
        """Builds a result from the JSON the Paddle worker returns."""
        lines = tuple(
            OcrLine(
                text=str(line.get("text", "")),
                confidence=float(line.get("confidence", -1)),
                box=tuple(int(v) for v in line.get("box", (0, 0, 0, 0))),  # type: ignore[arg-type]
                words=tuple(OcrSpan(str(w.get("text", "")), tuple(int(v) for v in w.get("box", (0, 0, 0, 0)))) for w in line.get("words") or ()),  # type: ignore[arg-type]
            )
            for line in data.get("lines") or ()
        )
        return OcrPageResult(str(data.get("text", "")), lines, int(data.get("width", 0)), int(data.get("height", 0)), int(data.get("angle", 0)))

    @property
    def review_words(self) -> list[OcrWord]:
        return [
            OcrWord(word.text, line.confidence, 1, index + 1, word.box[0], word.box[1],
                    max(1, word.box[2] - word.box[0]), max(1, word.box[3] - word.box[1]))
            for index, line in enumerate(self.lines) for word in line.words
        ]

    def to_dict(self) -> dict[str, Any]:
        """A JSON-friendly form used by job checkpoints."""
        return {
            "text": self.text,
            "width": self.width,
            "height": self.height,
            "angle": self.angle,
            "lines": [
                {
                    "text": line.text,
                    "confidence": line.confidence,
                    "box": list(line.box),
                    "words": [{"text": word.text, "box": list(word.box)} for word in line.words],
                }
                for line in self.lines
            ],
        }

    def to_tsv(self) -> str:
        """Tesseract style text with positions, so the hybrid PDF merger can use it. Keeps decoded logical text."""
        rows = ["level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"]
        for word in self.review_words:
            text = word.text.replace("\t", " ").replace("\n", " ")
            rows.append(f"5\t1\t1\t1\t{word.line}\t1\t{word.left}\t{word.top}\t{word.width}\t{word.height}\t{word.confidence:g}\t{text}")
        return "\n".join(rows) + "\n"


class OcrStage(Enum):
    INSPECTING = "Inspecting"
    RENDERING = "Rendering"
    RECOGNIZING = "Recognizing"
    PAGE_COMPLETED = "PageCompleted"


def _percent_text(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")


@dataclass(frozen=True)
class OcrProgress:
    stage: OcrStage
    page: int
    total_pages: int
    completed_pages: int
    text_chunk: Optional[str] = None
    page_text: Optional[str] = None
    file_number: int = 0
    total_files: int = 0

    @property
    def percent(self) -> float:
        if self.total_pages <= 0:
            return 0.0
        return max(0.0, min(100.0, 100.0 * self.completed_pages / self.total_pages))

    def message(self, message_language: Optional[str]) -> str:
        lang = messages.language(message_language)
        stage_text = {
            (OcrStage.INSPECTING, "ar"): "جارٍ فحص المستند.", (OcrStage.INSPECTING, "fr"): "Analyse du document.",
            (OcrStage.INSPECTING, "en"): "Inspecting document.",
            (OcrStage.RENDERING, "ar"): "جارٍ تجهيز الصفحة.", (OcrStage.RENDERING, "fr"): "Préparation de la page.",
            (OcrStage.RENDERING, "en"): "Preparing page.",
            (OcrStage.RECOGNIZING, "ar"): "جارٍ استخراج النص.", (OcrStage.RECOGNIZING, "fr"): "Reconnaissance en cours.",
            (OcrStage.RECOGNIZING, "en"): "Recognizing text.",
            (OcrStage.PAGE_COMPLETED, "ar"): "أُضيفت الصفحة.", (OcrStage.PAGE_COMPLETED, "fr"): "Page ajoutée.",
            (OcrStage.PAGE_COMPLETED, "en"): "Page added.",
        }[(self.stage, lang)]
        file_text = ""
        if self.total_files > 0:
            file_text = {"ar": f"الملف {self.file_number} من {self.total_files}. ",
                         "fr": f"Fichier {self.file_number} sur {self.total_files}. ",
                         "en": f"File {self.file_number} of {self.total_files}. "}[lang]
        if self.total_pages <= 0:
            return file_text + stage_text
        percent = _percent_text(self.percent)
        pattern = {
            "ar": f"الصفحة {self.page} من {self.total_pages}. اكتمل {percent} بالمئة. {stage_text}",
            "fr": f"Page {self.page} sur {self.total_pages}. {percent} pour cent terminés. {stage_text}",
            "en": f"Page {self.page} of {self.total_pages}. {percent} percent complete. {stage_text}",
        }[lang]
        return file_text + pattern


def page_chunk(text: str, page: int, total: int, headings: bool, message_language: Optional[str]) -> str:
    """The text added to the editor for one finished page, with an optional page heading."""
    prefix = "" if page == 1 else "\n\n"
    if not headings:
        return prefix + ("" if page == 1 else f"--- Page {page} ---\n") + text.strip()
    heading = {"ar": f"الصفحة {page} من {total}", "fr": f"Page {page} sur {total}",
               "en": f"Page {page} of {total}"}[messages.language(message_language)]
    return prefix + heading + "\n" + text.strip()


class OcrAnnouncementCadence:
    """Decides when progress is spoken. The caller supplies elapsed seconds, so speed of a page does not matter.

    Page completion always updates the text, even when speech is held back.
    """

    def __init__(self) -> None:
        self._last = 0.0

    def due(self, elapsed_seconds: float, seconds: int, page_completed: bool) -> bool:
        seconds = normalize_progress_interval(seconds)
        if seconds == 0:
            return page_completed
        if elapsed_seconds - self._last < seconds:
            return False
        self._last = elapsed_seconds
        return True


@dataclass
class RecognizedPage:
    """One finished page: its text, optional word geometry, and where its text sits in the document."""
    number: int
    source: str = ""
    text: str = ""
    result: Optional[OcrPageResult] = None
    image_path: Optional[str] = None
    used_pdf_text: bool = False
    start: int = 0
    end: int = 0


@dataclass
class RecognitionDocument:
    """The recognized text plus the word positions and confidence used for review."""
    plain_text: str = ""
    content_start: int = 0
    words: list[OcrWord] = field(default_factory=list)
    blocks: list[DocumentBlock] = field(default_factory=list)
    pages: list[RecognizedPage] = field(default_factory=list)

    @property
    def page_ranges(self) -> list[tuple[int, int, int]]:
        """(page number, start offset, end offset) for each finished page, in reading order."""
        return [(page.number, page.start, page.end) for page in self.pages]

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def page_text(self, number: int) -> str:
        for page in self.pages:
            if page.number == number:
                return page.text
        return ""

    @property
    def average_confidence(self) -> float:
        return sum(w.confidence for w in self.words) / len(self.words) if self.words else 0.0

    def low_confidence_words(self, threshold: float = 70) -> Iterable[OcrWord]:
        return (w for w in self.words if 0 <= w.confidence < threshold)

    def review_locations(self, current_text: str, threshold: float) -> list[tuple[OcrWord, int]]:
        """Finds each uncertain word in the current editor text. Empty when the text was edited since recognition.

        All words are matched in reading order before filtering, so repeated words keep their own position.
        """
        if current_text.replace("\r\n", "\n") != self.plain_text.replace("\r\n", "\n"):
            return []
        result: list[tuple[OcrWord, int]] = []
        cursor = self.content_start
        for word in self.words:
            if not word.text:
                continue
            start = current_text.find(word.text, cursor)
            if start < 0:
                return []
            cursor = start + len(word.text)
            if 0 <= word.confidence < threshold:
                result.append((word, start))
        return result


_PAGE_HEADING_LINE = re.compile(
    r"^(?:Page \d+ of \d+|Page \d+ sur \d+|\u0627\u0644\u0635\u0641\u062d\u0629 \d+ "
    r"\u0645\u0646 \d+|--- Page \d+ ---)$")


def realign_pages(document: "RecognitionDocument", text: str) -> list[RecognizedPage]:
    """Finds every recognized page again in text that a person has edited.

    A page whose text is unchanged keeps its word positions, so headings, columns and tables are
    still detected from the page layout. A page that was edited keeps only its corrected text:
    the corrections always win over the original recognition. Page offsets are recalculated, so
    an edit that makes one page longer never shifts text into the next page.
    """
    spans: list[Optional[tuple[int, int]]] = []
    cursor = 0
    for page in document.pages:
        wanted = (page.text or "").strip()
        position = text.find(wanted, cursor) if wanted else -1
        if position < 0:
            spans.append(None)
            continue
        spans.append((position, position + len(wanted)))
        cursor = position + len(wanted)

    pages: list[RecognizedPage] = []
    index = 0
    while index < len(document.pages):
        page, span = document.pages[index], spans[index]
        if span is not None:
            pages.append(replace(page, text=text[span[0]:span[1]], start=span[0], end=span[1]))
            index += 1
            continue
        # One or more edited pages in a row: they share the text between the unchanged pages
        # around them. Page heading lines divide that text when their number fits.
        last = index
        while last + 1 < len(document.pages) and spans[last + 1] is None:
            last += 1
        region_start = pages[-1].end if pages else 0
        following = next((item for item in spans[last + 1:] if item is not None), None)
        region_end = following[0] if following is not None else len(text)
        pieces = _split_at_page_headings(text, region_start, max(region_start, region_end))
        count = last - index + 1
        if len(pieces) != count:
            # No usable page headings: divide the stretch at the original page positions, kept
            # inside this stretch, so text can never move into an unchanged neighbouring page.
            bounds = [region_start]
            for original in document.pages[index + 1:last + 1]:
                bounds.append(max(bounds[-1], min(region_end, original.start)))
            bounds.append(max(bounds[-1], region_end))
            pieces = list(zip(bounds[:-1], bounds[1:]))
        for offset, (start, end) in enumerate(pieces):
            original = document.pages[index + offset]
            pages.append(replace(original, text=text[start:end].strip(), result=None,
                                 start=start, end=end))
        index = last + 1
    return pages


def _split_at_page_headings(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Splits one stretch of text into page pieces, leaving the page heading lines out."""
    pieces: list[tuple[int, int]] = []
    piece_start: Optional[int] = None
    position = start
    for line in text[start:end].splitlines(keepends=True):
        line_end = position + len(line)
        if _PAGE_HEADING_LINE.match(line.strip()):
            if piece_start is not None:
                pieces.append((piece_start, position))
                piece_start = None
        elif line.strip() and piece_start is None:
            piece_start = position
        position = line_end
    if piece_start is not None:
        pieces.append((piece_start, end))
    return pieces


def monotonic_seconds() -> float:
    return time.monotonic()
