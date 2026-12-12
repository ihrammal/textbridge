"""Watched-folder automation for the Pro edition.

A folder is only ever watched by explicit choice. A file is picked up after its size and
modification time stay unchanged for a settling period, so a document that is still being
copied, scanned or written is not read half-finished. Every file is processed once; the record
of seen files survives a restart. Output folders are excluded automatically, so an export can
never be picked up again as a new input.

The monitor never deletes, moves or renames a source file. It only reports new stable files and
keeps a plain-text activity log in the Alpha's own local data folder.
"""

from __future__ import annotations

from ..i18n import tr

import datetime as _dt
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional, Sequence

from ..paths import app_data_dir, local_data_dir
from .batch import collect_documents
from .cancellation import CancellationToken

_IGNORED_NAMES = frozenset({"thumbs.db", "desktop.ini"})
_IGNORED_PREFIXES = ("~$", ".~", "tb-monitor")


def default_state_path() -> Path:
    return local_data_dir() / "monitor-state.json"


def default_log_path() -> Path:
    return local_data_dir() / "monitor-activity.log"


def default_settings_path() -> Path:
    return app_data_dir() / "monitor-settings.json"


def load_monitor_settings(path: Optional[Path] = None) -> dict:
    """The watched folders and options chosen last time. Missing or damaged files give defaults."""
    target = Path(path) if path is not None else default_settings_path()
    result = {"folders": [], "output": "", "settle_seconds": 10, "interval_seconds": 30,
              "recursive": True}
    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return result
    if not isinstance(data, dict):
        return result
    folders = data.get("folders")
    if isinstance(folders, list):
        result["folders"] = [str(item) for item in folders if isinstance(item, str) and item.strip()]
    if isinstance(data.get("output"), str):
        result["output"] = data["output"]
    for key, low, high in (("settle_seconds", 0, 3600), ("interval_seconds", 5, 3600)):
        value = data.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            result[key] = max(low, min(high, value))
    if isinstance(data.get("recursive"), bool):
        result["recursive"] = data["recursive"]
    return result


def save_monitor_settings(settings: dict, path: Optional[Path] = None) -> bool:
    target = Path(path) if path is not None else default_settings_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except OSError:
        return False


@dataclass(frozen=True)
class MonitorOptions:
    folders: tuple[Path, ...] = ()
    output_folders: tuple[Path, ...] = ()
    recursive: bool = True
    settle_seconds: int = 10
    include_existing: bool = False
    max_files_per_scan: int = 200

    def normalized(self) -> "MonitorOptions":
        folders = tuple(_unique_paths(self.folders))
        outputs = tuple(_unique_paths(self.output_folders))
        return MonitorOptions(folders, outputs, self.recursive,
                              max(0, int(self.settle_seconds)),
                              self.include_existing, max(1, int(self.max_files_per_scan)))


@dataclass
class MonitorActivity:
    at: str
    path: str
    action: str
    detail: str = ""

    def to_line(self) -> str:
        text = f"{self.at} | {self.action} | {self.path}"
        return text + (f" | {self.detail}" if self.detail else "")


def _unique_paths(paths: Iterable[Path]) -> list[Path]:
    seen: set[str] = set()
    result: list[Path] = []
    for path in paths:
        try:
            resolved = Path(path).expanduser().resolve()
        except OSError:
            continue
        key = str(resolved).lower()
        if key not in seen:
            seen.add(key)
            result.append(resolved)
    return result


def _inside(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except (ValueError, OSError):
        return False


def _ignored(path: Path) -> bool:
    name = path.name.lower()
    if name in _IGNORED_NAMES or name.startswith(_IGNORED_PREFIXES):
        return True
    if any(part.startswith(".") for part in path.parts):
        return True
    return False


def _signature(path: Path) -> Optional[tuple[int, int]]:
    try:
        stat = path.stat()
    except OSError:
        return None
    if not path.is_file():
        return None
    return (int(stat.st_size), int(stat.st_mtime))


def _now_text() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


class FolderMonitor:
    """Scans watched folders and returns only new, settled, not-yet-processed files."""

    def __init__(self, options: MonitorOptions, state_path: Optional[Path] = None,
                 log_path: Optional[Path] = None) -> None:
        self.options = options.normalized()
        self.state_path = Path(state_path) if state_path is not None else default_state_path()
        self.log_path = Path(log_path) if log_path is not None else default_log_path()
        self._seen: dict[str, list[int]] = {}
        self._first_seen: dict[str, dict] = {}
        self.load()

    # ------------------------------------------------------------------ persistence

    def load(self) -> None:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        seen = data.get("seen")
        first = data.get("first_seen")
        if isinstance(seen, dict):
            for key, value in seen.items():
                if isinstance(value, list) and len(value) == 2:
                    try:
                        self._seen[str(key)] = [int(value[0]), int(value[1])]
                    except (TypeError, ValueError):
                        continue
        if isinstance(first, dict):
            for key, value in first.items():
                if isinstance(value, dict) and isinstance(value.get("signature"), list):
                    self._first_seen[str(key)] = value

    def save(self) -> bool:
        payload = {"version": 1, "seen": self._seen, "first_seen": self._first_seen}
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.state_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
            temporary.replace(self.state_path)
            return True
        except OSError:
            return False

    def reset(self) -> None:
        """Forgets every seen file so the next scan may report them again. Sources are untouched."""
        self._seen.clear()
        self._first_seen.clear()
        self.save()

    @property
    def seen_count(self) -> int:
        return len(self._seen)

    # ------------------------------------------------------------------ log

    def log(self, path: Path, action: str, detail: str = "") -> None:
        activity = MonitorActivity(_now_text(), str(path), action, detail)
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(activity.to_line() + "\n")
        except OSError:
            pass

    def recent_activity(self, limit: int = 200) -> list[str]:
        try:
            lines = self.log_path.read_text(encoding="utf-8-sig").splitlines()
        except OSError:
            return []
        return lines[-max(1, int(limit)):]

    # ------------------------------------------------------------------ scanning

    def _candidates(self) -> list[Path]:
        if not self.options.folders:
            return []
        found = collect_documents(self.options.folders, self.options.recursive)
        result: list[Path] = []
        for path in found:
            if _ignored(path):
                continue
            if any(_inside(path, folder) for folder in self.options.output_folders):
                continue
            result.append(path)
        result.sort(key=lambda item: (str(item).lower()))
        return result

    def scan(self, token: Optional[CancellationToken] = None,
             now: Optional[float] = None) -> list[Path]:
        """Returns new stable files. Call repeatedly; the first scan only records a baseline."""
        token = token or CancellationToken()
        now = time.time() if now is None else float(now)
        ready: list[Path] = []
        changed = False
        for path in self._candidates():
            token.raise_if_cancelled()
            signature = _signature(path)
            if signature is None:
                continue
            key = str(path).lower()
            if self._seen.get(key) == list(signature):
                continue
            previous = self._first_seen.get(key)
            if previous is None:
                self._first_seen[key] = {"signature": list(signature), "first": now}
                changed = True
                if not self.options.include_existing and self.options.settle_seconds > 0:
                    continue
                # With no settling period, a file is accepted on the first scan.
                if self.options.settle_seconds > 0:
                    continue
            elif previous.get("signature") != list(signature):
                self._first_seen[key] = {"signature": list(signature), "first": now}
                changed = True
                continue
            elif now - float(previous.get("first", now)) < self.options.settle_seconds:
                continue
            if len(ready) >= self.options.max_files_per_scan:
                break
            ready.append(path)
            self._seen[key] = list(signature)
            self._first_seen.pop(key, None)
            changed = True
            self.log(path, "picked up", "Stable file is ready for processing.")
        if changed:
            self.save()
        return ready

    def mark_processed(self, path: Path, detail: str = "") -> None:
        signature = _signature(path)
        if signature is None:
            return
        key = str(path).lower()
        self._seen[key] = list(signature)
        self._first_seen.pop(key, None)
        self.save()
        self.log(path, "processed", detail)

    def mark_failed(self, path: Path, detail: str = "") -> None:
        signature = _signature(path)
        if signature is None:
            return
        key = str(path).lower()
        # Keep the signature so the same failed file is not retried in a tight loop. Clearing
        # the state (Reset Seen Files) is the documented way to try again.
        self._seen[key] = list(signature)
        self._first_seen.pop(key, None)
        self.save()
        self.log(path, "failed", detail or "See the advanced batch report.")


def monitor_summary(options: MonitorOptions) -> str:
    """One accessible sentence describing what will be watched."""
    folders = len(options.folders)
    if not folders:
        return tr("No folders are being watched.")
    settling = max(0, int(options.settle_seconds))
    return tr("Watching {0} folder(s). A file is processed after it has not changed for {1} "
              "second(s). Output folders are excluded.", folders, settling)
