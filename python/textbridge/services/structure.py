"""Document structure analysis: headings, paragraphs, columns, lists, headers and footnotes.

The recognizer returns lines in the order the OCR engine produced them. This module turns those
lines into a logical document that a screen reader can navigate: titles, headings with levels,
paragraphs, list items, table captions, headers, footers, page numbers and footnotes, in a
reading order that respects columns and right-to-left pages.

Nothing here rewrites the recognized text. The caller shows the proposed structure and applies it
only when the user asks. The original source file is never touched.

The analysis is heuristic. When the evidence is weak it marks the result for review instead of
pretending to be certain.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Iterable, Optional, Sequence

from .language import line_direction, is_page_number, normalize_for_match
from .ocr_types import OcrLine, OcrPageResult, RecognizedPage, RecognitionDocument
from ..i18n import tr

TITLE = "Title"
HEADING = "Heading"
PARAGRAPH = "Paragraph"
LIST_ITEM = "ListItem"
TABLE = "Table"
HEADER = "Header"
FOOTER = "Footer"
PAGE_NUMBER = "PageNumber"
FOOTNOTE = "Footnote"
CAPTION = "Caption"
IMAGE = "Image"

_BLOCK_KINDS = (TITLE, HEADING, PARAGRAPH, LIST_ITEM, TABLE, HEADER, FOOTER, PAGE_NUMBER, FOOTNOTE,
                CAPTION, IMAGE)

_LIST_MARKER = re.compile(
    r"^\s*(?:[•●▪◦‣·*\-–—]|\(?\d{1,3}[.)\-]|\[\d{1,3}\]|[٠-٩]{1,3}[.)\-]|[أ-ي][.)])\s+")
_CAPTION = re.compile(
    r"^\s*(?:figure|fig\.|table|chart|graph|diagram|image|photo|شكل|الشكل|جدول|الجدول|رسم|الرسم|صورة|الصورة)\b",
    re.IGNORECASE)
_FOOTNOTE = re.compile(r"^\s*(?:\[\^?\d{1,3}\]|\d{1,3}[.)]|[*†‡])\s+\S")
_PAGE_NUMBER_LINE = re.compile(r"^\s*[-–—]?\s*(?:page\s*)?\d{1,4}\s*(?:of\s*\d{1,4})?\s*[-–—]?\s*$",
                               re.IGNORECASE)
_MARKDOWN_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*\S)\s*$")
_NUMBERED_HEADING = re.compile(
    r"^\s*(?:\d{1,2}(?:\.\d{1,2}){0,3}[.)]?|[٠-٩]{1,2}(?:[.٫][٠-٩]{1,2}){0,3}[.)]?)\s+\S")
_ROMAN_HEADING = re.compile(r"^\s*(?:[IVXLCDM]{1,6})[.)]\s+\S")


@dataclass(frozen=True)
class LayoutBlock:
    """One logical block in reading order."""
    kind: str
    text: str
    page: int = 1
    level: int = 0
    right_to_left: bool = False
    box: tuple[int, int, int, int] = (0, 0, 0, 0)
    column: int = 0
    order: int = 0
    repeated: bool = False
    confidence: float = -1.0

    def to_dict(self) -> dict:
        return {
            "kind": self.kind, "text": self.text, "page": self.page, "level": self.level,
            "right_to_left": self.right_to_left, "box": list(self.box), "column": self.column,
            "order": self.order, "repeated": self.repeated, "confidence": self.confidence,
        }


@dataclass(frozen=True)
class OutlineEntry:
    """One navigable heading in the document outline."""
    level: int
    kind: str
    text: str
    page: int
    order: int
    start: int = 0
    end: int = 0


@dataclass
class StructureResult:
    blocks: list[LayoutBlock] = field(default_factory=list)
    outline: list[OutlineEntry] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    columns_detected: int = 0

    def text(self) -> str:
        return blocks_to_text(self.blocks)

    def outline_text(self) -> str:
        if not self.outline:
            return tr("No headings were detected. The document may have no headings, or they may "
                      "be body text only.")
        lines = []
        for number, entry in enumerate(self.outline, 1):
            lines.append(f"{number}. {'  ' * max(0, entry.level - 1)}{entry.text} "
                         f"(page {entry.page}, {entry.kind.lower()})")
        return "\n".join(lines)


def _is_rtl(text: str) -> bool:
    return line_direction(text) == "rtl"


def _synthetic_line(text: str) -> OcrLine:
    return OcrLine(text=text, confidence=-1.0, box=(0, 0, 0, 0), words=())


def _lines_for_page(page: RecognizedPage) -> list[OcrLine]:
    if page.result is not None and page.result.lines:
        return [line for line in page.result.lines if line.text.strip()]
    return [_synthetic_line(line) for line in (page.text or "").splitlines() if line.strip()]


def _text_paragraph_starts(text: str) -> set[int]:
    """Indexes (among the non-blank lines) of lines that follow a blank line."""
    starts: set[int] = set()
    index = 0
    blank_before = False
    for line in (text or "").splitlines():
        if not line.strip():
            blank_before = True
            continue
        if blank_before and index:
            starts.add(index)
        blank_before = False
        index += 1
    return starts


def _median(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _line_height(line: OcrLine) -> float:
    top, bottom = line.box[1], line.box[3]
    return max(1.0, float(bottom - top))


def _column_edges(lines: Sequence[OcrLine], page_width: int) -> list[float]:
    """Finds vertical gutters between columns from the horizontal centres of narrow lines."""
    if page_width <= 0 or len(lines) < 4:
        return []
    narrow = [line for line in lines if (line.box[2] - line.box[0]) < page_width * 0.72]
    if len(narrow) < 4:
        return []
    centres = sorted((line.box[0] + line.box[2]) / 2.0 for line in narrow)
    gaps = [(centres[index + 1] - centres[index], (centres[index] + centres[index + 1]) / 2.0)
            for index in range(len(centres) - 1)]
    if not gaps:
        return []
    widest_gap, _middle = max(gaps)
    if widest_gap < page_width * 0.18:
        return []
    # Try up to three columns: split at every gap wider than the threshold and require at
    # least two lines on each side, so a single indented line does not create a column.
    threshold = max(page_width * 0.15, widest_gap * 0.7)
    split_points = [middle for gap, middle in gaps if gap >= threshold]
    if not split_points:
        return []
    edges = [0.0]
    for point in split_points:
        if point - edges[-1] > page_width * 0.12:
            edges.append(point)
    edges.append(float(page_width))
    if len(edges) <= 2:
        return []
    # A gutter must have lines on both sides.
    for index in range(len(edges) - 1):
        left, right = edges[index], edges[index + 1]
        count = sum(1 for line in lines if left <= (line.box[0] + line.box[2]) / 2.0 < right)
        if count < 2:
            return []
    return edges


def _assign_column(line: OcrLine, edges: Sequence[float]) -> int:
    centre = (line.box[0] + line.box[2]) / 2.0
    for index in range(len(edges) - 1):
        if edges[index] <= centre < edges[index + 1]:
            return index
    return max(0, len(edges) - 2)


def _classify(line: OcrLine, page_width: int, page_height: int, median_height: float,
              seen_heading: bool) -> tuple[str, int]:
    """Returns (kind, level) for one line."""
    text = line.text.strip()
    if not text:
        return PARAGRAPH, 0
    height = _line_height(line)
    has_geometry = page_width > 0 and page_height > 0 and line.box[3] > line.box[1]
    if has_geometry:
        top_ratio = line.box[1] / max(1, page_height)
        bottom_ratio = line.box[3] / max(1, page_height)
    else:
        top_ratio = bottom_ratio = 0.5
    if _PAGE_NUMBER_LINE.match(text) or (is_page_number(text) and has_geometry
                                         and (top_ratio < 0.1 or bottom_ratio > 0.9)):
        return PAGE_NUMBER, 0
    if seen_heading and _FOOTNOTE.match(text) and has_geometry and (
            bottom_ratio > 0.78 or height < median_height * 0.9):
        return FOOTNOTE, 0
    if _CAPTION.match(text):
        return CAPTION, 0
    if _LIST_MARKER.match(text):
        return LIST_ITEM, 0
    if has_geometry and top_ratio < 0.075 and len(text) < 160:
        return HEADER, 0
    if has_geometry and bottom_ratio > 0.925 and len(text) < 160:
        return FOOTER, 0
    if has_geometry and bottom_ratio > 0.82 and height < median_height * 0.85 and len(text) < 220:
        return FOOTNOTE, 0
    is_short = len(text) <= 140
    if has_geometry and median_height > 0 and is_short:
        ratio = height / median_height
        if ratio >= 1.6 and not seen_heading and len(text) <= 120:
            return TITLE, 1
        if ratio >= 1.55 and len(text) <= 120:
            return HEADING, 1
        if ratio >= 1.28 and len(text) <= 120:
            return HEADING, 2
        if ratio >= 1.1 and len(text) <= 90 and not text.endswith((".", "،", "!", "?")):
            return HEADING, 3
    if _MARKDOWN_HEADING.match(text):
        hashes = len(_MARKDOWN_HEADING.match(text).group(1))  # type: ignore[union-attr]
        return HEADING, min(6, hashes)
    if is_short and (_NUMBERED_HEADING.match(text) or _ROMAN_HEADING.match(text)):
        return HEADING, 2
    if is_short and text.isupper() and len(text) > 3 and text == text.upper():
        return HEADING, 2
    return PARAGRAPH, 0


def analyze_page(page: RecognizedPage, page_number: Optional[int] = None) -> StructureResult:
    """Builds logical blocks and an outline for one page."""
    number = page_number if page_number is not None else page.number
    lines = _lines_for_page(page)
    if not lines:
        return StructureResult()
    result = page.result
    page_width = result.width if result is not None else 0
    page_height = result.height if result is not None else 0
    heights = [_line_height(line) for line in lines if line.box[3] > line.box[1]]
    median_height = _median(heights)
    edges = _column_edges(lines, page_width)
    columns_detected = max(0, len(edges) - 1)
    # Reading order: column first, then top to bottom. RTL pages read columns right to left.
    rtl_page = _is_rtl(" ".join(line.text for line in lines))
    indexed = [(index, line) for index, line in enumerate(lines)]
    if edges:
        def sort_key(item):
            index, line = item
            column = _assign_column(line, edges)
            order_column = columns_detected - column if rtl_page else column
            return (order_column, line.box[1], -line.box[0] if rtl_page else line.box[0], index)
        indexed.sort(key=sort_key)
    else:
        indexed.sort(key=lambda item: (item[1].box[1], item[1].box[0], item[0]))

    blocks: list[LayoutBlock] = []
    seen_heading = False
    current_paragraph: Optional[LayoutBlock] = None
    # A paragraph ends at a blank line (plain text) or at a clearly larger vertical gap (OCR
    # geometry). Without this every body line of a page would join into one long paragraph.
    has_geometry_lines = result is not None and bool(result.lines)
    text_starts = set() if has_geometry_lines else _text_paragraph_starts(page.text or "")
    previous_line: Optional[OcrLine] = None

    def flush() -> None:
        nonlocal current_paragraph
        if current_paragraph is not None:
            blocks.append(current_paragraph)
            current_paragraph = None

    for order, (index, line) in enumerate(indexed):
        text = line.text.strip()
        if not text:
            continue
        kind, level = _classify(line, page_width, page_height, median_height, seen_heading)
        column = _assign_column(line, edges) if edges else 0
        rtl = _is_rtl(text)
        if kind in (TITLE, HEADING):
            seen_heading = True
        if kind == PARAGRAPH:
            if has_geometry_lines:
                new_paragraph = (previous_line is not None and median_height > 0
                                 and line.box[3] > line.box[1]
                                 and line.box[1] - previous_line.box[3] > median_height * 0.9)
            else:
                new_paragraph = index in text_starts
            previous_line = line
            if (current_paragraph is not None and current_paragraph.column == column
                    and not new_paragraph):
                previous = current_paragraph
                separator = " " if not previous.text.endswith(("-", "ـ")) else ""
                current_paragraph = replace(
                    previous, text=previous.text + separator + text,
                    box=(min(previous.box[0], line.box[0]), min(previous.box[1], line.box[1]),
                         max(previous.box[2], line.box[2]), max(previous.box[3], line.box[3])),
                    confidence=min(previous.confidence, line.confidence)
                    if previous.confidence >= 0 and line.confidence >= 0 else max(previous.confidence, line.confidence),
                )
            else:
                flush()
                current_paragraph = LayoutBlock(PARAGRAPH, text, number, 0, rtl, line.box, column,
                                                order, False, line.confidence)
            continue
        flush()
        previous_line = None
        blocks.append(LayoutBlock(kind, text, number, level, rtl, line.box, column, order, False,
                                  line.confidence))
    flush()

    for order, block in enumerate(blocks):
        blocks[order] = replace(block, order=order)

    warnings: list[str] = []
    if columns_detected > 1:
        warnings.append(
            tr("{0} columns were detected on page {1}. Check that the reading order does not mix "
               "unrelated columns.", columns_detected, number))
    if any(block.kind == TITLE for block in blocks) and sum(
            1 for block in blocks if block.kind in (TITLE, HEADING)) > 12:
        warnings.append(tr("Page {0} has many heading candidates. Some may be body text.", number))
    if not any(block.kind in (TITLE, HEADING) for block in blocks):
        warnings.append(tr("No heading was detected on page {0}. Use the source image to check "
                           "whether the page has one.", number))

    outline: list[OutlineEntry] = []
    cursor = 0
    page_text = page.text or ""
    for block in blocks:
        if block.kind in (TITLE, HEADING):
            start = page_text.find(block.text, cursor) if page_text else -1
            if start < 0:
                start = cursor
            end = start + len(block.text)
            cursor = end
            outline.append(OutlineEntry(max(1, block.level), block.kind, block.text, number,
                                        block.order, start, end))
    return StructureResult(blocks, outline, warnings, columns_detected)


def analyze_document(document: RecognitionDocument) -> StructureResult:
    """Analyzes every page and marks headers or footers that repeat across pages."""
    blocks: list[LayoutBlock] = []
    outline: list[OutlineEntry] = []
    warnings: list[str] = []
    columns_detected = 0
    for page in document.pages:
        page_result = analyze_page(page)
        blocks.extend(page_result.blocks)
        outline.extend(page_result.outline)
        warnings.extend(page_result.warnings)
        columns_detected = max(columns_detected, page_result.columns_detected)

    repeated_texts: dict[str, int] = {}
    for block in blocks:
        if block.kind in (HEADER, FOOTER, PAGE_NUMBER):
            key = normalize_for_match(block.text)
            if key:
                repeated_texts[key] = repeated_texts.get(key, 0) + 1
    if repeated_texts:
        blocks = [
            replace(block, repeated=True) if block.kind in (HEADER, FOOTER, PAGE_NUMBER)
            and repeated_texts.get(normalize_for_match(block.text), 0) >= 2 else block
            for block in blocks
        ]
    if document.page_count > 0 and not outline:
        warnings.append(tr("No headings were detected in the document. Use the source pages to "
                           "check whether headings exist, or correct the structure manually."))
    # De-duplicate identical warning sentences.
    warnings = list(dict.fromkeys(warnings))
    return StructureResult(blocks, outline, warnings, columns_detected)


def blocks_to_text(blocks: Iterable[LayoutBlock], include_markers: bool = False) -> str:
    """A plain-text form in corrected reading order. Headings are kept as their own lines."""
    parts: list[str] = []
    for block in blocks:
        text = block.text.strip()
        if not text:
            continue
        if include_markers:
            prefix = f"[{block.kind}{(' level ' + str(block.level)) if block.level else ''}] "
            text = prefix + text
        parts.append(text)
    return "\n\n".join(parts) + ("\n" if parts else "")


def blocks_to_markdown(blocks: Iterable[LayoutBlock]) -> str:
    lines: list[str] = []
    for block in blocks:
        text = block.text.strip()
        if not text:
            continue
        if block.kind == TITLE:
            lines.append("# " + text)
        elif block.kind == HEADING:
            lines.append("#" * min(6, max(2, block.level + 1)) + " " + text)
        elif block.kind == LIST_ITEM:
            lines.append(text if _LIST_MARKER.match(text) else "- " + text)
        elif block.kind == CAPTION:
            lines.append("**" + text + "**")
        elif block.kind in (HEADER, FOOTER, PAGE_NUMBER):
            lines.append(f"> {text}")
        else:
            lines.append(text)
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def move_block(blocks: Sequence[LayoutBlock], index: int, delta: int) -> list[LayoutBlock]:
    """Moves one block up or down for manual reading-order correction."""
    items = list(blocks)
    if not items or index < 0 or index >= len(items) or delta == 0:
        return items
    target = max(0, min(len(items) - 1, index + delta))
    if target == index:
        return items
    items.insert(target, items.pop(index))
    return [replace(block, order=order) for order, block in enumerate(items)]


def set_block_kind(blocks: Sequence[LayoutBlock], index: int, kind: str,
                   level: int = 0) -> list[LayoutBlock]:
    """Changes a block's role (for example Paragraph to Heading) without changing its text."""
    if kind not in _BLOCK_KINDS:
        raise ValueError(f"Unknown block kind: {kind!r}")
    items = list(blocks)
    if index < 0 or index >= len(items):
        raise IndexError(tr("The block number is outside the document."))
    items[index] = replace(items[index], kind=kind, level=max(0, int(level)))
    return items


def rebuild_outline(blocks: Sequence[LayoutBlock]) -> list[OutlineEntry]:
    """Recreates outline entries after the user changes block roles or order."""
    outline: list[OutlineEntry] = []
    for block in blocks:
        if block.kind in (TITLE, HEADING):
            outline.append(OutlineEntry(max(1, block.level), block.kind, block.text, block.page,
                                        block.order))
    return outline


def table_blocks(result: StructureResult, tables: Sequence) -> StructureResult:
    """Adds table captions to the outline; the table text itself is exported by tables.py."""
    outline = list(result.outline)
    for number, table in enumerate(tables, 1):
        caption = getattr(table, "caption", "") or tr("Table {0}", number)
        page = getattr(table, "page", 1)
        outline.append(OutlineEntry(2, TABLE, caption, page, 10_000 + number))
    return StructureResult(result.blocks, outline, result.warnings, result.columns_detected)
