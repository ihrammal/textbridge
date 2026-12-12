"""Recognizing one or many documents, with progress, cancellation, pause and crash recovery.

The window calls run() in a background thread. This module never touches wxPython. Each finished
page is saved to a small checkpoint file, so an interrupted long document resumes at the next
unfinished page instead of starting again. Checkpoints hold recognized text, never the image, and
are deleted when the document finishes.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence

from ..paths import local_data_dir
from ..settings import Settings
from .cancellation import CancellationToken, OperationCancelled
from .documents import (DIGITAL_TEXT_MIN_CHARS, DocumentError, PageImage, PageSource, document_kind,
                        probe, source_signature)
from .ocr_types import (OcrLine, OcrPageResult, OcrProgress, OcrSpan, OcrStage, OcrWord,
                        RecognitionDocument, RecognizedPage, page_chunk)
from .preprocess import PreprocessOptions, prepare
from ..i18n import tr

ProgressCallback = Callable[[OcrProgress], None]
PageCallback = Callable[[RecognizedPage], None]


@dataclass(frozen=True)
class RecognitionOptions:
    languages: str = "ara+eng+fra"
    dpi: int = 300
    auto_rotate: bool = True
    deskew: bool = False
    grayscale: bool = False
    contrast: bool = False
    crop: bool = False
    denoise: bool = False
    preserve_layout: bool = False
    prefer_digital_pdf_text: bool = True
    page_headings: bool = True
    extract_pdf_text_min_chars: int = DIGITAL_TEXT_MIN_CHARS

    @staticmethod
    def from_settings(settings: Settings) -> "RecognitionOptions":
        return RecognitionOptions(
            languages=str(settings.get("OcrLanguages")),
            auto_rotate=bool(settings.get("AutoRotate")),
            deskew=bool(settings.get("Deskew")),
            grayscale=bool(settings.get("Grayscale")),
            preserve_layout=bool(settings.get("PreserveTextLayout")),
            prefer_digital_pdf_text=bool(settings.get("PreferDigitalPdfText")),
            page_headings=True,
        )

    def signature(self) -> str:
        parts = [self.languages, str(self.dpi), str(self.auto_rotate), str(self.deskew), str(self.grayscale),
                 str(self.contrast), str(self.crop), str(self.denoise), str(self.preserve_layout),
                 str(self.prefer_digital_pdf_text)]
        return "|".join(parts)

    @property
    def preprocess(self) -> PreprocessOptions:
        return PreprocessOptions(self.auto_rotate, self.deskew, self.grayscale, self.contrast, self.crop,
                                 self.denoise)


class _Checkpoint:
    """Per-document progress saved as JSON after every page."""

    VERSION = 1

    def __init__(self, path: Path, source: Path, options: RecognitionOptions) -> None:
        self.path = path
        self.source = Path(source)
        self.options = options
        self.pages: dict[int, dict] = {}
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        try:
            if int(data.get("version", 0)) != self.VERSION:
                return
            if Path(data.get("source", "")) != self.source:
                return
            if str(data.get("options", "")) != self.options.signature():
                return
            if tuple(int(v) for v in data.get("signature", ())) != source_signature(self.source):
                return
            pages = data.get("pages") or {}
            self.pages = {int(key): value for key, value in pages.items() if int(key) > 0}
        except (TypeError, ValueError, OSError):
            self.pages = {}

    def page(self, number: int) -> Optional[RecognizedPage]:
        data = self.pages.get(number)
        if not isinstance(data, dict):
            return None
        result_data = data.get("result")
        result = OcrPageResult.from_dict(result_data) if isinstance(result_data, dict) else None
        return RecognizedPage(number=number, source=str(self.source), text=str(data.get("text", "")),
                               result=result, image_path=None,
                               used_pdf_text=bool(data.get("used_pdf_text", False)))

    def save(self, page: RecognizedPage) -> None:
        self.pages[page.number] = {
            "text": page.text,
            "used_pdf_text": page.used_pdf_text,
            "result": page.result.to_dict() if page.result is not None else None,
        }
        payload = {
            "version": self.VERSION,
            "source": str(self.source),
            "signature": list(source_signature(self.source)),
            "options": self.options.signature(),
            "pages": {str(number): value for number, value in sorted(self.pages.items())},
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        try:
            temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError:
            try:
                temporary.unlink()
            except OSError:
                pass

    def discard(self) -> None:
        try:
            self.path.unlink()
        except OSError:
            pass


def checkpoint_path(source: Path) -> Path:
    key = hashlib.sha256(str(Path(source).resolve()).lower().encode("utf-8")).hexdigest()[:20]
    return local_data_dir() / "checkpoints" / (key + ".json")


class RecognitionJob:
    """Runs recognition for one or more documents. Engine may be any object with recognize()."""

    def __init__(self, engine, options: Optional[RecognitionOptions] = None,
                 checkpoint_folder: Optional[Path] = None,
                 message_language: Optional[str] = None,
                 pause_event: Optional[threading.Event] = None,
                 clean_checkpoints: bool = True) -> None:
        self.engine = engine
        self.options = options or RecognitionOptions()
        self.checkpoint_folder = Path(checkpoint_folder) if checkpoint_folder else None
        self.message_language = message_language
        self.pause_event = pause_event
        self.clean_checkpoints = clean_checkpoints

    # ------------------------------------------------------------------ public

    def run(self, paths: Sequence[Path], token: Optional[CancellationToken] = None,
            progress: Optional[ProgressCallback] = None,
            page_done: Optional[PageCallback] = None) -> RecognitionDocument:
        sources = [Path(path) for path in paths]
        if not sources:
            raise DocumentError(tr("Choose a document or image first."))
        token = token or CancellationToken()
        self._report(progress, OcrStage.INSPECTING, 0, 0, 0, 1, len(sources))
        infos = [probe(path) for path in sources]
        total_pages = sum(info.pages for info in infos)
        document = RecognitionDocument()
        parts: list[str] = []
        offset = 0
        completed = 0
        for file_index, (path, info) in enumerate(zip(sources, infos), 1):
            if info.kind not in ("pdf", "image"):
                raise DocumentError(tr("{0} is not a PDF or an image.", Path(path).name))
            checkpoint = _Checkpoint(self._checkpoint_path(path), path, self.options)
            with PageSource(path, token, dpi=self.options.dpi) as source:
                for page_image in source.pages():
                    self._wait_if_paused(token)
                    token.raise_if_cancelled()
                    self._report(progress, OcrStage.RENDERING, page_image.number, total_pages, completed,
                                 file_index, len(sources))
                    saved = checkpoint.page(page_image.number)
                    if saved is not None:
                        page = saved
                        page.source = str(path)
                    else:
                        text = ""
                        if info.kind == "pdf" and self.options.prefer_digital_pdf_text:
                            text = source.pdf_text(page_image.number)
                            if len(text) < self.options.extract_pdf_text_min_chars:
                                text = ""
                        if text:
                            page = RecognizedPage(number=page_image.number, source=str(path), text=text,
                                                  used_pdf_text=True, image_path=str(page_image.path))
                        else:
                            self._report(progress, OcrStage.RECOGNIZING, page_image.number, total_pages,
                                         completed, file_index, len(sources))
                            image = page_image.path
                            if self.options.preprocess.needed:
                                prepared = page_image.path.with_name(
                                    f"prepared-{page_image.number:04d}.jpg")
                                image = prepare(page_image.path, prepared, self.options.preprocess, token)
                            result = self.engine.recognize(
                                image, languages=self.options.languages,
                                rotate=self.options.auto_rotate and not self.options.preprocess.auto_rotate,
                                preserve_layout=self.options.preserve_layout, token=token,
                            )
                            page = RecognizedPage(number=page_image.number, source=str(path), text=result.text,
                                                  result=result, image_path=str(page_image.path))
                        checkpoint.save(page)
                    completed += 1
                    page.start = offset
                    chunk = page_chunk(page.text, completed, total_pages, self.options.page_headings,
                                       self.message_language)
                    parts.append(chunk)
                    offset += len(chunk)
                    page.end = offset
                    document.pages.append(page)
                    if page_done is not None:
                        page_done(page)
                    self._report(progress, OcrStage.PAGE_COMPLETED, page_image.number, total_pages, completed,
                                 file_index, len(sources), page_text=page.text)
            if self.clean_checkpoints:
                checkpoint.discard()
        document.plain_text = "".join(parts)
        document.words = _collect_words(document.pages)
        document.blocks = _collect_blocks(document.pages)
        return document

    # ------------------------------------------------------------------ helpers

    def _checkpoint_path(self, source: Path) -> Path:
        path = checkpoint_path(source)
        if self.checkpoint_folder is not None:
            path = Path(self.checkpoint_folder) / path.name
        return path

    def _wait_if_paused(self, token: CancellationToken) -> None:
        if self.pause_event is None:
            return
        while self.pause_event.is_set():
            token.raise_if_cancelled()
            token.wait(0.2)

    def _report(self, callback: Optional[ProgressCallback], stage: OcrStage, page: int, total: int,
                completed: int, file_number: int, total_files: int,
                page_text: Optional[str] = None) -> None:
        if callback is None:
            return
        callback(OcrProgress(stage, page, total, completed, page_text=page_text,
                             file_number=file_number, total_files=total_files))


def _collect_words(pages: Iterable[RecognizedPage]) -> list[OcrWord]:
    words: list[OcrWord] = []
    line_number = 0
    for page in pages:
        if page.result is None:
            continue
        for line in page.result.lines:
            line_number += 1
            for word in line.words:
                words.append(OcrWord(word.text, line.confidence, page.number, line_number,
                                     word.box[0], word.box[1], max(1, word.box[2] - word.box[0]),
                                     max(1, word.box[3] - word.box[1])))
    return words


def _collect_blocks(pages: Iterable[RecognizedPage]):
    from .ocr_types import DocumentBlock

    blocks: list[DocumentBlock] = []
    for page in pages:
        for paragraph in (part.strip() for part in page.text.split("\n\n")):
            if paragraph:
                blocks.append(DocumentBlock("Paragraph", paragraph, page.number, _is_arabic(paragraph)))
    return blocks


def _is_arabic(text: str) -> bool:
    return any("\u0600" <= character <= "\u06ff" for character in text)
