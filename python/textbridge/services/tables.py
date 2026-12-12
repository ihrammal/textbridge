"""Table recognition and accessible table output.

Tables are found from the word positions the OCR engine already returns: words separated by a
wide gap belong to different cells, and cells whose left edges line up form a column. The result
is always presented for review; nothing is written into the document automatically.

When the geometry is irregular the table is still offered, but with a warning that the
reconstruction may be unreliable. A wrong table is worse than an honest warning, so the module
never hides uncertainty.

Output formats: accessible linear text, CSV, XLSX and table XML for Word. Arabic right-to-left
tables put the first logical column on the right.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Iterable, Optional, Sequence
from xml.sax.saxutils import escape as xml_escape

from .language import line_direction
from .ocr_types import OcrLine, OcrPageResult, OcrSpan, RecognitionDocument, RecognizedPage
from ..i18n import tr

_CAPTION = re.compile(
    r"^\s*(?:table|tab\.|جدول|الجدول)\s*[\d٠-٩]*[:.\-–—]?\s*",
    re.IGNORECASE)
_NUMBER = re.compile(r"^\s*[-+]?[\d٠-٩]+(?:[.,٫][\d٠-٩]+)?\s*%?\s*$")
_BULLET = re.compile(r"^\s*(?:[•●▪◦‣·*\-–—]|\d{1,3}[.)])\s+")


@dataclass(frozen=True)
class TableCell:
    text: str
    row: int
    column: int
    row_span: int = 1
    column_span: int = 1
    header: bool = False
    box: tuple[int, int, int, int] = (0, 0, 0, 0)

    def to_dict(self) -> dict:
        return {"text": self.text, "row": self.row, "column": self.column,
                "row_span": self.row_span, "column_span": self.column_span,
                "header": self.header, "box": list(self.box)}


@dataclass
class Table:
    """One recognized table. The first logical column is column 0."""
    rows: int
    columns: int
    cells: list[list[TableCell]] = field(default_factory=list)
    page: int = 1
    rtl: bool = False
    header_rows: int = 0
    confidence: float = 0.0
    warnings: list[str] = field(default_factory=list)
    caption: str = ""
    box: tuple[int, int, int, int] = (0, 0, 0, 0)

    def cell(self, row: int, column: int) -> Optional[TableCell]:
        if 0 <= row < len(self.cells) and 0 <= column < len(self.cells[row]):
            return self.cells[row][column]
        return None

    def row_texts(self, row: int) -> list[str]:
        if not (0 <= row < len(self.cells)):
            return []
        return [cell.text for cell in self.cells[row]]

    def header_texts(self) -> list[str]:
        if self.header_rows <= 0:
            return []
        return self.row_texts(0)

    def to_dict(self) -> dict:
        return {"rows": self.rows, "columns": self.columns, "page": self.page, "rtl": self.rtl,
                "header_rows": self.header_rows, "confidence": self.confidence,
                "warnings": list(self.warnings), "caption": self.caption, "box": list(self.box),
                "cells": [[cell.to_dict() for cell in row] for row in self.cells]}


def _median(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    middle = len(ordered) // 2
    return float(ordered[middle]) if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2.0


def _gap_threshold(line: OcrLine) -> float:
    heights = [max(1, word.box[3] - word.box[1]) for word in line.words]
    return max(12.0, _median(heights) * 1.15)


def _line_cells(line: OcrLine) -> list[tuple[str, tuple[int, int, int, int]]]:
    """Groups the words of one line into cells using the gaps between word boxes.

    Words are sorted by horizontal position first, because an engine that returns a
    right-to-left line in reading order gives them right to left. The gaps are the same
    whichever direction the words arrive in. Cells are then returned in logical reading
    order so that the text inside a multi-word Arabic cell is not reversed.
    """
    words = sorted((word for word in line.words if word.text.strip()),
                   key=lambda word: (word.box[0], word.box[1]))
    if not words:
        return []
    threshold = _gap_threshold(line)
    groups: list[list[OcrSpan]] = [[words[0]]]
    for word in words[1:]:
        previous = groups[-1][-1]
        if word.box[0] - previous.box[2] >= threshold:
            groups.append([word])
        else:
            groups[-1].append(word)
    if line_direction(line.text) == "rtl":
        groups.reverse()
        for group in groups:
            group.reverse()
    cells: list[tuple[str, tuple[int, int, int, int]]] = []
    for group in groups:
        text = " ".join(word.text.strip() for word in group).strip()
        left = min(word.box[0] for word in group)
        top = min(word.box[1] for word in group)
        right = max(word.box[2] for word in group)
        bottom = max(word.box[3] for word in group)
        if text:
            cells.append((text, (left, top, right, bottom)))
    return cells


def _cluster_columns(rows: list[list[tuple[str, tuple[int, int, int, int]]]]) -> list[float]:
    """Returns sorted column left edges, clustered with a tolerance based on cell heights."""
    heights = [box[3] - box[1] for row in rows for _text, box in row if box[3] > box[1]]
    tolerance = max(10.0, _median(heights) * 1.25)
    edges = sorted(box[0] for row in rows for _text, box in row)
    if not edges:
        return []
    clusters: list[list[float]] = [[edges[0]]]
    for edge in edges[1:]:
        if edge - clusters[-1][-1] <= tolerance:
            clusters[-1].append(edge)
        else:
            clusters.append([edge])
    return [sum(cluster) / len(cluster) for cluster in clusters]


def _assign(edge: float, columns: Sequence[float]) -> int:
    return min(range(len(columns)), key=lambda index: abs(columns[index] - edge))


def _looks_like_header(rows: list[list[str]]) -> bool:
    if len(rows) < 2:
        return False
    first = rows[0]
    if not any(cell.strip() for cell in first):
        return False
    if any(_NUMBER.match(cell) for cell in first):
        return False
    later_numbers = sum(1 for row in rows[1:] for cell in row if _NUMBER.match(cell))
    return later_numbers > 0 or all(len(cell) <= 60 for cell in first)


def detect_page_tables(page: RecognizedPage) -> list[Table]:
    """Finds tables on one recognized page. Returns an empty list when geometry is missing."""
    if page.result is None or not page.result.lines:
        return []
    lines = [line for line in page.result.lines if line.text.strip()]
    tables: list[Table] = []
    index = 0
    while index < len(lines):
        line_cells = _line_cells(lines[index])
        if len(line_cells) < 2:
            index += 1
            continue
        group: list[tuple[OcrLine, list[tuple[str, tuple[int, int, int, int]]]]] = [
            (lines[index], line_cells)]
        cursor = index + 1
        while cursor < len(lines):
            candidate = _line_cells(lines[cursor])
            if len(candidate) < 2:
                break
            group.append((lines[cursor], candidate))
            cursor += 1
        if len(group) >= 2:
            table = _build_table(group, page.number)
            if table is not None:
                tables.append(table)
            index = cursor
        else:
            index += 1
    return tables


def _build_table(group, page_number: int) -> Optional[Table]:
    raw_rows = [cells for _line, cells in group]
    columns = _cluster_columns(raw_rows)
    if len(columns) < 2:
        return None
    # Build rows against the common column layout.
    built: list[list[Optional[tuple[str, tuple[int, int, int, int]]]]] = []
    for cells in raw_rows:
        row: list[Optional[tuple[str, tuple[int, int, int, int]]]] = [None] * len(columns)
        for text, box in cells:
            column = _assign(box[0], columns)
            if row[column] is None:
                row[column] = (text, box)
            else:
                # Two cells landed on the same column: treat it as a merged or irregular cell
                # rather than losing text.
                previous_text, previous_box = row[column]  # type: ignore[misc]
                row[column] = (previous_text + " " + text,
                               (min(previous_box[0], box[0]), min(previous_box[1], box[1]),
                                max(previous_box[2], box[2]), max(previous_box[3], box[3])))
        built.append(row)

    non_empty_per_row = [sum(1 for cell in row if cell is not None) for row in built]
    if sum(1 for count in non_empty_per_row if count >= 2) < max(2, int(len(built) * 0.6)):
        return None
    filled = sum(non_empty_per_row) / max(1, len(built) * len(columns))
    if filled < 0.45:
        return None

    texts = [[(cell[0] if cell is not None else "") for cell in row] for row in built]
    rtl = line_direction(" ".join(" ".join(row) for row in texts)) == "rtl"
    order = list(range(len(columns)))
    if rtl:
        order.reverse()
    rows = len(texts)
    header_rows = 1 if _looks_like_header(texts) else 0
    warnings: list[str] = []
    irregular = [number + 1 for number, count in enumerate(non_empty_per_row) if count != len(columns)]
    if irregular:
        warnings.append(tr("Rows {0} do not have the same number of cells. Merged cells may have "
                           "been detected incorrectly; check the source image.",
                           ", ".join(str(number) for number in irregular[:8])))
    confidence = filled
    if confidence < 0.75:
        warnings.append(tr("Table reconstruction is uncertain. Review every cell against the "
                           "source image before relying on it."))
    if not header_rows:
        warnings.append(tr("No column headings were detected. Check whether the first row is a "
                           "heading and mark it during review."))
    # A caption is usually the line immediately before the table. The caller can supply it.
    cells: list[list[TableCell]] = []
    for row_number, row in enumerate(built):
        converted: list[TableCell] = []
        for logical in order:
            cell = row[logical]
            text = cell[0] if cell is not None else ""
            box = cell[1] if cell is not None else (0, 0, 0, 0)
            converted.append(TableCell(text, row_number, len(converted), 1, 1,
                                       row_number < header_rows, box))
        cells.append(converted)
    left = min((line.box[0] for line, _cells in group), default=0)
    top = min((line.box[1] for line, _cells in group), default=0)
    right = max((line.box[2] for line, _cells in group), default=0)
    bottom = max((line.box[3] for line, _cells in group), default=0)
    return Table(rows, len(columns), cells, page_number, rtl, header_rows, confidence, warnings,
                 "", (left, top, right, bottom))


def detect_tables(document: RecognitionDocument, caption_lines: Optional[dict[int, str]] = None) -> list[Table]:
    """Finds tables on every page of a recognized document."""
    tables: list[Table] = []
    for page in document.pages:
        found = detect_page_tables(page)
        if not found and (page.result is None or not page.result.lines):
            # Text taken from a digital PDF, an opened text file or an edited page has no word
            # positions. Tab or pipe separated rows are still a table.
            found = detect_text_tables(page.text or "")
            for table in found:
                table.page = page.number
        if found and caption_lines and page.number in caption_lines:
            found[0].caption = caption_lines[page.number]
        tables.extend(found)
    return tables


def detect_text_tables(text: str) -> list[Table]:
    """Finds pipe-, tab- or aligned-space tables in already recognized plain text."""
    lines = [line for line in text.splitlines() if line.strip()]
    tables: list[Table] = []
    group: list[str] = []

    def flush() -> None:
        nonlocal group
        if len(group) < 2:
            group = []
            return
        split_rows: list[list[str]] = []
        for line in group:
            if "\t" in line:
                split_rows.append([cell.strip() for cell in line.split("\t")])
            elif "|" in line:
                split_rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
            else:
                split_rows.append([cell.strip() for cell in re.split(r"\s{2,}", line.strip())])
        width = max(len(row) for row in split_rows)
        if width < 2 or sum(1 for row in split_rows if len(row) >= 2) < 2:
            group = []
            return
        if not any("\t" in line or "|" in line for line in group):
            # Rows split only by wide spaces are weak evidence: two spaces after a full stop are
            # common in prose. Require three rows that all have the same number of cells.
            if len(split_rows) < 3 or len({len(row) for row in split_rows}) != 1:
                group = []
                return
        split_rows = [row + [""] * (width - len(row)) for row in split_rows]
        rtl = line_direction(" ".join(" ".join(row) for row in split_rows)) == "rtl"
        header_rows = 1 if _looks_like_header(split_rows) else 0
        cells = [[TableCell(text, r, c, 1, 1, r < header_rows) for c, text in enumerate(row)]
                 for r, row in enumerate(split_rows)]
        warnings = [] if header_rows else [tr("No column headings were detected.")]
        tables.append(Table(len(split_rows), width, cells, 1, rtl, header_rows, 1.0, warnings))
        group = []

    for line in lines:
        if "\t" in line or "|" in line or re.search(r"\S\s{2,}\S", line):
            group.append(line)
        else:
            flush()
    flush()
    return tables


def cell_navigation(table: Table, row: int, column: int, key: str) -> tuple[int, int]:
    """Keyboard movement between cells. Returns the new (row, column)."""
    if table.rows <= 0 or table.columns <= 0:
        return 0, 0
    row = max(0, min(table.rows - 1, row))
    column = max(0, min(table.columns - 1, column))
    key = key.lower()
    if key in ("up", "arrowup"):
        row = max(0, row - 1)
    elif key in ("down", "arrowdown"):
        row = min(table.rows - 1, row + 1)
    elif key in ("left", "arrowleft"):
        column = max(0, column - 1)
    elif key in ("right", "arrowright"):
        column = min(table.columns - 1, column + 1)
    elif key == "home":
        column = 0
    elif key == "end":
        column = table.columns - 1
    elif key == "tab":
        column += 1
        if column >= table.columns:
            column = 0
            row = min(table.rows - 1, row + 1)
    elif key in ("shift+tab", "shift-tab"):
        column -= 1
        if column < 0:
            column = table.columns - 1
            row = max(0, row - 1)
    return row, column


def set_cell_text(table: Table, row: int, column: int, text: str) -> Table:
    """Returns a corrected copy of the table. The original object is not modified."""
    cells = [list(row_cells) for row_cells in table.cells]
    if not (0 <= row < len(cells)) or not (0 <= column < len(cells[row])):
        raise IndexError(tr("The cell number is outside the table."))
    cells[row][column] = replace(cells[row][column], text=str(text))
    return replace(table, cells=cells)


def table_to_text(table: Table, number: int = 1) -> str:
    """Accessible linear form: each data cell is read with its column heading."""
    direction = tr("right to left") if table.rtl else tr("left to right")
    lines = [tr("Table {0}. {1} rows, {2} columns, {3}.", number, table.rows, table.columns, direction),
             tr("Table reconstruction is approximate. Check it against the source image.")]
    if table.warnings:
        lines.extend(tr("Warning: {0}", warning) for warning in table.warnings)
    headers = table.header_texts()
    start = table.header_rows
    if headers:
        lines.append(tr("Column headings: {0}", "; ".join(
            tr("Column {0}: {1}", index, text) for index, text in enumerate(headers, 1))))
    for row_number in range(start, table.rows):
        parts = []
        for column_number, text in enumerate(table.row_texts(row_number), 1):
            heading = headers[column_number - 1] if column_number <= len(headers) and headers[
                column_number - 1] else tr("Column {0}", column_number)
            parts.append(f"{heading}: {text}")
        lines.append(tr("Row {0}: {1}", row_number - start + 1, "; ".join(parts)))
    return "\n".join(lines) + "\n"


def tables_to_text(tables: Sequence[Table]) -> str:
    return "\n\n".join(table_to_text(table, number) for number, table in enumerate(tables, 1))


def table_to_csv_rows(table: Table) -> list[list[str]]:
    return [table.row_texts(row) for row in range(table.rows)]


def export_csv(path: Path, tables: Sequence[Table], source: Optional[Path] = None) -> Path:
    """One CSV file. Multiple tables are separated by a title row and one blank row."""
    from .exporters import ExportError, ensure_not_source

    ensure_not_source(Path(path), source)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    for number, table in enumerate(tables, 1):
        if number > 1:
            writer.writerow([])
        writer.writerow([f"Table {number}"])
        for row in table_to_csv_rows(table):
            writer.writerow(row)
    data = ("\ufeff" + buffer.getvalue()).encode("utf-8")
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(data)
    except OSError as error:
        raise ExportError(tr("The CSV file could not be saved: {0}", path)) from error
    return Path(path)


def _sheet_name(number: int) -> str:
    return f"Table {number}"


def _column_letter(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _sheet_xml(table: Table) -> str:
    rows: list[str] = []
    for row_number in range(table.rows):
        cells: list[str] = []
        for column_number, text in enumerate(table.row_texts(row_number)):
            reference = f"{_column_letter(column_number)}{row_number + 1}"
            style = ' s="1"' if row_number < table.header_rows else ""
            cells.append(f'<c r="{reference}" t="inlineStr"{style}><is><t xml:space="preserve">'
                         f"{xml_escape(text)}</t></is></c>")
        rows.append(f'<row r="{row_number + 1}">' + "".join(cells) + "</row>")
    column_count = max(1, table.columns)
    columns = "".join(f'<col min="{index + 1}" max="{index + 1}" width="24" customWidth="1"/>'
                      for index in range(column_count))
    freeze = ""
    if table.header_rows:
        freeze = ('<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
                  'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f"{freeze}<cols>{columns}</cols><sheetData>" + "".join(rows) + "</sheetData></worksheet>")


def export_xlsx(path: Path, tables: Sequence[Table], source: Optional[Path] = None) -> Path:
    """A real Excel workbook with one sheet per table and a repeated, bold header row."""
    from .exporters import ExportError, ensure_not_source

    ensure_not_source(Path(path), source)
    if not tables:
        raise ExportError(tr("There are no tables to export."))
    content_types = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
                     '<Default Extension="xml" ContentType="application/xml"/>',
                     '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
                     '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>']
    for number in range(1, len(tables) + 1):
        content_types.append(f'<Override PartName="/xl/worksheets/sheet{number}.xml" '
                             'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
    content_types.append("</Types>")
    sheets = "".join(f'<sheet name="{xml_escape(_sheet_name(number), {chr(34): "&quot;"})}" '
                     f'sheetId="{number}" r:id="rId{number}"/>'
                     for number in range(1, len(tables) + 1))
    workbook = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                f"<sheets>{sheets}</sheets></workbook>")
    rels = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    for number in range(1, len(tables) + 1):
        rels.append(f'<Relationship Id="rId{number}" '
                    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                    f'Target="worksheets/sheet{number}.xml"/>')
    rels.append(f'<Relationship Id="rId{len(tables) + 1}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
                'Target="styles.xml"/>')
    rels.append("</Relationships>")
    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" '
                 'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
                 'Target="xl/workbook.xml"/></Relationships>')
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<fonts count="2"><font><sz val="11"/><name val="Segoe UI"/></font>'
              '<font><b/><sz val="11"/><name val="Segoe UI"/></font></fonts>'
              '<fills count="2"><fill><patternFill patternType="none"/></fill>'
              '<fill><patternFill patternType="gray125"/></fill></fills>'
              '<borders count="1"><border/></borders>'
              '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
              '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
              '</styleSheet>')
    buffer = io.BytesIO()
    try:
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
            package.writestr("[Content_Types].xml", "".join(content_types))
            package.writestr("_rels/.rels", root_rels)
            package.writestr("xl/workbook.xml", workbook)
            package.writestr("xl/_rels/workbook.xml.rels", "".join(rels))
            package.writestr("xl/styles.xml", styles)
            for number, table in enumerate(tables, 1):
                package.writestr(f"xl/worksheets/sheet{number}.xml", _sheet_xml(table))
    except (OSError, ValueError) as error:
        raise ExportError(tr("The Excel workbook could not be prepared.")) from error
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(buffer.getvalue())
    except OSError as error:
        raise ExportError(tr("The Excel workbook could not be saved: {0}", path)) from error
    return Path(path)


def table_docx_xml(table: Table) -> str:
    """WordprocessingML for one table, with a repeating header row and RTL direction."""
    from .exporters import _W  # the shared namespace used by the Word writer

    direction = '<w:bidiVisual/>' if table.rtl else ""
    rows: list[str] = []
    for row_number in range(table.rows):
        header = row_number < table.header_rows
        row_properties = "<w:trPr>" + ("<w:tblHeader/>" if header else "") + "</w:trPr>"
        cells: list[str] = []
        for text in table.row_texts(row_number):
            run_properties = "<w:rPr><w:b/></w:rPr>" if header else "<w:rPr/>"
            paragraph_properties = "<w:pPr><w:bidi/></w:pPr>" if table.rtl else "<w:pPr/>"
            cells.append("<w:tc><w:tcPr/>" + "<w:p>" + paragraph_properties +
                         '<w:r>' + run_properties + '<w:t xml:space="preserve">' +
                         xml_escape(text) + "</w:t></w:r></w:p></w:tc>")
        rows.append("<w:tr>" + row_properties + "".join(cells) + "</w:tr>")
    width = max(1, table.columns)
    grid = "".join('<w:gridCol w:w="' + str(max(600, 9000 // width)) + '"/>' for _ in range(width))
    return ("<w:tbl><w:tblPr>" + direction + '<w:tblW w:w="0" w:type="auto"/></w:tblPr>'
            f"<w:tblGrid>{grid}</w:tblGrid>" + "".join(rows) + "</w:tbl>")
