"""Batch recognition and export for folders or many files.

One OCR engine is reused for every file. A failure in one file is recorded and the batch continues
with the next file; nothing is deleted. Output names never overwrite each other, and an output file
is never written over its source document.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence

from ..i18n import tr
from .cancellation import CancellationToken, OperationCancelled
from .documents import DocumentError, is_ocr_source
from .exporters import ExportError, export_docx, export_searchable_pdf, export_txt
from .recognition import RecognitionJob, RecognitionOptions


@dataclass
class BatchItem:
    path: Path
    status: str = "Waiting"  # Waiting, Working, Done, Failed, Stopped
    pages: int = 0
    error: str = ""
    outputs: list[Path] = field(default_factory=list)


def status_label(status: str) -> str:
    """The readable, translated name of a batch status, for lists and speech."""
    labels = {
        "Waiting": tr("Waiting"),
        "Working": tr("Working"),
        "Retrying": tr("Retrying"),
        "Done": tr("Done"),
        "Failed": tr("Failed"),
        "Stopped": tr("Stopped"),
    }
    return labels.get(status, status)


def unique_path(folder: Path, stem: str, suffix: str) -> Path:
    candidate = Path(folder) / (stem + suffix)
    number = 2
    while candidate.exists():
        candidate = Path(folder) / f"{stem} ({number}){suffix}"
        number += 1
    return candidate


class BatchRunner:
    def __init__(self, engine, output_folder: Path, options: Optional[RecognitionOptions] = None,
                 formats: Sequence[str] = ("txt",), message_language: Optional[str] = None,
                 pause_event: Optional[threading.Event] = None) -> None:
        self.engine = engine
        self.output_folder = Path(output_folder)
        self.options = options or RecognitionOptions()
        self.formats = tuple(formats) or ("txt",)
        self.message_language = message_language
        self.pause_event = pause_event

    def run(self, paths: Sequence[Path], token: Optional[CancellationToken] = None,
            on_item: Optional[Callable[[BatchItem], None]] = None,
            progress: Optional[Callable] = None) -> list[BatchItem]:
        token = token or CancellationToken()
        items = [BatchItem(Path(path)) for path in paths]
        self.output_folder.mkdir(parents=True, exist_ok=True)
        for index, item in enumerate(items, 1):
            token.raise_if_cancelled()
            while self.pause_event is not None and self.pause_event.is_set():
                token.raise_if_cancelled()
                token.wait(0.2)
            if not is_ocr_source(item.path):
                item.status, item.error = "Failed", tr("This is not a PDF or an image file.")
                self._notify(on_item, item)
                continue
            item.status = "Working"
            self._notify(on_item, item)
            try:
                job = RecognitionJob(self.engine, self.options, message_language=self.message_language,
                                     pause_event=self.pause_event)
                document = job.run([item.path], token, progress=progress)
                item.pages = document.page_count
                stem = item.path.stem or "recognized"
                written: list[Path] = []
                if "txt" in self.formats:
                    target = unique_path(self.output_folder, stem, ".txt")
                    written.append(export_txt(target, document.plain_text, source=item.path))
                if "docx" in self.formats:
                    target = unique_path(self.output_folder, stem, ".docx")
                    written.append(export_docx(target, document.plain_text, title=item.path.stem,
                                               page_ranges=document.page_ranges, source=item.path))
                if "pdf" in self.formats:
                    target = unique_path(self.output_folder, stem, ".pdf")
                    written.append(export_searchable_pdf(target, document.pages, source=item.path,
                                                         token=token, title=item.path.stem))
                item.outputs = written
                item.status = "Done"
            except OperationCancelled:
                item.status = "Stopped"
                self._notify(on_item, item)
                raise
            except (DocumentError, ExportError, OSError, RuntimeError) as error:
                item.status, item.error = "Failed", str(error)
            self._notify(on_item, item)
        return items

    @staticmethod
    def _notify(callback: Optional[Callable[[BatchItem], None]], item: BatchItem) -> None:
        if callback is not None:
            callback(item)


def collect_documents(paths: Iterable[Path], recursive: bool = True) -> list[Path]:
    """Expands folders into PDF and image files, skipping everything else."""
    found: list[Path] = []
    for path in paths:
        path = Path(path)
        if path.is_dir():
            pattern = "**/*" if recursive else "*"
            for candidate in sorted(path.glob(pattern)):
                if candidate.is_file() and is_ocr_source(candidate):
                    found.append(candidate)
        elif path.is_file() and is_ocr_source(path):
            found.append(path)
    # Remove duplicates without changing the order.
    seen: set[str] = set()
    unique: list[Path] = []
    for path in found:
        key = str(path.resolve()).lower()
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique
