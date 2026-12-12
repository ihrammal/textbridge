"""Reading PDF and image sources page by page, without loading a whole document into memory.

The application keeps every source file exactly as it is. PDF pages are rendered to temporary
JPEG files with the bundled Poppler programs and deleted when the job ends. Digital PDF text is
read with pdftotext first, so a document that already contains selectable text does not need OCR.

All programs run hidden in the background; cancellation kills the running child program rather
than waiting for it to finish.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

from ..i18n import tr
from ..paths import install_dir, pdf_tool, temp_dir
from .cancellation import CancellationToken

IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".gif"})
PDF_SUFFIXES = frozenset({".pdf"})
TEXT_SUFFIXES = frozenset({".txt", ".md", ".markdown", ".csv", ".log", ".json", ".xml", ".html", ".htm",
                            ".ini", ".cfg", ".yaml", ".yml"})
# A PDF page with at least this much selectable text is treated as a digital page, not a scan.
DIGITAL_TEXT_MIN_CHARS = 20

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class DocumentError(Exception):
    """A document cannot be read. The message is written for the person using the program."""


@dataclass(frozen=True)
class SourceInfo:
    path: Path
    kind: str  # "pdf", "image" or "text"
    pages: int


@dataclass(frozen=True)
class PageImage:
    """One page ready for OCR. temporary is True for files the job created and must delete."""
    number: int
    path: Path
    width: int
    height: int
    temporary: bool = False


def document_kind(path: Path) -> Optional[str]:
    suffix = Path(path).suffix.lower()
    if suffix in PDF_SUFFIXES:
        return "pdf"
    if suffix in IMAGE_SUFFIXES:
        return "image"
    if suffix in TEXT_SUFFIXES:
        return "text"
    return None


def is_ocr_source(path: Path) -> bool:
    return document_kind(path) in ("pdf", "image")


def supported_wildcard() -> str:
    """The file dialog pattern for everything TextBridge can read."""
    return (f"{tr('Documents and images')} (*.pdf;*.png;*.jpg;*.jpeg;*.tif;*.tiff;*.bmp;*.webp)|"
            "*.pdf;*.png;*.jpg;*.jpeg;*.tif;*.tiff;*.bmp;*.webp|"
            f"{tr('PDF documents')} (*.pdf)|*.pdf|"
            f"{tr('Images')} (*.png;*.jpg;*.jpeg;*.tif;*.tiff;*.bmp;*.webp)|*.png;*.jpg;*.jpeg;*.tif;*.tiff;*.bmp;*.webp|"
            f"{tr('Text files')} (*.txt;*.md;*.csv;*.json)|*.txt;*.md;*.csv;*.json|"
            f"{tr('All files')} (*.*)|*.*")


def _run(args: list[str], token: Optional[CancellationToken], timeout: float = 300.0,
         text: bool = True) -> subprocess.CompletedProcess:
    """Runs a bundled program hidden, and stops it when the user cancels."""
    if token is not None:
        token.raise_if_cancelled()
    try:
        process = subprocess.Popen(
            args,
            stdout=subprocess.PIPE if text else subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8" if text else None,
            errors="replace" if text else None,
            creationflags=_NO_WINDOW,
        )
    except OSError as error:
        raise DocumentError(tr("The document tool could not start: {0}", error)) from error
    unregister = token.register(process.kill) if token is not None else (lambda: None)
    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise DocumentError(tr("Reading the document took too long. Try again, or split a very large PDF."))
    finally:
        unregister()
    if token is not None:
        token.raise_if_cancelled()
    return subprocess.CompletedProcess(args, process.returncode, out, err)


def _pillow():
    try:
        from PIL import Image
    except ImportError as error:  # pragma: no cover - Pillow is a declared dependency
        raise DocumentError(tr("The image library is missing. Reinstall TextBridge.")) from error
    return Image


def probe(path: Path) -> SourceInfo:
    """Checks a file and reports its kind and page count without changing it."""
    path = Path(path)
    kind = document_kind(path)
    if kind is None:
        raise DocumentError(tr("This file type is not supported. Open a PDF, an image, or a text file."))
    if not path.is_file():
        raise DocumentError(tr("The file could not be found: {0}", path))
    if kind == "pdf":
        result = _run([pdf_tool("pdfinfo"), str(path)], None, timeout=60)
        if result.returncode != 0:
            message = (result.stderr or "").strip().splitlines()
            detail = message[-1] if message else ""
            if "password" in detail.lower() or "encrypt" in detail.lower():
                raise DocumentError(tr("This PDF is password protected. Open it in a PDF program, remove the "
                                       "protection, and save a copy before using TextBridge."))
            raise DocumentError(tr("This PDF could not be read. It may be damaged or use an unsupported format."))
        text = result.stdout or ""
        if re.search(r"^Encrypted:\s+yes", text, re.MULTILINE | re.IGNORECASE):
            raise DocumentError(tr("This PDF is password protected. Open it in a PDF program, remove the "
                                   "protection, and save a copy before using TextBridge."))
        match = re.search(r"^Pages:\s+(\d+)", text, re.MULTILINE)
        pages = int(match.group(1)) if match else 0
        if pages <= 0:
            raise DocumentError(tr("This PDF has no pages that TextBridge can read."))
        return SourceInfo(path, "pdf", pages)
    if kind == "image":
        Image = _pillow()
        try:
            with Image.open(path) as image:
                image.verify()
            with Image.open(path) as image:
                frames = int(getattr(image, "n_frames", 1) or 1)
                width, height = image.size
        except Exception as error:
            raise DocumentError(tr("This image could not be read. It may be damaged or in an unsupported format.")) from error
        if width <= 0 or height <= 0:
            raise DocumentError(tr("This image has no readable size."))
        return SourceInfo(path, "image", max(1, frames))
    return SourceInfo(path, "text", 1)


class PageSource:
    """Yields page images for one document and deletes every temporary file it created.

    Use as a context manager:

        with PageSource(path, token) as source:
            for page in source.pages():
                ...
    """

    def __init__(self, path: Path, token: Optional[CancellationToken] = None, dpi: int = 300,
                 work_folder: Optional[Path] = None) -> None:
        self.path = Path(path)
        self.token = token
        self.dpi = max(72, min(600, int(dpi)))
        self._own_folder = work_folder is None
        self._folder = Path(work_folder) if work_folder else temp_dir() / "pages" / uuid.uuid4().hex
        self.info: Optional[SourceInfo] = None

    def __enter__(self) -> "PageSource":
        self.info = probe(self.path)
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:
        if self._own_folder:
            shutil.rmtree(self._folder, ignore_errors=True)

    def pages(self) -> Iterator[PageImage]:
        if self.info is None:
            self.info = probe(self.path)
        if self.token is not None:
            self.token.raise_if_cancelled()
        if self.info.kind == "pdf":
            self._folder.mkdir(parents=True, exist_ok=True)
            for number in range(1, self.info.pages + 1):
                yield self._render_pdf_page(number)
        elif self.info.kind == "image":
            yield from self._image_pages()
        else:
            raise DocumentError(tr("This file contains text and does not need recognition."))

    # ------------------------------------------------------------------ PDF

    def _render_pdf_page(self, number: int) -> PageImage:
        prefix = self._folder / f"page-{number:04d}"
        result = _run([
            pdf_tool("pdftoppm"), "-f", str(number), "-l", str(number), "-singlefile",
            "-jpeg", "-jpegopt", "quality=92", "-r", str(self.dpi), str(self.path), str(prefix),
        ], self.token, timeout=180)
        rendered = prefix.with_suffix(".jpg")
        if result.returncode != 0 or not rendered.is_file():
            raise DocumentError(tr("Page {0} could not be prepared. The PDF may be damaged.", number))
        width, height = _image_size(rendered)
        return PageImage(number, rendered, width, height, temporary=True)

    def pdf_text(self, number: int) -> str:
        """The selectable text of one PDF page, or an empty string for a scan."""
        if self.info is None or self.info.kind != "pdf":
            return ""
        result = _run([
            pdf_tool("pdftotext"), "-f", str(number), "-l", str(number), "-layout",
            "-enc", "UTF-8", str(self.path), "-",
        ], self.token, timeout=120)
        if result.returncode != 0:
            return ""
        return (result.stdout or "").replace("\x00", "").strip()

    def has_digital_text(self, number: int) -> bool:
        return len(self.pdf_text(number)) >= DIGITAL_TEXT_MIN_CHARS

    # ------------------------------------------------------------------ images

    def _image_pages(self) -> Iterator[PageImage]:
        Image = _pillow()
        assert self.info is not None
        if self.info.pages <= 1:
            width, height = _image_size(self.path)
            yield PageImage(1, self.path, width, height, temporary=False)
            return
        self._folder.mkdir(parents=True, exist_ok=True)
        try:
            with Image.open(self.path) as image:
                for index in range(self.info.pages):
                    if self.token is not None:
                        self.token.raise_if_cancelled()
                    image.seek(index)
                    frame = image.convert("RGB")
                    target = self._folder / f"page-{index + 1:04d}.jpg"
                    frame.save(target, "JPEG", quality=92)
                    yield PageImage(index + 1, target, frame.width, frame.height, temporary=True)
        except DocumentError:
            raise
        except Exception as error:
            raise DocumentError(tr("A page of this image could not be prepared.")) from error


def _image_size(path: Path) -> tuple[int, int]:
    Image = _pillow()
    try:
        with Image.open(path) as image:
            return int(image.width), int(image.height)
    except Exception:
        return 0, 0


def extract_images(path: Path, token: Optional[CancellationToken] = None,
                   folder: Optional[Path] = None) -> list[tuple[int, Path]]:
    """Extracts embedded images from a PDF (or the single image of an image file), labelled by page.

    Only pages on which an image really exists are returned, so a description can never claim a
    position the document does not have.
    """
    path = Path(path)
    info = probe(path)
    target = Path(folder) if folder else temp_dir() / "images" / uuid.uuid4().hex
    target.mkdir(parents=True, exist_ok=True)
    found: list[tuple[int, Path]] = []
    if info.kind == "image":
        found.append((1, path))
        return found
    if info.kind != "pdf":
        raise DocumentError(tr("Image descriptions need a PDF or an image file."))
    for page in range(1, info.pages + 1):
        if token is not None:
            token.raise_if_cancelled()
        prefix = target / f"image-{page:04d}"
        result = _run([pdf_tool("pdfimages"), "-f", str(page), "-l", str(page), "-png",
                       str(path), str(prefix)], token, timeout=180)
        if result.returncode != 0:
            continue
        for candidate in sorted(target.glob(f"image-{page:04d}-*")):
            if candidate.is_file() and candidate.stat().st_size > 0:
                found.append((page, candidate))
    return found


def source_signature(path: Path) -> tuple[int, int]:
    """Size and modification time, used to notice that a checkpoint belongs to another file."""
    stat = Path(path).stat()
    return int(stat.st_size), int(stat.st_mtime_ns)
