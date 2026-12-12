"""Writing recognized text: plain text, Markdown, HTML, Word (.docx) and searchable PDF.

Every writer creates a temporary file beside the destination and renames it into place, so a
failed export never leaves a half-written document or damages an existing one. Source files are
never written to: the caller chooses a different destination.
"""

from __future__ import annotations

import html
import io
import os
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Iterable, Optional, Sequence
from xml.sax.saxutils import escape as xml_escape

from .cancellation import CancellationToken
from .documents import PageSource
from .ocr_types import RecognizedPage
from ..i18n import tr


class ExportError(Exception):
    """The document could not be written. The message says what the user can do."""


def _atomic_write(path: Path, data: bytes) -> Path:
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=str(path.parent))
    except OSError as error:
        raise ExportError(tr("The folder could not be written: {0}", path.parent)) from error
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError as error:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise ExportError(tr("The file could not be saved: {0}", path)) from error
    return path


def ensure_not_source(destination: Path, source: Optional[Path]) -> None:
    """Refuses to overwrite the document that is being recognized."""
    if source is None:
        return
    try:
        if Path(destination).resolve() == Path(source).resolve():
            raise ExportError(tr("Choose a different file name. TextBridge never overwrites the original "
                                 "document."))
    except OSError:
        return


def is_arabic(text: str) -> bool:
    arabic = sum(1 for character in text if "\u0600" <= character <= "\u06ff")
    latin = sum(1 for character in text if character.isalpha() and ord(character) < 0x0590)
    return arabic > latin


def normalize_extracted(text: str) -> str:
    """Removes the direction marks Poppler adds, for comparing searchable PDF text in tests."""
    return "".join(character for character in text
                   if character not in ("\u202a", "\u202b", "\u202c", "\u202d", "\u202e", "\u200e", "\u200f"))


# ---------------------------------------------------------------------- plain text

def format_plain_text(text: str, join_broken_lines: bool = False,
                      remove_headers_footers: bool = False) -> str:
    """Optional cleanup that a person explicitly asks for. It never runs by itself."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if remove_headers_footers and len(lines) > 6:
        counts: dict[str, int] = {}
        for line in lines:
            key = line.strip()
            if key:
                counts[key] = counts.get(key, 0) + 1
        repeated = {key for key, count in counts.items() if count >= 3 and len(key) < 120}
        kept = []
        for index, line in enumerate(lines):
            key = line.strip()
            near_edge = index < 4 or index >= len(lines) - 4
            if key in repeated and near_edge:
                continue
            kept.append(line)
        lines = kept
    if join_broken_lines:
        joined: list[str] = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                joined.append("")
            elif joined and joined[-1] and not joined[-1].endswith((".", "!", "?", ":", "،", "؛")):
                joined[-1] = joined[-1] + " " + stripped
            else:
                joined.append(stripped)
        lines = joined
    return "\n".join(lines).strip("\n") + "\n"


def export_txt(path: Path, text: str, source: Optional[Path] = None,
               join_broken_lines: bool = False, remove_headers_footers: bool = False) -> Path:
    ensure_not_source(path, source)
    formatted = format_plain_text(text, join_broken_lines, remove_headers_footers)
    return _atomic_write(path, formatted.encode("utf-8"))


# ---------------------------------------------------------------------- Markdown and HTML

def export_markdown(path: Path, text: str, title: str = "Recognized text",
                    page_ranges: Sequence[tuple[int, int, int]] = ()) -> Path:
    body = text
    if page_ranges:
        body = _with_page_headings(text, page_ranges, "## Page {0}")
    content = f"# {title}\n\n{body.strip()}\n"
    return _atomic_write(path, content.encode("utf-8"))


def export_html(path: Path, text: str, title: str = "Recognized text",
                page_ranges: Sequence[tuple[int, int, int]] = ()) -> Path:
    body = text
    if page_ranges:
        body = _with_page_headings(text, page_ranges, "<h2>Page {0}</h2>")
    direction = "rtl" if is_arabic(text) else "ltr"
    language = "ar" if direction == "rtl" else "en"
    paragraphs = []
    for line in body.split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("<h2>") and stripped.endswith("</h2>"):
            paragraphs.append(stripped)
        else:
            paragraphs.append("<p>" + html.escape(stripped) + "</p>")
    document = (
        "<!DOCTYPE html>\n"
        f'<html lang="{language}" dir="{direction}">\n<head>\n<meta charset="utf-8">\n'
        f"<title>{html.escape(title)}</title>\n"
        "<style>body{font-family:'Segoe UI',Arial,sans-serif;font-size:18px;line-height:1.6;"
        "max-width:60em;margin:2em auto;padding:0 1em;}p{margin:0 0 .8em;}"
        "h2{font-size:1.1em;margin:1.6em 0 .5em;}</style>\n</head>\n<body>\n"
        f"<h1>{html.escape(title)}</h1>\n" + "\n".join(paragraphs) + "\n</body>\n</html>\n"
    )
    return _atomic_write(path, document.encode("utf-8"))


def _with_page_headings(text: str, page_ranges: Sequence[tuple[int, int, int]], template: str) -> str:
    pieces: list[str] = []
    cursor = 0
    for number, start, end in page_ranges:
        start, end = max(cursor, start), max(cursor, end)
        pieces.append(text[cursor:start])
        pieces.append(template.format(number) + "\n")
        pieces.append(text[start:end])
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces)


# ---------------------------------------------------------------------- Word (.docx)

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>
</Types>"""

_ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>
</Relationships>"""

_DOCUMENT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""

_STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{_W}">
<w:docDefaults><w:rPrDefault><w:rPr>
<w:rFonts w:ascii="Segoe UI" w:hAnsi="Segoe UI" w:cs="Arial"/>
<w:sz w:val="28"/><w:szCs w:val="28"/><w:lang w:val="en-US" w:bidi="ar-SA"/>
</w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="360" w:lineRule="auto"/></w:pPr></w:pPrDefault>
</w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
</w:styles>"""

_CORE = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
 xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/"
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<dc:title>{title}</dc:title><dc:creator>TextBridge</dc:creator>
<cp:lastModifiedBy>TextBridge</cp:lastModifiedBy>
<dcterms:created xsi:type="dcterms:W3CDTF">{created}</dcterms:created>
<dcterms:modified xsi:type="dcterms:W3CDTF">{created}</dcterms:modified>
</cp:coreProperties>"""

_APP = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"
 xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">
<Application>TextBridge</Application></Properties>"""


def export_docx(path: Path, text: str, title: str = "Recognized text",
                page_ranges: Sequence[tuple[int, int, int]] = (), source: Optional[Path] = None) -> Path:
    """Writes a real Word document (Office Open XML) with right-to-left paragraphs where needed."""
    ensure_not_source(path, source)
    import datetime as _dt

    created = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    paragraphs: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        rtl = is_arabic(stripped)
        properties = '<w:pPr><w:bidi/>' if rtl else "<w:pPr>"
        properties += '<w:spacing w:after="120" w:line="360" w:lineRule="auto"/></w:pPr>'
        run_properties = "<w:rPr>"
        if rtl:
            run_properties += '<w:rtl/><w:lang w:bidi="ar-SA"/>'
        run_properties += "</w:rPr>"
        paragraphs.append(
            "<w:p>" + properties + "<w:r>" + run_properties +
            '<w:t xml:space="preserve">' + xml_escape(stripped) + "</w:t></w:r></w:p>"
        )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<w:document xmlns:w="{_W}" xmlns:r="{_R}"><w:body>'
        + "".join(paragraphs) +
        '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" '
        'w:header="720" w:footer="720" w:gutter="0"/></w:sectPr>'
        "</w:body></w:document>"
    )
    buffer = io.BytesIO()
    try:
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
            package.writestr("[Content_Types].xml", _CONTENT_TYPES)
            package.writestr("_rels/.rels", _ROOT_RELS)
            package.writestr("word/document.xml", document)
            package.writestr("word/styles.xml", _STYLES)
            package.writestr("word/_rels/document.xml.rels", _DOCUMENT_RELS)
            package.writestr("docProps/core.xml", _CORE.format(title=xml_escape(title), created=created))
            package.writestr("docProps/app.xml", _APP)
    except (OSError, ValueError) as error:
        raise ExportError(tr("The Word document could not be prepared.")) from error
    return _atomic_write(path, buffer.getvalue())


# ---------------------------------------------------------------------- searchable PDF

def _register_pdf_fonts() -> tuple[str, str]:
    """Registers an Arabic-capable and a Latin font once. Uses installed Windows fonts."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    registered = getattr(_register_pdf_fonts, "_done", None)
    if registered:
        return registered
    candidates = {
        "TextBridgeArabic": [r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\tahoma.ttf",
                              r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arabtype.ttf"],
        "TextBridgeLatin": [r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\segoeui.ttf",
                             r"C:\Windows\Fonts\tahoma.ttf"],
    }
    chosen: dict[str, str] = {}
    for name, paths in candidates.items():
        for candidate in paths:
            if Path(candidate).is_file():
                try:
                    pdfmetrics.registerFont(TTFont(name, candidate))
                    chosen[name] = candidate
                    break
                except Exception:
                    continue
    if len(chosen) != 2:
        raise ExportError(tr("A Unicode font could not be loaded for the searchable PDF. "
                             "The plain text export still works."))
    result = ("TextBridgeArabic", "TextBridgeLatin")
    _register_pdf_fonts._done = result  # type: ignore[attr-defined]
    return result


def _visual(text: str) -> str:
    """Visual order for the invisible text layer, so PDF readers extract logical Unicode.

    The direction is chosen from the first strong character, not from whichever script has more
    letters. A line that begins in English but ends in Arabic must start left to right, otherwise
    the extracted words are reversed (or glued together) by readers. Punctuation and number
    placement inside an Arabic run is still decided by the Unicode bidirectional algorithm, which
    matches the visual image but may not reproduce every source punctuation mark exactly.
    """
    if not _contains_arabic(text):
        return text
    try:
        from bidi.algorithm import get_display
        direction = _base_direction(text)
        visual = get_display(text, base_dir=direction)
        # Poppler only anchors an Arabic line at the right edge when a right-to-left mark comes
        # first. Without it, mixed Arabic/Latin lines extract in visual (reversed) order even
        # though the drawn glyphs are in the right place. The mark is added after the visual
        # conversion; feeding it through get_display would reverse the text a second time.
        return "\u200f" + visual if direction == "R" else visual
    except Exception:
        try:
            from bidi.algorithm import get_display
            return get_display(text)
        except Exception:
            return text


def _base_direction(text: str) -> str:
    """'R' when the first letter is Arabic/Hebrew, otherwise 'L'."""
    for character in text:
        if _is_rtl_character(character):
            return "R"
        if character.isalpha():
            return "L"
    return "R" if is_arabic(text) else "L"


def _is_rtl_character(character: str) -> bool:
    return ("\u0590" <= character <= "\u08ff" or "\ufb1d" <= character <= "\ufdff"
            or "\ufe70" <= character <= "\ufefc")


def _contains_arabic(text: str) -> bool:
    """True for any Arabic-script character, even when Latin letters outnumber them."""
    return any(_is_rtl_character(character) for character in text)


def export_searchable_pdf(path: Path, pages: Sequence[RecognizedPage], source: Optional[Path] = None,
                          dpi: int = 200, title: str = "Recognized text",
                          token: Optional[CancellationToken] = None,
                          work_folder: Optional[Path] = None) -> Path:
    """Image PDF with an invisible, selectable Unicode text layer.

    page.result supplies the word and line positions. Pages that came from digital PDF text have
    no positions, so their text is placed as an invisible paragraph at the top of the page.
    """
    ensure_not_source(path, source)
    if not pages:
        raise ExportError(tr("There is no recognized text to export yet."))
    try:
        from reportlab.pdfgen import canvas
    except ImportError as error:  # pragma: no cover - declared dependency
        raise ExportError(tr("The PDF library is missing. Reinstall TextBridge to export searchable PDFs.")) from error
    arabic_font, latin_font = _register_pdf_fonts()
    rendered: dict[int, Path] = {}
    widths: dict[int, tuple[int, int]] = {}
    if source is not None:
        from .documents import PageSource
        with PageSource(Path(source), token, dpi=dpi, work_folder=work_folder) as page_source:
            for page_image in page_source.pages():
                rendered[page_image.number] = page_image.path
                widths[page_image.number] = (page_image.width, page_image.height)
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(612, 792), invariant=1)
    pdf.setTitle(title)
    pdf.setAuthor("TextBridge")
    pdf.setSubject("Searchable PDF created by TextBridge")
    for page in pages:
        image = rendered.get(page.number)
        if image is not None:
            pixel_width, pixel_height = widths.get(page.number, (0, 0))
            page_width = max(72.0, pixel_width * 72.0 / max(72, dpi))
            page_height = max(72.0, pixel_height * 72.0 / max(72, dpi))
        else:
            page_width, page_height = 612.0, 792.0
        pdf.setPageSize((page_width, page_height))
        scale = 72.0 / max(72, dpi)
        if image is not None:
            pdf.drawImage(str(image), 0, 0, width=page_width, height=page_height,
                          preserveAspectRatio=False, mask="auto")
        if page.result is not None and page.result.lines:
            for line in page.result.lines:
                text = line.text.replace("\n", " ")
                if not text.strip():
                    continue
                left, top, right, bottom = line.box
                font_name = arabic_font if _contains_arabic(text) else latin_font
                size = max(3.0, (bottom - top) * scale * 0.74)
                x = max(0.0, left * scale)
                y = page_height - max(0.0, bottom * scale) + size * 0.18
                text_object = pdf.beginText()
                text_object.setTextOrigin(x, y)
                text_object.setFont(font_name, size)
                text_object.setTextRenderMode(3)  # invisible, but selectable and searchable
                text_object.textOut(_visual(text))
                pdf.drawText(text_object)
        elif page.text.strip():
            font_name = arabic_font if _contains_arabic(page.text) else latin_font
            y = page_height - 60
            for line in page.text.splitlines():
                if y < 40:
                    break
                text_object = pdf.beginText()
                text_object.setTextOrigin(56, y)
                text_object.setFont(font_name, 11)
                text_object.setTextRenderMode(3)
                text_object.textOut(_visual(line))
                pdf.drawText(text_object)
                y -= 15
        else:
            pdf.setFont(latin_font, 10)
            pdf.drawString(56, page_height - 60, "")
        pdf.showPage()
    pdf.save()
    return _atomic_write(path, buffer.getvalue())
