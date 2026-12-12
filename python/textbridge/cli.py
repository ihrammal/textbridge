"""TextBridge Pro command-line interface.

Run `textbridge-cli --help` for the available commands. Every command that reads, exports,
translates or monitors is a Pro capability and asks the same licensing service as the window.
`info` is available without a licence so a user can see the edition and trial state.

The command line never stores an API key in its arguments: translation reads the key from
Windows Credential Manager, as the window does. That keeps keys out of shell history and logs.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Optional, Sequence

from . import i18n
from .i18n import tr
from .licensing import PRO_FEATURES, TrialStatus, default_service
from .services import automation
from .services.accessible_export import report_path_for
from .services.ai_descriptions import AiError
from .services.cancellation import CancellationToken, OperationCancelled
from .credentials import CredentialError, get_secret
from .services.documents import DocumentError
from .services.exporters import ExportError
from .services.folder_monitor import MonitorOptions, monitor_summary
from .services.proofreading import ProofreadingOptions, apply_suggestions
from .services.translation import LANGUAGES, TranslationOptions

_CLI_FEATURE = "command_line_automation"


def _print(text: str = "", json_mode: bool = False, stream=None) -> None:
    if json_mode:
        return
    stream = stream or sys.stdout
    try:
        stream.write(text + "\n")
    except UnicodeEncodeError:
        stream.write(text.encode("ascii", "replace").decode("ascii") + "\n")


def _emit(data: dict, json_mode: bool, text: str = "") -> None:
    if json_mode:
        sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    elif text:
        _print(text)


def _configuration() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="textbridge-cli",
        description=tr("Automate TextBridge recognition, exports, proofreading, translation and "
                       "watched folders without opening the window."),
    )
    parser.add_argument("--language", choices=("en", "ar"), default="en",
                        help=tr("Messages and report language."))
    parser.add_argument("--json", action="store_true", help=tr("Print machine-readable JSON."))
    parser.add_argument("--version", action="version", version="TextBridge CLI 2.0.0 Alpha 1")
    commands = parser.add_subparsers(dest="command")

    info = commands.add_parser("info", help=tr("Show edition, licence and trial information."))
    info.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                      help=argparse.SUPPRESS)

    def add_recognition_arguments(command: argparse.ArgumentParser) -> None:
        command.add_argument("paths", nargs="+", help=tr("PDF or image files."))
        command.add_argument("-o", "--output", required=True, help=tr("Output folder."))
        command.add_argument("-f", "--formats", default="txt",
                             help=tr("Comma-separated formats: ") + ", ".join(automation.ALL_FORMATS))
        command.add_argument("--profile", default="", help=tr("Saved batch profile name."))
        command.add_argument("--dpi", type=int, default=0, help=tr("Recognition resolution."))
        command.add_argument("--languages", default="", help=tr("Recognition language codes, for "
                                                                 "example ara+eng+fra."))
        command.add_argument("--title", default="", help=tr("Document title for exports."))
        command.add_argument("--no-report", action="store_true",
                             help=tr("Do not write accessibility reports."))

    recognize = commands.add_parser(
        "recognize", help=tr("Recognize files and export the requested formats."))
    add_recognition_arguments(recognize)

    export = commands.add_parser(
        "export", help=tr("Recognize and write the Pro accessible formats."))
    add_recognition_arguments(export)

    structure = commands.add_parser(
        "structure", help=tr("Show headings, reading order and document outline."))
    structure.add_argument("paths", nargs="+", help=tr("PDF or image files."))
    structure.add_argument("--profile", default="", help=tr("Saved batch profile name."))
    structure.add_argument("--markdown", action="store_true", help=tr("Show Markdown outline."))

    tables = commands.add_parser(
        "tables", help=tr("Detect tables and write CSV, Excel or a text report."))
    tables.add_argument("paths", nargs="+", help=tr("PDF or image files."))
    tables.add_argument("-o", "--output", default="", help=tr("Output folder for table files."))
    tables.add_argument("-f", "--formats", default="", help=tr("csv, xlsx, or both."))
    tables.add_argument("--profile", default="", help=tr("Saved batch profile name."))

    proofread = commands.add_parser(
        "proofread", help=tr("Report likely OCR problems without changing anything."))
    proofread.add_argument("paths", nargs="+", help=tr("PDF or image files."))
    proofread.add_argument("-o", "--output", default="", help=tr("Output folder for the report."))
    proofread.add_argument("--threshold", type=float, default=70.0,
                           help=tr("Low confidence threshold."))
    proofread.add_argument("--apply", action="store_true",
                           help=tr("Write a separate corrected copy after applying safe, "
                                   "non-overlapping suggestions. The source is never changed."))
    proofread.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                           help=argparse.SUPPRESS)

    translate_command = commands.add_parser(
        "translate", help=tr("Translate recognized text with your own provider key."))
    translate_command.add_argument("paths", nargs="+", help=tr("PDF or image files."))
    translate_command.add_argument("-o", "--output", required=True, help=tr("Output folder."))
    translate_command.add_argument("--source", default="auto",
                                   choices=("auto",) + tuple(code for code, _name in LANGUAGES))
    translate_command.add_argument("--target", required=True,
                                   choices=tuple(code for code, _name in LANGUAGES))
    translate_command.add_argument("--provider", default="Gemini",
                                   choices=("Gemini", "OpenAI", "Groq"))
    translate_command.add_argument("--model", default="", help=tr("Provider model name."))
    translate_command.add_argument("--mode", default="both", choices=("original", "translated", "both"))
    translate_command.add_argument("--consent", action="store_true",
                                   help=tr("Confirm that document text may be sent online."))

    batch = commands.add_parser(
        "batch", help=tr("Run the professional queue with retries and reports."))
    batch.add_argument("paths", nargs="+", help=tr("Files or folders."))
    batch.add_argument("-o", "--output", required=True, help=tr("Output folder."))
    batch.add_argument("-f", "--formats", default="txt",
                       help=tr("Comma-separated formats: ") + ", ".join(automation.ALL_FORMATS))
    batch.add_argument("--profile", default="", help=tr("Saved batch profile name."))
    batch.add_argument("--retry", type=int, default=1, help=tr("Retries after a failure."))
    batch.add_argument("--naming", default="{name}", help=tr("Output name template."))
    batch.add_argument("--combine", action="store_true", help=tr("Also write one combined text file."))
    batch.add_argument("--queue", default="", help=tr("Queue file path."))

    monitor = commands.add_parser(
        "monitor", help=tr("Watch folders and process new stable documents."))
    monitor.add_argument("folders", nargs="+", help=tr("Folders to watch."))
    monitor.add_argument("-o", "--output", required=True, help=tr("Output folder, also excluded "
                                                                  "from watching."))
    monitor.add_argument("-f", "--formats", default="txt", help=tr("Comma-separated formats."))
    monitor.add_argument("--profile", default="", help=tr("Saved batch profile name."))
    monitor.add_argument("--settle", type=int, default=10,
                         help=tr("Seconds a file must stay unchanged."))
    monitor.add_argument("--interval", type=int, default=30, help=tr("Seconds between scans."))
    monitor.add_argument("--once", action="store_true", help=tr("Scan and process once, then exit."))
    return parser


def _check_licence(feature_id: str) -> bool:
    service = default_service()
    if service.check_feature(feature_id):
        return True
    snapshot = service.snapshot
    # A trial that has ended leaves the Free edition, so the trial state itself is checked.
    if getattr(snapshot.trial.status, "value", "") == TrialStatus.EXPIRED.value:
        _print(tr("The Pro trial has ended. This command needs a Pro licence. Nothing was changed."),
               stream=sys.stderr)
    else:
        _print(tr("This is a Pro feature. Activate a licence in the TextBridge window, or start "
                  "the opt-in trial there. Nothing was changed."), stream=sys.stderr)
    return False


def _profile(args) -> automation.BatchProfile:
    profile = automation.load_profile(getattr(args, "profile", "") or None)
    if getattr(args, "dpi", 0):
        profile = automation.BatchProfile(**{**profile.to_dict(), "dpi": max(72, args.dpi)})
    if getattr(args, "languages", ""):
        profile = automation.BatchProfile(**{**profile.to_dict(), "languages": args.languages})
    if getattr(args, "formats", ""):
        profile = automation.BatchProfile(**{**profile.to_dict(),
                                             "formats": automation.parse_formats(args.formats)})
    return profile


def _recognize(paths: Sequence[str], profile: automation.BatchProfile,
               token: CancellationToken) -> automation.RecognitionDocument:
    return automation.recognize([Path(path) for path in paths],
                                automation.options_from_profile(profile), token,
                                message_language=i18n.is_arabic() and "ar" or "en")


def _error_text(error: BaseException) -> str:
    return automation.sanitize_log(str(error)) or error.__class__.__name__


def _run_recognize(args, json_mode: bool) -> int:
    if not _check_licence(_CLI_FEATURE):
        return automation.EXIT_LICENCE
    if args.command == "export":
        formats = automation.parse_formats(args.formats)
        pro_only = [name for name in formats if name in automation.PRO_FORMATS]
        if not pro_only:
            _print(tr("The export command writes the Pro formats. Add at least one of: {0}",
                      ", ".join(automation.PRO_FORMATS)), stream=sys.stderr)
            return automation.EXIT_USAGE
    token = CancellationToken()
    try:
        profile = _profile(args)
        document = _recognize(args.paths, profile, token)
        outputs, reports = automation.export_document(
            document, Path(args.output), Path(args.paths[0]).stem, args.formats,
            source=Path(args.paths[0]) if len(args.paths) == 1 else None,
            title=args.title, include_report=not args.no_report)
    except (automation.AutomationError, DocumentError, ExportError, OSError, RuntimeError) as error:
        _emit({"ok": False, "error": _error_text(error)}, json_mode)
        if not json_mode:
            _print(_error_text(error), stream=sys.stderr)
        return automation.EXIT_FAILED
    except OperationCancelled:
        _emit({"ok": False, "error": "cancelled"}, json_mode)
        return automation.EXIT_CANCELLED
    data = {"ok": True, "pages": document.page_count,
            "outputs": [str(path) for path in outputs],
            "reports": [str(path) for path in reports], "formats": list(
                automation.parse_formats(args.formats))}
    _emit(data, json_mode, tr("Recognized {0} page(s). Wrote {1} file(s).",
                              document.page_count, len(outputs)))
    if not json_mode:
        for path in outputs:
            _print(f"  {path}")
    return automation.EXIT_OK


def _run_structure(args, json_mode: bool) -> int:
    if not _check_licence("document_structure"):
        return automation.EXIT_LICENCE
    try:
        profile = _profile(args)
        document = _recognize(args.paths, profile, CancellationToken())
        blocks = automation.structure_text(document, markdown=args.markdown)
        outline = automation.structure_outline(document)
    except (automation.AutomationError, DocumentError, OSError, RuntimeError) as error:
        _emit({"ok": False, "error": _error_text(error)}, json_mode)
        return automation.EXIT_FAILED
    _emit({"ok": True, "outline": outline, "text": blocks}, json_mode, blocks)
    return automation.EXIT_OK


def _run_tables(args, json_mode: bool) -> int:
    if not _check_licence("advanced_tables"):
        return automation.EXIT_LICENCE
    try:
        profile = _profile(args)
        document = _recognize(args.paths, profile, CancellationToken())
        tables = automation.tables_for(document)
        report = automation.tables_text(document)
        outputs: list[Path] = []
        if args.formats:
            if not args.output:
                raise automation.AutomationError(
                    tr("Choose an output folder with -o when exporting table files."))
            formats = automation.parse_formats(args.formats)
            if any(name not in ("csv", "xlsx") for name in formats):
                raise automation.AutomationError(tr("Table export accepts only csv and xlsx."))
            outputs, _reports = automation.export_document(
                document, Path(args.output), Path(args.paths[0]).stem, formats,
                source=Path(args.paths[0]) if len(args.paths) == 1 else None)
    except (automation.AutomationError, DocumentError, ExportError, OSError, RuntimeError) as error:
        _emit({"ok": False, "error": _error_text(error)}, json_mode)
        if not json_mode:
            _print(_error_text(error), stream=sys.stderr)
        return automation.EXIT_FAILED
    data = {"ok": True, "tables": len(tables), "text": report,
            "outputs": [str(path) for path in outputs]}
    _emit(data, json_mode, report)
    return automation.EXIT_OK


def _run_proofread(args, json_mode: bool) -> int:
    if not _check_licence("professional_proofreading"):
        return automation.EXIT_LICENCE
    try:
        profile = _profile(args)
        document = _recognize(args.paths, profile, CancellationToken())
        options = ProofreadingOptions(threshold=max(0.0, min(100.0, args.threshold)))
        issues, _text, _applied = automation.proofread(document, options)
        corrected = None
        if args.apply:
            corrected, applied = apply_suggestions(document.plain_text, issues)
            if args.output:
                output = automation.ensure_output_folder(Path(args.output))
                target = automation.unique_path(output, Path(args.paths[0]).stem + "-proofread",
                                                ".txt")
                target.write_text(corrected, encoding="utf-8")
            else:
                target = None
        else:
            applied, target = [], None
    except (automation.AutomationError, DocumentError, OSError, RuntimeError) as error:
        _emit({"ok": False, "error": _error_text(error)}, json_mode)
        return automation.EXIT_FAILED
    data = {"ok": True, "issues": [issue.to_dict() for issue in issues],
            "summary": automation.quality_summary(issues),
            "corrected_text": corrected,
            "corrected_file": str(target) if target else "",
            "applied": len(applied)}
    if json_mode:
        _emit(data, True)
    else:
        _print(automation.proofread_report(document, options))
        if target:
            _print(tr("Wrote a separate corrected copy: {0}", target))
    return automation.EXIT_OK


def _run_translate(args, json_mode: bool) -> int:
    if not _check_licence("translation"):
        return automation.EXIT_LICENCE
    if not args.consent:
        message = tr("Translation sends document text to your provider. Add --consent after "
                     "reading the privacy note. Nothing was sent.")
        _emit({"ok": False, "error": message}, json_mode)
        if not json_mode:
            _print(message, stream=sys.stderr)
        return automation.EXIT_USAGE
    try:
        key = get_secret(args.provider) or ""
    except CredentialError as error:
        message = tr("The saved API key could not be read: {0}", _error_text(error))
        _emit({"ok": False, "error": message}, json_mode)
        return automation.EXIT_FAILED
    if not key:
        message = tr("No API key is saved for {0}. Save it in the TextBridge window first.",
                     args.provider)
        _emit({"ok": False, "error": message}, json_mode)
        return automation.EXIT_FAILED
    try:
        profile = _profile(args)
        document = _recognize(args.paths, profile, CancellationToken())
        options = TranslationOptions(provider=args.provider, model=args.model,
                                     source_language=args.source,
                                     target_language=args.target)
        result, text = automation.translate_document(document, options, key, consent=True,
                                                     mode=args.mode)
        output = automation.ensure_output_folder(Path(args.output))
        target = automation.unique_path(output, Path(args.paths[0]).stem + "-translation", ".txt")
        target.write_text(text, encoding="utf-8")
    except (automation.AutomationError, DocumentError, AiError, OSError, RuntimeError) as error:
        message = automation.sanitize_log(_error_text(error), key)
        _emit({"ok": False, "error": message}, json_mode)
        if not json_mode:
            _print(message, stream=sys.stderr)
        return automation.EXIT_FAILED
    _emit({"ok": True, "source": result.source_language, "target": result.target_language,
           "output": str(target)}, json_mode,
          tr("Translated {0} characters from {1} to {2}. Wrote {3}.",
             len(document.plain_text), result.source_language, result.target_language, target))
    return automation.EXIT_OK


def _run_batch(args, json_mode: bool) -> int:
    if not _check_licence("advanced_batch"):
        return automation.EXIT_LICENCE
    token = CancellationToken()

    def on_item(item) -> None:
        if not json_mode:
            _print(f"[{item.status}] {item.path.name}" +
                   (f" - {item.error}" if item.error else ""))

    try:
        profile = _profile(args)
        profile = automation.BatchProfile(**{**profile.to_dict(),
                                             "retry_count": max(0, args.retry),
                                             "naming": args.naming, "combine": bool(args.combine)})
        report = automation.batch_run([Path(path) for path in args.paths], Path(args.output),
                                      profile, queue_path=Path(args.queue) if args.queue else None,
                                      token=token, on_item=on_item)
    except (automation.AutomationError, DocumentError, ExportError, OSError, RuntimeError) as error:
        _emit({"ok": False, "error": _error_text(error)}, json_mode)
        if not json_mode:
            _print(_error_text(error), stream=sys.stderr)
        return automation.EXIT_FAILED
    except OperationCancelled:
        _emit({"ok": False, "error": "cancelled"}, json_mode)
        return automation.EXIT_CANCELLED
    data = {"ok": report.failed == 0, "done": report.done, "failed": report.failed,
            "stopped": report.stopped, "report": str(report.report_path or ""),
            "items": [{"path": str(item.path), "status": item.status, "error": item.error,
                       "outputs": [str(output) for output in item.outputs]}
                      for item in report.items]}
    _emit(data, json_mode, report.to_text())
    return automation.EXIT_OK if report.failed == 0 else automation.EXIT_FAILED


def _run_monitor(args, json_mode: bool) -> int:
    if not _check_licence("folder_monitoring"):
        return automation.EXIT_LICENCE
    profile = _profile(args)
    folders = [Path(folder) for folder in args.folders]
    for folder in folders:
        if not folder.is_dir():
            message = tr("This folder does not exist: {0}", folder)
            _emit({"ok": False, "error": message}, json_mode)
            if not json_mode:
                _print(message, stream=sys.stderr)
            return automation.EXIT_USAGE
    output = automation.ensure_output_folder(Path(args.output), folders)
    options = MonitorOptions(tuple(folders), (output,), settle_seconds=max(0, args.settle))
    if not json_mode:
        _print(monitor_summary(options))
    token = CancellationToken()
    first = True
    try:
        while True:
            new_files, outputs, report = automation.monitor_once(
                folders, output, profile, options, token=token)
            if new_files:
                _emit({"ok": True, "new_files": [str(path) for path in new_files],
                       "outputs": [str(path) for path in outputs],
                       "report": str(report) if report else ""}, json_mode,
                      tr("Processed {0} new document(s).", len(new_files)))
            elif first and not json_mode:
                _print(tr("No new documents yet. Files are processed after they stay unchanged."))
            first = False
            if args.once:
                return automation.EXIT_OK
            time.sleep(max(5, args.interval))
    except KeyboardInterrupt:
        if not json_mode:
            _print(tr("Folder monitoring stopped."))
        return automation.EXIT_CANCELLED
    except OperationCancelled:
        return automation.EXIT_CANCELLED
    except (automation.AutomationError, DocumentError, ExportError, OSError, RuntimeError) as error:
        message = _error_text(error)
        _emit({"ok": False, "error": message}, json_mode)
        if not json_mode:
            _print(message, stream=sys.stderr)
        return automation.EXIT_FAILED


def _run_info(json_mode: bool) -> int:
    service = default_service()
    snapshot = service.refresh()
    data = {
        "product": "TextBridge",
        "version": "2.0.0 Alpha 1",
        "edition": snapshot.edition.value,
        "trial_status": snapshot.trial.status.value,
        "trial_days_remaining": snapshot.trial.days_remaining,
        "pro_features": [{"id": feature.id, "label": feature.label}
                         for feature in PRO_FEATURES.values()],
    }
    text = "\n".join([
        tr("TextBridge 2.0.0 Alpha 1"),
        tr("Edition: {0}", snapshot.edition.value),
        tr("Trial: {0} ({1} day(s) remaining)", snapshot.trial.status.value,
           snapshot.trial.days_remaining),
        tr("Pro capabilities: {0}", len(PRO_FEATURES)),
    ])
    _emit(data, json_mode, text)
    return automation.EXIT_OK


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _configuration()
    args = parser.parse_args(argv)
    if argv is None:
        argv = sys.argv[1:]
    # The per-command --json flag wins; argparse otherwise shares the value safely.
    if hasattr(args, "command") and args.command is None:
        parser.print_help()
        return automation.EXIT_USAGE
    if getattr(args, "language", "en") == "ar":
        try:
            i18n.configure("ar")
        except (OSError, ValueError):
            i18n.configure("en")
    else:
        i18n.configure("en")
    json_mode = bool(getattr(args, "json", False))
    try:
        if args.command == "info":
            return _run_info(json_mode)
        if args.command in ("recognize", "export"):
            return _run_recognize(args, json_mode)
        if args.command == "structure":
            return _run_structure(args, json_mode)
        if args.command == "tables":
            return _run_tables(args, json_mode)
        if args.command == "proofread":
            return _run_proofread(args, json_mode)
        if args.command == "translate":
            return _run_translate(args, json_mode)
        if args.command == "batch":
            return _run_batch(args, json_mode)
        if args.command == "monitor":
            return _run_monitor(args, json_mode)
    except KeyboardInterrupt:
        return automation.EXIT_CANCELLED
    except Exception as error:  # noqa: BLE001 - a CLI must return a code, never a traceback
        message = automation.sanitize_log(str(error)) or error.__class__.__name__
        _emit({"ok": False, "error": message}, json_mode)
        if not json_mode:
            _print(tr("The command failed: {0}", message), stream=sys.stderr)
        return automation.EXIT_FAILED
    parser.print_help()
    return automation.EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
