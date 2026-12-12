"""Advanced batch processing for the Pro edition.

The Free batch runner in `batch.py` stays exactly as it is. This module adds the professional
workflow: a queue that survives restarts, reordering, saved profiles, automatic retries, naming
rules, combined output, checkpoint-based recovery and a detailed report.

Nothing is deleted. A failed job keeps its checkpoint, so resuming continues at the next
unfinished page. Output files never overwrite their source or each other.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence

from ..paths import app_data_dir, local_data_dir
from ..i18n import tr
from .batch import collect_documents, status_label, unique_path
from .cancellation import CancellationToken, OperationCancelled
from .documents import DocumentError, is_ocr_source
from .exporters import (ExportError, export_docx, export_html, export_markdown,
                        export_searchable_pdf, export_txt)
from .recognition import RecognitionJob, RecognitionOptions

WAITING = "Waiting"
WORKING = "Working"
RETRYING = "Retrying"
DONE = "Done"
FAILED = "Failed"
STOPPED = "Stopped"

_SAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_PLACEHOLDER = re.compile(r"\{(name|stem|index|date|time|language)\}")


@dataclass
class QueueJob:
    path: Path
    status: str = WAITING
    attempts: int = 0
    pages: int = 0
    error: str = ""
    outputs: list[Path] = field(default_factory=list)
    added: float = field(default_factory=time.time)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def to_dict(self) -> dict:
        return {"id": self.id, "path": str(self.path), "status": self.status,
                "attempts": self.attempts, "pages": self.pages, "error": self.error,
                "outputs": [str(item) for item in self.outputs], "added": self.added}

    @staticmethod
    def from_dict(data: dict) -> "QueueJob":
        return QueueJob(Path(str(data.get("path", ""))), str(data.get("status", WAITING)),
                        int(data.get("attempts", 0)), int(data.get("pages", 0)),
                        str(data.get("error", "")),
                        [Path(str(item)) for item in data.get("outputs") or []],
                        float(data.get("added", time.time())),
                        str(data.get("id") or uuid.uuid4().hex))


def default_queue_path() -> Path:
    return local_data_dir() / "batch-queue.json"


class BatchQueue:
    """A persistent ordered queue of documents."""

    def __init__(self, path: Optional[Path] = None, persistent: bool = True) -> None:
        self.path = Path(path) if path is not None else default_queue_path()
        # A queue that is not persistent lives only for one run. The command line and the folder
        # monitor use one, so they never run or change the jobs saved in the Advanced Batch window.
        self.persistent = persistent
        self.jobs: list[QueueJob] = []
        if persistent:
            self.load()

    @classmethod
    def in_memory(cls) -> "BatchQueue":
        return cls(persistent=False)

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return
        entries = data.get("jobs") if isinstance(data, dict) else data
        if not isinstance(entries, list):
            return
        jobs: list[QueueJob] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            try:
                job = QueueJob.from_dict(entry)
            except (TypeError, ValueError):
                continue
            if job.status in (WORKING, RETRYING):
                # The program closed in the middle of this job. Its checkpoint is kept, so it
                # simply waits to continue; it must never stay "working" with nothing running.
                job.status = WAITING
            if job.path:
                jobs.append(job)
        self.jobs = jobs

    def save(self) -> bool:
        if not self.persistent:
            return True
        payload = {"version": 1, "jobs": [job.to_dict() for job in self.jobs]}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(self.path)
            return True
        except OSError:
            return False

    def add(self, paths: Iterable[Path], recursive: bool = True) -> list[QueueJob]:
        added: list[QueueJob] = []
        existing = {str(job.path.resolve()).lower() for job in self.jobs}
        for path in collect_documents(paths, recursive):
            key = str(path.resolve()).lower()
            if key in existing:
                continue
            existing.add(key)
            job = QueueJob(path)
            self.jobs.append(job)
            added.append(job)
        if added:
            self.save()
        return added

    def remove(self, ids: Iterable[str]) -> int:
        wanted = set(ids)
        before = len(self.jobs)
        self.jobs = [job for job in self.jobs if job.id not in wanted or job.status == WORKING]
        if len(self.jobs) != before:
            self.save()
        return before - len(self.jobs)

    def move(self, index: int, delta: int) -> int:
        if not self.jobs or index < 0 or index >= len(self.jobs) or delta == 0:
            return index
        target = max(0, min(len(self.jobs) - 1, index + delta))
        self.jobs.insert(target, self.jobs.pop(index))
        self.save()
        return target

    def clear_finished(self) -> int:
        before = len(self.jobs)
        self.jobs = [job for job in self.jobs if job.status not in (DONE, FAILED, STOPPED)]
        if len(self.jobs) != before:
            self.save()
        return before - len(self.jobs)

    def reset_failed(self) -> int:
        count = 0
        for job in self.jobs:
            if job.status in (FAILED, STOPPED):
                job.status, job.error, job.attempts = WAITING, "", 0
                count += 1
        if count:
            self.save()
        return count

    @property
    def pending(self) -> list[QueueJob]:
        return [job for job in self.jobs if job.status != DONE]


@dataclass(frozen=True)
class BatchProfile:
    name: str = "Default"
    languages: str = "ara+eng+fra"
    formats: tuple[str, ...] = ("txt",)
    dpi: int = 300
    retry_count: int = 1
    naming: str = "{name}"
    combine: bool = False
    auto_rotate: bool = True
    deskew: bool = False
    grayscale: bool = False
    contrast: bool = False
    crop: bool = False
    denoise: bool = False
    preserve_layout: bool = False
    prefer_digital_pdf_text: bool = True

    def to_dict(self) -> dict:
        return {"name": self.name, "languages": self.languages, "formats": list(self.formats),
                "dpi": self.dpi, "retry_count": self.retry_count, "naming": self.naming,
                "combine": self.combine, "auto_rotate": self.auto_rotate, "deskew": self.deskew,
                "grayscale": self.grayscale, "contrast": self.contrast, "crop": self.crop,
                "denoise": self.denoise, "preserve_layout": self.preserve_layout,
                "prefer_digital_pdf_text": self.prefer_digital_pdf_text}

    @staticmethod
    def from_dict(data: dict) -> "BatchProfile":
        formats = data.get("formats") or ["txt"]
        if not isinstance(formats, list):
            formats = ["txt"]
        return BatchProfile(
            str(data.get("name") or "Default"), str(data.get("languages") or "ara+eng+fra"),
            tuple(str(item) for item in formats if str(item).strip()) or ("txt",),
            int(data.get("dpi", 300)), max(0, int(data.get("retry_count", 1))),
            str(data.get("naming") or "{name}"), bool(data.get("combine", False)),
            bool(data.get("auto_rotate", True)), bool(data.get("deskew", False)),
            bool(data.get("grayscale", False)), bool(data.get("contrast", False)),
            bool(data.get("crop", False)), bool(data.get("denoise", False)),
            bool(data.get("preserve_layout", False)),
            bool(data.get("prefer_digital_pdf_text", True)))

    def recognition_options(self) -> RecognitionOptions:
        return RecognitionOptions(languages=self.languages, dpi=max(72, self.dpi),
                                  auto_rotate=self.auto_rotate, deskew=self.deskew,
                                  grayscale=self.grayscale, contrast=self.contrast,
                                  crop=self.crop, denoise=self.denoise,
                                  preserve_layout=self.preserve_layout,
                                  prefer_digital_pdf_text=self.prefer_digital_pdf_text)


def default_profile_folder() -> Path:
    return app_data_dir() / "profiles"


class ProfileStore:
    def __init__(self, folder: Optional[Path] = None) -> None:
        self.folder = Path(folder) if folder is not None else default_profile_folder()

    def _path(self, name: str) -> Path:
        safe = _SAFE_NAME.sub("-", str(name)).strip(" .") or "profile"
        return self.folder / (safe + ".json")

    def names(self) -> list[str]:
        try:
            return sorted(path.stem for path in self.folder.glob("*.json") if path.is_file())
        except OSError:
            return []

    def save(self, profile: BatchProfile) -> bool:
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self._path(profile.name).write_text(
                json.dumps(profile.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            return True
        except OSError:
            return False

    def load(self, name: str) -> Optional[BatchProfile]:
        try:
            data = json.loads(self._path(name).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        try:
            return BatchProfile.from_dict(data)
        except (TypeError, ValueError):
            return None

    def delete(self, name: str) -> bool:
        try:
            self._path(name).unlink()
            return True
        except OSError:
            return False


@dataclass(frozen=True)
class NamingRule:
    template: str = "{name}"
    date: str = ""

    def apply(self, source: Path, index: int, language: str = "") -> str:
        source = Path(source)
        today = self.date or _dt.date.today().isoformat()
        values = {
            "name": source.stem,
            "stem": source.stem,
            "index": f"{index:03d}",
            "date": today,
            "time": _dt.datetime.now().strftime("%H%M%S"),
            "language": language or "auto",
        }
        text = _PLACEHOLDER.sub(lambda match: values.get(match.group(1), match.group(0)),
                                self.template)
        text = _SAFE_NAME.sub("-", text).strip(" .")
        return text or source.stem


@dataclass
class BatchReport:
    items: list[QueueJob] = field(default_factory=list)
    started: str = ""
    finished: str = ""
    combined: list[Path] = field(default_factory=list)
    report_path: Optional[Path] = None

    @property
    def done(self) -> int:
        return sum(1 for item in self.items if item.status == DONE)

    @property
    def failed(self) -> int:
        return sum(1 for item in self.items if item.status == FAILED)

    @property
    def stopped(self) -> int:
        return sum(1 for item in self.items if item.status == STOPPED)

    def to_text(self) -> str:
        lines = [
            tr("TextBridge advanced batch report"),
            "================================",
            tr("Started: {0}", self.started),
            tr("Finished: {0}", self.finished),
            tr("Documents: {0}", len(self.items)),
            tr("Completed: {0}", self.done),
            tr("Failed: {0}", self.failed),
            tr("Stopped: {0}", self.stopped),
            "",
            tr("Document results"),
            "----------------",
        ]
        for number, item in enumerate(self.items, 1):
            lines.append(tr("{0}. {1}: {2}, {3} page(s)", number, item.path.name,
                            status_label(item.status), item.pages))
            if item.error:
                lines.append("   " + tr("Error: {0}", item.error))
            for output in item.outputs:
                lines.append("   " + tr("Output: {0}", output))
        if self.combined:
            lines.extend(["", tr("Combined output"), "---------------"])
            lines.extend(str(item) for item in self.combined)
        lines.extend(["", tr("No document content is included in this report."), ""])
        return "\n".join(lines)


class AdvancedBatchRunner:
    """Runs a queue with retries, naming, optional combination and a durable report."""

    def __init__(self, engine, output_folder: Path, profile: Optional[BatchProfile] = None,
                 message_language: Optional[str] = None,
                 pause_event: Optional[threading.Event] = None) -> None:
        self.engine = engine
        self.output_folder = Path(output_folder)
        self.profile = profile or BatchProfile()
        self.message_language = message_language
        self.pause_event = pause_event

    def run(self, queue: BatchQueue, token: Optional[CancellationToken] = None,
            on_item: Optional[Callable[[QueueJob], None]] = None,
            progress: Optional[Callable] = None,
            report_path: Optional[Path] = None) -> BatchReport:
        token = token or CancellationToken()
        started = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        self.output_folder.mkdir(parents=True, exist_ok=True)
        rule = NamingRule(self.profile.naming)
        items: list[QueueJob] = []
        combined_parts: list[str] = []
        for index, job in enumerate(list(queue.jobs), 1):
            token.raise_if_cancelled()
            while self.pause_event is not None and self.pause_event.is_set():
                token.raise_if_cancelled()
                token.wait(0.2)
            if job.status == DONE:
                items.append(job)
                continue
            if not is_ocr_source(job.path):
                job.status, job.error = FAILED, tr("This is not a PDF or an image file.")
                queue.save()
                self._notify(on_item, job)
                items.append(job)
                continue
            attempts = max(0, self.profile.retry_count) + 1
            for attempt in range(1, attempts + 1):
                job.status = WORKING if attempt == 1 else RETRYING
                job.attempts += 1
                self._notify(on_item, job)
                try:
                    recognition = RecognitionJob(self.engine, self.profile.recognition_options(),
                                                 message_language=self.message_language,
                                                 pause_event=self.pause_event)
                    document = recognition.run([job.path], token, progress=progress)
                    job.pages = document.page_count
                    job.outputs = self._write_outputs(job, document, rule, index)
                    job.status, job.error = DONE, ""
                    if self.profile.combine:
                        combined_parts.append(f"===== {job.path.name} =====\n{document.plain_text}")
                    break
                except OperationCancelled:
                    job.status = STOPPED
                    queue.save()
                    self._notify(on_item, job)
                    raise
                except Exception as error:  # noqa: BLE001 - one bad document never stops the queue
                    job.status, job.error = FAILED, str(error) or error.__class__.__name__
                    if attempt >= attempts:
                        break
                    token.wait(0.5)
            queue.save()
            self._notify(on_item, job)
            items.append(job)
        combined: list[Path] = []
        if self.profile.combine and combined_parts:
            combined = self._write_combined("combined", "\n\n".join(combined_parts))
        report = BatchReport(items, started,
                             _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                             combined)
        target = Path(report_path) if report_path is not None else (
            self.output_folder / "batch-report.txt")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(report.to_text(), encoding="utf-8")
            report.report_path = target
        except OSError:
            report.report_path = None
        return report

    def _write_outputs(self, job: QueueJob, document, rule: NamingRule, index: int) -> list[Path]:
        written: list[Path] = []
        stem = rule.apply(job.path, index, self.profile.languages)
        formats = self.profile.formats or ("txt",)
        if "txt" in formats:
            written.append(export_txt(unique_path(self.output_folder, stem, ".txt"),
                                      document.plain_text, source=job.path))
        if "docx" in formats:
            written.append(export_docx(unique_path(self.output_folder, stem, ".docx"),
                                       document.plain_text, title=job.path.stem,
                                       page_ranges=document.page_ranges, source=job.path))
        if "html" in formats:
            written.append(export_html(unique_path(self.output_folder, stem, ".html"),
                                       document.plain_text, title=job.path.stem,
                                       page_ranges=document.page_ranges))
        if "markdown" in formats:
            written.append(export_markdown(unique_path(self.output_folder, stem, ".md"),
                                           document.plain_text, title=job.path.stem,
                                           page_ranges=document.page_ranges))
        if "pdf" in formats:
            written.append(export_searchable_pdf(unique_path(self.output_folder, stem, ".pdf"),
                                                 document.pages, source=job.path,
                                                 title=job.path.stem))
        if any(name in formats for name in ("epub", "semantic-docx", "csv", "xlsx")):
            written.extend(self._write_pro_outputs(job, document, stem, formats))
        return written

    def _write_pro_outputs(self, job: QueueJob, document, stem: str,
                           formats: Sequence[str]) -> list[Path]:
        """The accessible and table formats. They need the structure and table services."""
        from .accessible_export import (build_report, export_epub, export_report,
                                        export_semantic_docx, report_path_for)
        from .structure import analyze_document
        from .tables import detect_tables, export_csv, export_xlsx

        written: list[Path] = []
        structure = analyze_document(document)
        tables = detect_tables(document)
        language = "ar" if any(block.right_to_left for block in structure.blocks) else "en"
        title = job.path.stem
        if "epub" in formats:
            target = export_epub(unique_path(self.output_folder, stem, ".epub"), title,
                                 structure.blocks, tables, language, source=job.path)
            written.append(target)
            written.append(export_report(report_path_for(target), build_report(
                title, "EPUB", structure.blocks, tables,
                columns_detected=structure.columns_detected, target=target)))
        if "semantic-docx" in formats:
            target = export_semantic_docx(
                unique_path(self.output_folder, stem + "-semantic", ".docx"), title,
                structure.blocks, tables, language=language, source=job.path)
            written.append(target)
            written.append(export_report(report_path_for(target), build_report(
                title, "Semantic Word", structure.blocks, tables,
                columns_detected=structure.columns_detected, target=target)))
        # A document without tables is normal in a batch, so it is not a failure: the table
        # files are simply not written for it.
        if tables and "csv" in formats:
            written.append(export_csv(unique_path(self.output_folder, stem + "-tables", ".csv"),
                                      tables, source=job.path))
        if tables and "xlsx" in formats:
            written.append(export_xlsx(unique_path(self.output_folder, stem + "-tables", ".xlsx"),
                                       tables, source=job.path))
        return written

    def _write_combined(self, stem: str, text: str) -> list[Path]:
        written = [export_txt(unique_path(self.output_folder, stem, ".txt"), text)]
        try:
            written.append(export_docx(unique_path(self.output_folder, stem, ".docx"), text,
                                       title=stem, page_ranges=()))
        except ExportError:
            pass
        return written

    @staticmethod
    def _notify(callback: Optional[Callable[[QueueJob], None]], job: QueueJob) -> None:
        if callback is not None:
            callback(job)
