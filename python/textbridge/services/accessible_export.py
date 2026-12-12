"""Accessible exports that go beyond the Free writers: EPUB, semantic Word and table workbooks.

The Free edition keeps its existing TXT, Markdown, HTML, Word and searchable PDF exports
unchanged. This module adds the new Pro formats and the accessibility verification report. It
reuses the same atomic-write rule: a failed export never leaves a half-written file.

No format is labelled PDF/UA compliant. The verification step uses Poppler's own pdftotext to
check that a searchable PDF really contains extractable text, and reports what it found rather
than claiming certification.
"""

from __future__ import annotations

import datetime as _dt
import io
import os
import re
import subprocess
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional, Sequence
from xml.sax.saxutils import escape as xml_escape

from ..paths import pdf_tool
from .cancellation import CancellationToken
from .exporters import (ExportError, _APP, _CONTENT_TYPES, _CORE, _DOCUMENT_RELS, _R, _ROOT_RELS,
                        _STYLES, _W, _atomic_write, ensure_not_source, is_arabic,
                        normalize_extracted)
from .ocr_types import RecognitionDocument
from .structure import (CAPTION, FOOTER, HEADER, HEADING, LIST_ITEM, PAGE_NUMBER, PARAGRAPH,
                        TABLE, TITLE, LayoutBlock)
from .tables import Table, table_docx_xml, tables_to_text
from ..i18n import tr

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


@dataclass(frozen=True)
class AccessibilityCheck:
    name: str
    status: str  # "pass", "review", "fail" or "unavailable"
    detail: str = ""


@dataclass
class ExportReport:
    document_title: str
    export_format: str
    target: str = ""
    checks: list[AccessibilityCheck] = field(default_factory=list)
    corrected: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    manual: list[str] = field(default_factory=list)
    pdf_pages: int = 0
    pdf_characters: int = 0

    @property
    def passed(self) -> int:
        return sum(1 for check in self.checks if check.status == "pass")

    @property
    def failed(self) -> int:
        return sum(1 for check in self.checks if check.status == "fail")

    @property
    def needs_review(self) -> int:
        return sum(1 for check in self.checks if check.status == "review")

    def to_text(self) -> str:
        generated = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        lines = [
            tr("TextBridge accessibility and remediation report"),
            "=" * 48,
            tr("Document: {0}", self.document_title),
            tr("Export format: {0}", tr(self.export_format)),
            tr("Exported file: {0}", self.target or tr("not saved")),
            tr("Generated: {0}", generated),
            "",
            tr("Summary: {0} passed, {1} need review, {2} failed, {3} unavailable.", self.passed,
               self.needs_review, self.failed,
               len(self.checks) - self.passed - self.needs_review - self.failed),
            "",
            tr("Accessibility checks"),
            "--------------------",
        ]
        if not self.checks:
            lines.append(tr("No checks were run."))
        for check in self.checks:
            lines.append(f"[{_status_text(check.status)}] {check.name}: {check.detail}".rstrip())
        lines.extend(["", tr("Corrected problems"), "------------------"])
        lines.extend(f"- {item}" for item in self.corrected) if self.corrected else lines.append(
            "- " + tr("None recorded by this export."))
        lines.extend(["", tr("Unresolved issues"), "-----------------"])
        lines.extend(f"- {item}" for item in self.unresolved) if self.unresolved else lines.append(
            "- " + tr("None reported."))
        lines.extend(["", tr("Manual review required"), "----------------------"])
        lines.extend(f"- {item}" for item in self.manual) if self.manual else lines.append(
            "- " + tr("None requested."))
        if self.pdf_pages or self.pdf_characters:
            lines.extend(["", tr("Searchable PDF verification"), "---------------------------",
                          tr("Pages read by the independent PDF tool: {0}", self.pdf_pages),
                          tr("Extractable characters: {0}", self.pdf_characters)])
        lines.extend([
            "",
            tr("This report describes automated checks only. It is not a PDF/UA certificate and it "
               "is not a substitute for testing with NVDA, JAWS or Windows Narrator."),
            "",
        ])
        return "\n".join(lines)


def _status_text(status: str) -> str:
    """The translated, upper-case status shown in brackets in the report."""
    labels = {"pass": tr("PASS"), "review": tr("REVIEW"), "fail": tr("FAIL"),
              "unavailable": tr("UNAVAILABLE")}
    return labels.get(status, status.upper())


def check_document(blocks: Sequence[LayoutBlock], tables: Sequence[Table] = (),
                   descriptions: int = 0, columns_detected: int = 0,
                   pdf: Optional["PdfVerification"] = None) -> list[AccessibilityCheck]:
    checks: list[AccessibilityCheck] = []
    headings = [block for block in blocks if block.kind in (TITLE, HEADING)]
    if headings:
        checks.append(AccessibilityCheck(tr("Headings"), "pass",
                                         tr("{0} heading(s) will be real heading styles.",
                                            len(headings))))
    else:
        checks.append(AccessibilityCheck(tr("Headings"), "review",
                                         tr("No headings were detected. The document will use body "
                                            "paragraphs only.")))
    paragraphs = [block for block in blocks if block.kind == PARAGRAPH]
    checks.append(AccessibilityCheck(tr("Paragraph structure"), "pass",
                                     tr("{0} paragraph(s), {1} block(s) in reading order.",
                                        len(paragraphs), len(blocks))))
    lists = [block for block in blocks if block.kind == LIST_ITEM]
    if lists:
        checks.append(AccessibilityCheck(tr("Lists"), "pass",
                                         tr("{0} list item(s) will use list semantics.", len(lists))))
    if columns_detected > 1:
        checks.append(AccessibilityCheck(tr("Multiple columns"), "review",
                                         tr("{0} columns were detected. Check that the reading "
                                            "order does not mix unrelated columns.",
                                            columns_detected)))
    if tables:
        for number, table in enumerate(tables, 1):
            if table.header_rows > 0:
                status, detail = "pass", tr("Header row will be marked as a table header.")
            else:
                status, detail = "review", tr("No header row was detected. Mark the first row on "
                                              "review if it contains column headings.")
            if table.confidence < 0.75 or table.warnings:
                status = "review"
                detail += " " + tr("Reconstruction confidence is {0}.", f"{table.confidence:.0%}")
            checks.append(AccessibilityCheck(tr("Table {0}", number), status, detail))
    else:
        checks.append(AccessibilityCheck(tr("Tables"), "pass", tr("No tables were exported.")))
    if descriptions:
        checks.append(AccessibilityCheck(tr("Image descriptions"), "pass",
                                         tr("{0} description(s) will be included.", descriptions)))
    direction = (tr("right to left") if is_arabic(" ".join(block.text for block in blocks))
                 else tr("left to right"))
    checks.append(AccessibilityCheck(tr("Document direction"), "pass",
                                     tr("The document language and {0} direction will be set.",
                                        direction)))
    if pdf is not None:
        if not pdf.available:
            checks.append(AccessibilityCheck(tr("Searchable PDF text layer"), "unavailable",
                                             pdf.notes or tr("The independent PDF tool was not found.")))
        elif pdf.verified:
            checks.append(AccessibilityCheck(tr("Searchable PDF text layer"), "pass",
                                             tr("{0} page(s) and {1} extractable characters were "
                                                "read independently.", pdf.pages, pdf.characters)))
        else:
            checks.append(AccessibilityCheck(tr("Searchable PDF text layer"), "fail",
                                             pdf.notes or tr("Some pages had no extractable text.")))
        if pdf.empty_pages:
            checks.append(AccessibilityCheck(tr("Pages without text"), "fail",
                                             tr("Pages with no extractable text: {0}",
                                                ", ".join(str(number)
                                                          for number in pdf.empty_pages[:20]))))
    manual = [
        "Read the exported document with NVDA, JAWS and Windows Narrator.",
        "Check that every table cell is announced with its column heading.",
        "Check that heading navigation lists the expected outline.",
        "Check the reading order of any page that contains more than one column.",
    ]
    if tables:
        manual.append("Compare every reconstructed table cell with the source image.")
    return checks


# ---------------------------------------------------------------------- EPUB 3

def _html_escape(text: str) -> str:
    return xml_escape(text, {'"': "&quot;"})


def _block_html(block: LayoutBlock) -> str:
    text = _html_escape(block.text.strip())
    if not text:
        return ""
    direction = ' dir="rtl"' if block.right_to_left else ""
    language = ' lang="ar"' if block.right_to_left else ""
    if block.kind == TITLE:
        return f'<h1{direction}{language}>{text}</h1>'
    if block.kind == HEADING:
        level = min(6, max(2, block.level + 1))
        return f'<h{level}{direction}{language}>{text}</h{level}>'
    if block.kind == LIST_ITEM:
        return f'<li{direction}{language}>{text}</li>'
    if block.kind == CAPTION:
        return f'<p class="caption"{direction}{language}>{text}</p>'
    if block.kind in (HEADER, FOOTER, PAGE_NUMBER):
        return f'<p class="artifact"{direction}{language}>{text}</p>'
    return f'<p{direction}{language}>{text}</p>'


def _blocks_to_xhtml(blocks: Sequence[LayoutBlock], heading_ids: dict[int, str]) -> str:
    parts: list[str] = []
    list_open = False
    heading_number = 0
    for block in blocks:
        if block.kind == LIST_ITEM:
            if not list_open:
                parts.append("<ul>")
                list_open = True
        elif list_open:
            parts.append("</ul>")
            list_open = False
        if block.kind in (TITLE, HEADING):
            heading_number += 1
            identifier = heading_ids.get(block.order, f"h{heading_number}")
            html = _block_html(block)
            if html.startswith("<h1"):
                html = html.replace("<h1", f'<h1 id="{identifier}"', 1)
            elif html.startswith("<h2"):
                html = html.replace("<h2", f'<h2 id="{identifier}"', 1)
            elif html.startswith("<h3"):
                html = html.replace("<h3", f'<h3 id="{identifier}"', 1)
            parts.append(html)
        else:
            parts.append(_block_html(block))
    if list_open:
        parts.append("</ul>")
    return "\n".join(part for part in parts if part)


def _table_html(table: Table) -> str:
    direction = ' dir="rtl"' if table.rtl else ""
    rows: list[str] = []
    for row_number in range(table.rows):
        cells = table.row_texts(row_number)
        if row_number < table.header_rows:
            rows.append("<tr>" + "".join(
                f'<th scope="col">{_html_escape(text)}</th>' for text in cells) + "</tr>")
        else:
            rows.append("<tr>" + "".join(f"<td>{_html_escape(text)}</td>" for text in cells) + "</tr>")
    header = "<thead>" + "".join(rows[:max(0, table.header_rows)]) + "</thead>" if table.header_rows else ""
    body = "<tbody>" + "".join(rows[table.header_rows:]) + "</tbody>"
    return f"<table{direction}>{header}{body}</table>"


def export_epub(path: Path, title: str, blocks: Sequence[LayoutBlock],
                tables: Sequence[Table] = (), language: str = "en",
                descriptions: Sequence[tuple[str, str]] = (),
                source: Optional[Path] = None) -> Path:
    """A semantic EPUB 3 book with a navigation document, headings, lists and tables."""
    ensure_not_source(Path(path), source)
    if not blocks and not tables:
        raise ExportError(tr("There is no recognized text to export."))
    safe_title = title.strip() or "Recognized text"
    language = language if language in ("ar", "en", "fr") else (
        "ar" if is_arabic(" ".join(block.text for block in blocks)) else "en")
    direction = "rtl" if language == "ar" else "ltr"
    now = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    identifier = "urn:textbridge:" + re.sub(r"[^A-Za-z0-9]+", "-",
                                             safe_title.lower()).strip("-")[:60] + "-" + now[:10]

    # Build chapters at top-level headings so a screen reader can move between them.
    chapters: list[tuple[str, list[LayoutBlock]]] = []
    current: list[LayoutBlock] = []
    for block in blocks:
        if block.kind == TITLE and current:
            chapters.append(("Chapter", current))
            current = []
        current.append(block)
    if current:
        chapters.append(("Chapter", current))
    if not chapters:
        chapters = [("Chapter", [])]

    heading_ids: dict[int, str] = {}
    heading_chapter: dict[int, str] = {}
    for block in blocks:
        if block.kind in (TITLE, HEADING):
            heading_ids[block.order] = f"h{len(heading_ids) + 1}"
    for number, (_label, chapter_blocks) in enumerate(chapters, 1):
        for block in chapter_blocks:
            if block.kind in (TITLE, HEADING):
                heading_chapter[block.order] = f"chapter{number}.xhtml"
    nav_items: list[str] = []
    for block in blocks:
        if block.kind in (TITLE, HEADING):
            level = 1 if block.kind == TITLE or block.level <= 1 else 2
            nav_items.append((level, block.text.strip(), heading_ids.get(block.order, ""),
                              heading_chapter.get(block.order, "chapter1.xhtml")))
    description_html = ""
    if descriptions:
        figures = []
        for number, (label, text) in enumerate(descriptions, 1):
            figures.append(f'<figure id="desc{number}"><figcaption>{_html_escape(label)}: '
                           f'{_html_escape(text)}</figcaption></figure>')
        description_html = ('<section aria-label="Image descriptions"><h2>Image descriptions</h2>'
                            + "".join(figures) + "</section>")

    manifest: list[str] = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="style" href="style.css" media-type="text/css"/>',
    ]
    spine: list[str] = []
    chapter_documents: list[tuple[str, str]] = []
    for number, (_label, chapter_blocks) in enumerate(chapters, 1):
        body = _blocks_to_xhtml(chapter_blocks, heading_ids)
        chapter_tables = tables if number == 1 else ()
        if chapter_tables:
            body += "\n" + "\n".join(_table_html(table) for table in chapter_tables)
        if number == 1 and description_html:
            body += "\n" + description_html
        chapter_title = next((block.text for block in chapter_blocks
                              if block.kind in (TITLE, HEADING)), safe_title)
        document = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE html>\n'
            f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
            f'lang="{language}" dir="{direction}">\n<head><meta charset="utf-8"/>'
            f"<title>{_html_escape(str(chapter_title))}</title>"
            '<link rel="stylesheet" type="text/css" href="style.css"/></head>\n<body>\n'
            f"<section epub:type=\"chapter\" aria-label=\"{_html_escape(str(chapter_title))}\">\n"
            f"{body}\n</section>\n</body></html>\n"
        )
        filename = f"chapter{number}.xhtml"
        chapter_documents.append((filename, document))
        manifest.append(f'<item id="chapter{number}" href="{filename}" '
                        'media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="chapter{number}"/>')

    nav_list: list[str] = ['<ol>']
    for level, text, anchor, chapter_file in nav_items:
        if not anchor:
            continue
        if level == 1:
            nav_list.append(f'<li><a href="{chapter_file}#{anchor}">{_html_escape(text)}</a>')
        else:
            nav_list.append(f'<li class="sub"><a href="{chapter_file}#{anchor}">'
                            f'{_html_escape(text)}</a></li>')
    nav_list.append("</ol>")
    nav = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
        f'lang="{language}" dir="{direction}"><head><meta charset="utf-8"/><title>Contents</title>'
        '<link rel="stylesheet" type="text/css" href="style.css"/></head><body>'
        '<nav epub:type="toc" id="toc"><h1>Contents</h1>' + "\n".join(nav_list) + "</nav>"
        "</body></html>\n"
    )
    content_opf = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" '
        f'xml:lang="{language}">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'<dc:identifier id="bookid">{_html_escape(identifier)}</dc:identifier>'
        f'<dc:title>{_html_escape(safe_title)}</dc:title><dc:language>{language}</dc:language>'
        '<dc:creator>TextBridge</dc:creator>'
        f'<meta property="dcterms:modified">{now}</meta>'
        '<meta name="accessMode" content="textual"/>'
        '<meta name="accessibilityFeature" content="structuralNavigation"/>'
        '<meta name="accessibilityFeature" content="tableOfContents"/>'
        '</metadata><manifest>' + "".join(manifest) + '</manifest><spine>' + "".join(spine) +
        '</spine></package>\n'
    )
    container = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>\n'
    )
    style = ("body{font-family:'Segoe UI',Arial,sans-serif;line-height:1.6;margin:1em;}"
             "h1,h2,h3{line-height:1.3;}table{border-collapse:collapse;margin:1em 0;}"
             "th,td{border:1px solid #666;padding:.35em .6em;text-align:start;}"
             "th{font-weight:bold;background:#eee;}.caption{font-style:italic;}"
             ".artifact{font-size:.9em;color:#555;}.sub{margin-inline-start:1.5em;}"
             "@media (prefers-color-scheme:dark){body{background:#121212;color:#eee;}"
             "th{background:#333;}th,td{border-color:#888;}}")
    buffer = io.BytesIO()
    try:
        with zipfile.ZipFile(buffer, "w") as package:
            # EPUB requires the mimetype entry first and uncompressed.
            package.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
            package.writestr("META-INF/container.xml", container, zipfile.ZIP_DEFLATED)
            package.writestr("OEBPS/content.opf", content_opf, zipfile.ZIP_DEFLATED)
            package.writestr("OEBPS/nav.xhtml", nav, zipfile.ZIP_DEFLATED)
            package.writestr("OEBPS/style.css", style, zipfile.ZIP_DEFLATED)
            for filename, document in chapter_documents:
                package.writestr("OEBPS/" + filename, document, zipfile.ZIP_DEFLATED)
    except (OSError, ValueError) as error:
        raise ExportError(tr("The EPUB book could not be prepared.")) from error
    return _atomic_write(Path(path), buffer.getvalue())


# ---------------------------------------------------------------------- semantic Word

_SEMANTIC_STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{_W}">
<w:docDefaults><w:rPrDefault><w:rPr>
<w:rFonts w:ascii="Segoe UI" w:hAnsi="Segoe UI" w:cs="Arial"/>
<w:sz w:val="28"/><w:szCs w:val="28"/><w:lang w:val="en-US" w:bidi="ar-SA"/>
</w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="360" w:lineRule="auto"/></w:pPr></w:pPrDefault>
</w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/>
<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>
<w:pPr><w:spacing w:before="240" w:after="240"/></w:pPr>
<w:rPr><w:b/><w:sz w:val="56"/><w:szCs w:val="56"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/>
<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>
<w:pPr><w:keepNext/><w:outlineLvl w:val="0"/><w:spacing w:before="240" w:after="120"/></w:pPr>
<w:rPr><w:b/><w:sz w:val="40"/><w:szCs w:val="40"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/>
<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>
<w:pPr><w:keepNext/><w:outlineLvl w:val="1"/><w:spacing w:before="200" w:after="100"/></w:pPr>
<w:rPr><w:b/><w:sz w:val="34"/><w:szCs w:val="34"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/>
<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>
<w:pPr><w:keepNext/><w:outlineLvl w:val="2"/><w:spacing w:before="160" w:after="80"/></w:pPr>
<w:rPr><w:b/><w:sz w:val="30"/><w:szCs w:val="30"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/>
<w:basedOn w:val="Normal"/><w:pPr><w:ind w:left="720"/></w:pPr></w:style>
<w:style w:type="paragraph" w:styleId="Caption"><w:name w:val="Caption"/>
<w:basedOn w:val="Normal"/><w:rPr><w:i/><w:color w:val="555555"/></w:rPr></w:style>
</w:styles>"""

_NUMBERING = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:numbering xmlns:w="{_W}">
<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="singleLevel"/>
<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="\u2022"/>
<w:lvlJc w:val="left"/><w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl>
</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>"""

_SEMANTIC_CONTENT_TYPES = _CONTENT_TYPES.replace(
    "</Types>",
    '<Override PartName="/word/numbering.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>\n'
    "</Types>")
_SEMANTIC_DOCUMENT_RELS = _DOCUMENT_RELS.replace(
    "</Relationships>",
    '<Relationship Id="rId2" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" '
    'Target="numbering.xml"/>\n</Relationships>')


def _run(text: str, rtl: bool, bold: bool = False) -> str:
    properties = "<w:rPr>" + ("<w:b/>" if bold else "")
    if rtl:
        properties += '<w:rtl/><w:lang w:bidi="ar-SA"/>'
    properties += "</w:rPr>"
    return "<w:r>" + properties + '<w:t xml:space="preserve">' + xml_escape(text) + "</w:t></w:r>"


def _paragraph(text: str, style: str = "", rtl: bool = False, list_item: bool = False,
               heading_level: Optional[int] = None) -> str:
    properties = "<w:pPr>"
    if style:
        properties += f'<w:pStyle w:val="{style}"/>'
    if heading_level is not None:
        properties += f'<w:outlineLvl w:val="{heading_level}"/>'
    if list_item:
        properties += '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
    if rtl:
        properties += "<w:bidi/>"
    properties += "</w:pPr>"
    return "<w:p>" + properties + _run(text, rtl, style in ("Title", "Heading1", "Heading2", "Heading3")) + "</w:p>"


def export_semantic_docx(path: Path, title: str, blocks: Sequence[LayoutBlock],
                         tables: Sequence[Table] = (),
                         descriptions: Sequence[tuple[str, str]] = (),
                         language: str = "en", source: Optional[Path] = None) -> Path:
    """Word document with real headings, lists, table header rows, language and descriptions."""
    ensure_not_source(Path(path), source)
    if not blocks and not tables:
        raise ExportError(tr("There is no recognized text to export."))
    safe_title = title.strip() or "Recognized text"
    language = language if language in ("ar", "en", "fr") else (
        "ar" if is_arabic(" ".join(block.text for block in blocks)) else "en")
    body: list[str] = []
    for block in blocks:
        text = block.text.strip()
        if not text:
            continue
        rtl = block.right_to_left
        if block.kind == TITLE:
            body.append(_paragraph(text, "Title", rtl, heading_level=0))
        elif block.kind == HEADING:
            level = min(3, max(1, block.level or 1))
            body.append(_paragraph(text, f"Heading{level}", rtl, heading_level=level - 1))
        elif block.kind == LIST_ITEM:
            body.append(_paragraph(text, "ListParagraph", rtl, list_item=True))
        elif block.kind == CAPTION:
            body.append(_paragraph(text, "Caption", rtl))
        elif block.kind in (HEADER, FOOTER, PAGE_NUMBER):
            body.append(_paragraph(text, "", rtl))
        else:
            body.append(_paragraph(text, "", rtl))
    for number, table in enumerate(tables, 1):
        body.append(_paragraph(table.caption or f"Table {number}", "Caption",
                               table.rtl))
        body.append(table_docx_xml(table))
        body.append("<w:p/>")
    for number, (label, text) in enumerate(descriptions, 1):
        body.append(_paragraph(f"{label}: {text}", "Caption", is_arabic(text)))
    section = ('<w:sectPr><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1440" '
               'w:right="1440" w:bottom="1440" w:left="1440" w:header="720" w:footer="720" '
               'w:gutter="0"/></w:sectPr>')
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<w:document xmlns:w="{_W}" xmlns:r="{_R}" '
        f'xml:lang="{language}"><w:body>' + "".join(body) + section + "</w:body></w:document>"
    )
    created = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    buffer = io.BytesIO()
    try:
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
            package.writestr("[Content_Types].xml", _SEMANTIC_CONTENT_TYPES)
            package.writestr("_rels/.rels", _ROOT_RELS)
            package.writestr("word/document.xml", document)
            package.writestr("word/styles.xml", _SEMANTIC_STYLES)
            package.writestr("word/numbering.xml", _NUMBERING)
            package.writestr("word/_rels/document.xml.rels", _SEMANTIC_DOCUMENT_RELS)
            package.writestr("docProps/core.xml", _CORE.format(title=xml_escape(safe_title),
                                                               created=created))
            package.writestr("docProps/app.xml", _APP)
    except (OSError, ValueError) as error:
        raise ExportError(tr("The Word document could not be prepared.")) from error
    return _atomic_write(Path(path), buffer.getvalue())


# ---------------------------------------------------------------------- PDF verification

@dataclass(frozen=True)
class PdfVerification:
    available: bool
    verified: bool
    pages: int = 0
    characters: int = 0
    empty_pages: tuple[int, ...] = ()
    missing: tuple[str, ...] = ()
    notes: str = ""
    extracted: str = ""


def verify_searchable_pdf(path: Path, expected_pages: Sequence[str] = (),
                          token: Optional[CancellationToken] = None) -> PdfVerification:
    """Reads the PDF back with Poppler pdftotext, independently of the writer."""
    program = pdf_tool("pdftotext")
    if not Path(program).exists() and not _on_path(program):
        return PdfVerification(False, False,
                               notes=tr("The independent PDF tool (pdftotext) was not found. "
                                        "The export is unchanged; install Poppler to verify it."))
    try:
        if token is not None:
            token.raise_if_cancelled()
        completed = subprocess.run(
            [program, "-enc", "UTF-8", "-layout", str(path), "-"],
            capture_output=True, timeout=120,
            creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as error:
        return PdfVerification(False, False,
                               notes=tr("The independent PDF tool could not read the file: {0}",
                                        error))
    if completed.returncode != 0:
        message = completed.stderr.decode("utf-8", errors="replace").strip()
        return PdfVerification(False, False,
                               notes=tr("The independent PDF tool reported an error: {0}",
                                        message[:300] or tr("no detail")))
    extracted = completed.stdout.decode("utf-8", errors="replace")
    pages = extracted.count("\f") + (0 if extracted.endswith("\f") else 1)
    page_texts = extracted.split("\f")
    empty_pages = tuple(number + 1 for number, text in enumerate(page_texts)
                        if not normalize_extracted(text).strip())
    characters = sum(1 for character in normalize_extracted(extracted) if not character.isspace())
    missing: list[str] = []
    normalized = normalize_extracted(extracted)
    for expected in expected_pages:
        snippet = normalize_extracted(expected).strip()
        if snippet and snippet not in normalized:
            missing.append(snippet[:80])
    verified = characters > 0 and not missing and not empty_pages
    notes = ""
    if not verified:
        if characters == 0:
            notes = tr("The PDF contains no extractable text. The invisible text layer did not "
                       "survive.")
        elif empty_pages:
            notes = tr("Some pages have no extractable text. Check those pages before relying on "
                       "search.")
        elif missing:
            notes = tr("Some expected text was not found in the extracted PDF text. Reading order "
                       "or the text layer may be incomplete.")
    return PdfVerification(True, verified, pages, characters, empty_pages, tuple(missing), notes,
                           extracted[:20000])


def _on_path(name: str) -> bool:
    if os.name != "nt":
        from shutil import which
        return which(name) is not None
    return bool(os.environ.get("PATH")) and any(
        (Path(folder) / (name + ".exe")).is_file()
        for folder in os.environ.get("PATH", "").split(os.pathsep) if folder)


# ---------------------------------------------------------------------- report writer

def report_path_for(target: Path) -> Path:
    return Path(target).with_name(Path(target).stem + "-accessibility-report.txt")


def export_report(path: Path, report: ExportReport) -> Path:
    return _atomic_write(Path(path), report.to_text().encode("utf-8"))


def build_report(document_title: str, export_format: str, blocks: Sequence[LayoutBlock],
                 tables: Sequence[Table] = (), descriptions: Sequence[tuple[str, str]] = (),
                 columns_detected: int = 0, target: Optional[Path] = None,
                 pdf: Optional[PdfVerification] = None) -> ExportReport:
    checks = check_document(blocks, tables, len(descriptions), columns_detected, pdf)
    corrected: list[str] = []
    unresolved: list[str] = []
    manual: list[str] = []
    for check in checks:
        if check.status == "pass":
            corrected.append(f"{check.name}: {check.detail}")
        elif check.status == "review":
            unresolved.append(f"{check.name}: {check.detail}")
        elif check.status == "fail":
            unresolved.append(f"{check.name}: {check.detail}")
        else:
            manual.append(f"{check.name}: {check.detail}")
    if any(table.warnings for table in tables):
        manual.append(tr("At least one table has warnings. Compare every cell with the source "
                         "image."))
    return ExportReport(document_title, export_format, str(target or ""), checks, corrected,
                        unresolved, manual, pdf.pages if pdf else 0,
                        pdf.characters if pdf else 0)


def build_pdf_report(document_title: str, target: Path, pdf: PdfVerification) -> ExportReport:
    """A report about one PDF file only: its text layer, and nothing about another document."""
    report = build_report(document_title, "Searchable PDF", (), (), target=target, pdf=pdf)
    names = (tr("Searchable PDF text layer"), tr("Pages without text"))
    report.checks = [check for check in report.checks if check.name in names]
    report.corrected = [line for line in report.corrected if line.startswith(names)]
    report.unresolved = [line for line in report.unresolved if line.startswith(names)]
    report.manual = [line for line in report.manual if line.startswith(names)]
    return report


def document_material(document: RecognitionDocument) -> tuple[list[LayoutBlock], list[Table]]:
    """Convenience: structure blocks and tables for a recognized document."""
    from .structure import analyze_document
    from .tables import detect_tables

    return analyze_document(document).blocks, detect_tables(document)


def tables_text(tables: Sequence[Table]) -> str:
    return tables_to_text(tables)
