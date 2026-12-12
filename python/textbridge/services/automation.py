"""Headless automation used by the Pro command-line interface.

The GUI and the command line share the same services here, so a batch started at the command line
uses the same recognition, checkpoints, exports and licensing checks as the window. Nothing in
this module opens a window, imports wxPython, or writes to a source document.

Exit codes are stable for schedulers:
  0 success, 1 failed, 2 usage problem, 3 licence required, 4 cancelled.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence

from .accessible_export import (build_report, export_epub, export_report, export_semantic_docx,
                                report_path_for, verify_searchable_pdf)
from .advanced_batch import (AdvancedBatchRunner, BatchProfile, BatchQueue, ProfileStore,
                             default_queue_path)
from .ai_descriptions import AiError
from .batch import unique_path
from .cancellation import CancellationToken, OperationCancelled
from .documents import DocumentError, is_ocr_source
from .exporters import (ExportError, export_docx, export_html, export_markdown,
                        export_searchable_pdf, export_txt)
from .folder_monitor import FolderMonitor, MonitorOptions
from .ocr_types import RecognitionDocument
from .proofreading import ProofreadingOptions, analyze, apply_suggestions, kind_label, quality_summary
from .recognition import RecognitionJob, RecognitionOptions
from .structure import analyze_document, blocks_to_markdown, blocks_to_text
from .tables import detect_tables, export_csv, export_xlsx, tables_to_text, table_to_text
from .translation import TranslationOptions, bilingual_text, translate
from ..i18n import tr

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_LICENCE = 3
EXIT_CANCELLED = 4

BASIC_FORMATS = ("txt", "docx", "html", "markdown", "pdf")
PRO_FORMATS = ("epub", "semantic-docx", "csv", "xlsx", "json", "structure-txt", "structure-md")
ALL_FORMATS = BASIC_FORMATS + PRO_FORMATS


class AutomationError(Exception):
    """A command cannot finish. The message is safe to show and to log."""


@dataclass
class AutomationResult:
    ok: bool
    message: str = ""
    outputs: list[Path] = field(default_factory=list)
    report: Optional[Path] = None
    data: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "message": self.message,
                "outputs": [str(path) for path in self.outputs],
                "report": str(self.report) if self.report else "",
                "data": self.data}


def parse_formats(value: str | Sequence[str]) -> tuple[str, ...]:
    """Accepts "txt,docx" or a sequence; rejects unknown formats loudly."""
    raw = value.replace(";", ",").split(",") if isinstance(value, str) else list(value)
    formats: list[str] = []
    for item in raw:
        name = str(item).strip().lower().replace("_", "-")
        if not name:
            continue
        if name == "word":
            name = "docx"
        if name == "md":
            name = "markdown"
        if name == "excel":
            name = "xlsx"
        if name == "searchable-pdf":
            name = "pdf"
        if name not in ALL_FORMATS:
            raise AutomationError(
                tr("Unknown export format: {0}. Choose from: {1}.", name, ', '.join(ALL_FORMATS)))
        if name not in formats:
            formats.append(name)
    if not formats:
        raise AutomationError(tr("Choose at least one export format."))
    return tuple(formats)


def ensure_output_folder(folder: Path, sources: Iterable[Path] = ()) -> Path:
    """Creates an output folder and refuses obvious unsafe choices."""
    output = Path(folder).expanduser()
    if not str(output).strip() or str(output) in (".", ""):
        raise AutomationError(tr("Choose an output folder."))
    try:
        output = output.resolve()
    except OSError as error:
        raise AutomationError(tr("The output folder could not be resolved: {0}", error)) from error
    if any(output == Path(source).resolve() for source in sources):
        raise AutomationError(tr("The output folder cannot be the source document itself."))
    try:
        output.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise AutomationError(
            tr("The output folder could not be created. Choose a writable folder.")) from error
    return output


def load_profile(name: Optional[str], folder: Optional[Path] = None) -> BatchProfile:
    if not name:
        return BatchProfile()
    store = ProfileStore(folder)
    profile = store.load(name)
    if profile is None:
        available = ", ".join(store.names()) or "none"
        raise AutomationError(tr("No saved profile named {0}. Available profiles: {1}.", repr(name), available))
    return profile


def options_from_profile(profile: BatchProfile) -> RecognitionOptions:
    return profile.recognition_options()


def recognize(paths: Sequence[Path], options: Optional[RecognitionOptions] = None,
              token: Optional[CancellationToken] = None, progress: Optional[Callable] = None,
              message_language: str = "en") -> RecognitionDocument:
    from .paddle_engine import PaddleEngine

    sources = [Path(path) for path in paths]
    if not sources:
        raise AutomationError(tr("Choose at least one document."))
    for path in sources:
        if not path.exists():
            raise AutomationError(tr("The file does not exist: {0}", path))
        if not is_ocr_source(path):
            raise AutomationError(tr("This is not a PDF or an image file: {0}", path))
    engine = PaddleEngine()
    try:
        job = RecognitionJob(engine, options or RecognitionOptions(),
                             message_language=message_language)
        return job.run(sources, token or CancellationToken(), progress=progress)
    finally:
        engine.close()


def _document_words(document: RecognitionDocument):
    return document.words


def proofread(document: RecognitionDocument, options: Optional[ProofreadingOptions] = None
              ) -> tuple[list, str, int]:
    """Returns issues, corrected text and the number of applied suggestions (none by default)."""
    issues = analyze(document.plain_text, _document_words(document), document.pages, options)
    return issues, document.plain_text, 0


def proofread_report(document: RecognitionDocument, options: Optional[ProofreadingOptions] = None
                     ) -> str:
    issues, _text, _applied = proofread(document, options)
    lines = [tr("TextBridge proofreading report"), "==============================", ""]
    summary = quality_summary(issues)
    lines.append(tr("Possible problems: {0}", len(issues)))
    for kind, count in sorted(summary.items()):
        lines.append(f"- {kind_label(kind)}: {count}")
    lines.append("")
    for number, issue in enumerate(issues, 1):
        lines.append(f"{number}. " + tr("Page {0}", issue.page) + f". {kind_label(issue.kind)}. "
                     f"{issue.message}")
        lines.append("   " + tr("Text: {0}", repr(issue.text)))
        if issue.suggestion:
            lines.append("   " + tr("Suggestion: {0}", repr(issue.suggestion)))
    lines.extend(["", tr("Nothing was changed. Apply a suggestion only after checking the source."),
                  ""])
    return "\n".join(lines)


def structure_text(document: RecognitionDocument, markdown: bool = False) -> str:
    result = analyze_document(document)
    return blocks_to_markdown(result.blocks) if markdown else blocks_to_text(
        result.blocks, include_markers=True)


def structure_outline(document: RecognitionDocument) -> list[dict]:
    result = analyze_document(document)
    return [{"level": entry.level, "kind": entry.kind, "text": entry.text,
             "page": entry.page, "order": entry.order} for entry in result.outline]


def tables_for(document: RecognitionDocument):
    return detect_tables(document)


def tables_text(document: RecognitionDocument) -> str:
    return tables_to_text(tables_for(document))


def _json_document(document: RecognitionDocument) -> str:
    data = {
        "page_count": document.page_count,
        "plain_text": document.plain_text,
        "pages": [{"number": page.number, "text": page.text, "source": page.source,
                   "used_pdf_text": page.used_pdf_text} for page in document.pages],
        "blocks": [{"kind": block.kind, "text": block.text, "page": block.page,
                    "right_to_left": block.right_to_left} for block in document.blocks],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def export_document(document: RecognitionDocument, output_folder: Path, stem: str,
                    formats: Sequence[str], source: Optional[Path] = None,
                    title: str = "", include_report: bool = True,
                    descriptions: Sequence[tuple[str, str]] = (),
                    token: Optional[CancellationToken] = None) -> tuple[list[Path], list[Path]]:
    """Writes every requested format. Returns (outputs, reports)."""
    output = ensure_output_folder(output_folder, [source] if source else [])
    formats = parse_formats(formats)
    safe_stem = sanitize_name(stem or (Path(source).stem if source else "recognized-text"))
    title = title.strip() or safe_stem
    outputs: list[Path] = []
    reports: list[Path] = []
    structure = analyze_document(document)
    tables = detect_tables(document)
    language = ("ar" if any(block.right_to_left for block in structure.blocks)
                else "en")

    if "txt" in formats:
        outputs.append(export_txt(unique_path(output, safe_stem, ".txt"), document.plain_text,
                                  source=source))
    if "docx" in formats:
        outputs.append(export_docx(unique_path(output, safe_stem, ".docx"), document.plain_text,
                                   title=title, page_ranges=document.page_ranges, source=source))
    if "html" in formats:
        outputs.append(export_html(unique_path(output, safe_stem, ".html"), document.plain_text,
                                   title=title, page_ranges=document.page_ranges))
    if "markdown" in formats:
        outputs.append(export_markdown(unique_path(output, safe_stem, ".md"),
                                       document.plain_text, title=title,
                                       page_ranges=document.page_ranges))
    if "pdf" in formats:
        outputs.append(export_searchable_pdf(unique_path(output, safe_stem, ".pdf"),
                                             document.pages, source=source, title=title,
                                             token=token))
    if "epub" in formats:
        target = export_epub(unique_path(output, safe_stem, ".epub"), title, structure.blocks,
                             tables, language, descriptions, source=source)
        outputs.append(target)
        if include_report:
            reports.append(export_report(report_path_for(target),
                                         build_report(title, "EPUB", structure.blocks,
                                                      tables, descriptions,
                                                      structure.columns_detected, target)))
    if "semantic-docx" in formats:
        target = export_semantic_docx(unique_path(output, safe_stem + "-semantic", ".docx"),
                                      title, structure.blocks, tables, descriptions, language,
                                      source=source)
        outputs.append(target)
        if include_report:
            reports.append(export_report(report_path_for(target),
                                         build_report(title, "Semantic Word", structure.blocks,
                                                      tables, descriptions,
                                                      structure.columns_detected, target)))
    if "csv" in formats or "xlsx" in formats:
        if not tables:
            raise AutomationError(
                tr("No tables were detected, so no table workbook was written. Use the tables "
                   "report to check the document, or export the text instead."))
        if "csv" in formats:
            outputs.append(export_csv(unique_path(output, safe_stem + "-tables", ".csv"),
                                      tables, source=source))
        if "xlsx" in formats:
            outputs.append(export_xlsx(unique_path(output, safe_stem + "-tables", ".xlsx"),
                                       tables, source=source))
    if "json" in formats:
        target = unique_path(output, safe_stem, ".json")
        target.write_text(_json_document(document), encoding="utf-8")
        outputs.append(target)
    if "structure-txt" in formats:
        target = unique_path(output, safe_stem + "-structure", ".txt")
        target.write_text(structure_text(document), encoding="utf-8")
        outputs.append(target)
    if "structure-md" in formats:
        target = unique_path(output, safe_stem + "-structure", ".md")
        target.write_text(structure_text(document, markdown=True), encoding="utf-8")
        outputs.append(target)
    if "txt" in formats and tables:
        target = unique_path(output, safe_stem + "-tables", ".txt")
        target.write_text(table_text_block(tables), encoding="utf-8")
        outputs.append(target)
    return outputs, reports


def table_text_block(tables: Sequence) -> str:
    return tables_to_text(tables)


def translate_document(document: RecognitionDocument, options: TranslationOptions,
                       api_key: str, consent: bool, mode: str = "both",
                       token: Optional[CancellationToken] = None):
    if not consent:
        raise AutomationError(
            tr("Online translation needs explicit consent. Run again with --consent after reading "
               "the privacy note. Nothing was sent."))
    result = translate(document.plain_text, options, api_key, consent=True, token=token)
    return result, bilingual_text(document.plain_text, result.text, mode,
                                  result.source_language, result.target_language)


def sanitize_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", str(name)).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:120] or "recognized-text"


def sanitize_log(text: str, api_key: str = "") -> str:
    value = str(text)
    if api_key:
        value = value.replace(api_key, "[hidden]")
    value = re.sub(r"(?i)(authorization|api[-_ ]?key|x-goog-api-key)\s*[:=]\s*\S+",
                   r"\1: [hidden]", value)
    return value[:2000]


def batch_run(paths: Sequence[Path], output_folder: Path, profile: Optional[BatchProfile] = None,
              queue_path: Optional[Path] = None, token: Optional[CancellationToken] = None,
              on_item: Optional[Callable] = None, progress: Optional[Callable] = None,
              report_path: Optional[Path] = None):
    from .paddle_engine import PaddleEngine

    output = ensure_output_folder(output_folder, paths)
    profile = profile or BatchProfile()
    # Without an explicit queue file this run gets its own queue. It must not pick up, run or
    # mark the jobs that are saved in the Advanced Batch window, and a file that was processed
    # once before must be processed again when it is asked for again.
    queue = BatchQueue(queue_path) if queue_path is not None else BatchQueue.in_memory()
    queue.add(paths)
    if not queue.jobs:
        raise AutomationError(tr("No supported documents were found in the chosen paths."))
    engine = PaddleEngine()
    try:
        runner = AdvancedBatchRunner(engine, output, profile)
        report = runner.run(queue, token or CancellationToken(), on_item=on_item,
                            progress=progress, report_path=report_path)
    finally:
        engine.close()
    return report


def monitor_once(folders: Sequence[Path], output_folder: Path, profile: BatchProfile,
                 options: Optional[MonitorOptions] = None,
                 state_path: Optional[Path] = None, log_path: Optional[Path] = None,
                 token: Optional[CancellationToken] = None,
                 process: bool = True) -> tuple[list[Path], list[Path], Optional[Path]]:
    """Scans watched folders once and optionally processes new stable files as a batch."""
    monitor_options = options or MonitorOptions(tuple(folders), (Path(output_folder),))
    monitor = FolderMonitor(monitor_options, state_path, log_path)
    new_files = monitor.scan(token)
    if not new_files or not process:
        return new_files, [], None
    report = batch_run(new_files, output_folder, profile, token=token)
    mark_monitor_results(monitor, new_files, report)
    return new_files, [output for item in report.items for output in item.outputs], (
        report.report_path)


def mark_monitor_results(monitor: FolderMonitor, paths: Sequence[Path], report) -> None:
    """Records each watched file as processed or failed from its own result in the report."""
    failed = {str(Path(item.path).resolve()).lower(): item.error
              for item in report.items if item.status != "Done"}
    for path in paths:
        key = str(Path(path).resolve()).lower()
        if key in failed:
            monitor.mark_failed(path, failed[key] or tr("See the advanced batch report."))
        else:
            monitor.mark_processed(path, tr("Processed by the folder monitor."))


def verify_pdf(path: Path, expected_pages: Sequence[str] = ()):
    return verify_searchable_pdf(path, expected_pages)


def now_text() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def describe_environment() -> dict:
    """Small, safe diagnostic block for logs and the CLI info command."""
    return {"time": now_text(), "platform": os.name, "python": os.sys.version.split()[0]}
