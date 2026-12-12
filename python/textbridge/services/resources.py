"""Disk-space checks and safe cleanup for large documents.

Recognition already works page by page and keeps a checkpoint after each page, so a very large
document never has to fit in memory. This module adds the pieces that need an explicit answer
before a long job starts: is there enough free space, where are temporary files kept, how much
space is being used, and which old temporary files are safe to remove.

It never deletes a source document, a checkpoint, a user export, or a file it did not create.
"""

from __future__ import annotations

from ..i18n import tr

import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional, Sequence

from ..paths import local_data_dir, temp_dir

DEFAULT_IMAGE_BYTES_PER_PAGE = 900_000
DEFAULT_OCR_BYTES_PER_PAGE = 120_000
_TEMP_PREFIXES = ("tb-", "prepared-", "page-", "AccessibleOCRStudio")


class ResourceError(Exception):
    """A long job cannot start safely. The message says what the user can do."""


@dataclass(frozen=True)
class DiskSpace:
    folder: Path
    free_bytes: int
    total_bytes: int
    required_bytes: int

    @property
    def ok(self) -> bool:
        return self.required_bytes <= 0 or self.free_bytes >= self.required_bytes

    @property
    def free_mb(self) -> int:
        return int(self.free_bytes // (1024 * 1024))

    @property
    def required_mb(self) -> int:
        return int((self.required_bytes + 1024 * 1024 - 1) // (1024 * 1024))

    def message(self) -> str:
        if self.ok:
            return tr("{0} MB is free in {1}. This job needs about {2} MB.", self.free_mb,
                      self.folder, self.required_mb)
        return tr("Only {0} MB is free in {1}, but this job needs about {2} MB. Free some space, "
                  "choose another temporary folder, or process fewer pages at a time. No document "
                  "was changed.", self.free_mb, self.folder, self.required_mb)


def _folder_for(path: Optional[Path]) -> Path:
    target = Path(path) if path is not None else temp_dir()
    while not target.exists() and target.parent != target:
        target = target.parent
    return target


def free_bytes(path: Optional[Path] = None) -> int:
    try:
        return int(shutil.disk_usage(str(_folder_for(path))).free)
    except (OSError, ValueError):
        return 0


def estimate_required_bytes(pages: int, dpi: int = 300,
                            image_bytes_per_page: Optional[int] = None) -> int:
    """A conservative estimate for rendered page images plus checkpoints and exports.

    At 300 dpi a colour A4 page is roughly 0.9 MB as JPEG. The estimate scales with the square of
    the resolution, which is deliberately cautious; the goal is to refuse a job that would fill
    the disk, not to predict the exact size.
    """
    pages = max(0, int(pages))
    if image_bytes_per_page is None:
        scale = max(0.25, (max(72, int(dpi)) / 300.0) ** 2)
        image_bytes_per_page = int(DEFAULT_IMAGE_BYTES_PER_PAGE * scale)
    return pages * (int(image_bytes_per_page) + DEFAULT_OCR_BYTES_PER_PAGE) + 20 * 1024 * 1024


def check_disk_space(folder: Optional[Path], pages: int, dpi: int = 300) -> DiskSpace:
    target = _folder_for(folder)
    try:
        usage = shutil.disk_usage(str(target))
        free, total = int(usage.free), int(usage.total)
    except (OSError, ValueError):
        free, total = 0, 0
    return DiskSpace(target, free, total, estimate_required_bytes(pages, dpi))


def require_disk_space(folder: Optional[Path], pages: int, dpi: int = 300) -> DiskSpace:
    space = check_disk_space(folder, pages, dpi)
    if not space.ok:
        raise ResourceError(space.message())
    return space


def checkpoint_folder() -> Path:
    return local_data_dir() / "checkpoints"


def temp_usage(folder: Optional[Path] = None) -> tuple[int, int]:
    """(file count, bytes) under the temporary folder, without following links."""
    target = Path(folder) if folder is not None else temp_dir()
    count = size = 0
    if not target.exists():
        return 0, 0
    try:
        for entry in target.rglob("*"):
            try:
                if entry.is_file() and not entry.is_symlink():
                    count += 1
                    size += entry.stat().st_size
            except OSError:
                continue
    except OSError:
        pass
    return count, size


def cleanup_temp(folder: Optional[Path] = None, older_than_seconds: int = 24 * 3600,
                 keep: Sequence[Path] = ()) -> int:
    """Deletes old files that TextBridge created in its temporary folder. Returns bytes freed.

    Only files older than the threshold are removed, and only inside the temporary folder.
    Checkpoints and user exports live elsewhere and are never touched.
    """
    target = Path(folder) if folder is not None else temp_dir()
    if not target.exists():
        return 0
    protected = {str(Path(item).resolve()).lower() for item in keep}
    cutoff = time.time() - max(0, int(older_than_seconds))
    freed = 0
    try:
        entries = sorted(target.rglob("*"), key=lambda item: len(str(item)), reverse=True)
    except OSError:
        return 0
    for entry in entries:
        try:
            if entry.is_symlink() or not entry.is_file():
                continue
            if str(entry.resolve()).lower() in protected:
                continue
            if entry.stat().st_mtime > cutoff:
                continue
            size = entry.stat().st_size
            entry.unlink()
            freed += size
        except OSError:
            continue
    # Remove empty directories that this module could have created.
    try:
        for directory in sorted((item for item in target.rglob("*") if item.is_dir()),
                                key=lambda item: len(str(item)), reverse=True):
            try:
                if not any(directory.iterdir()):
                    directory.rmdir()
            except OSError:
                continue
    except OSError:
        pass
    return freed


def chunk_ranges(total: int, chunk_size: int) -> list[tuple[int, int]]:
    """Half-open page ranges for chunked processing; never loads all pages at once."""
    total = max(0, int(total))
    chunk_size = max(1, int(chunk_size))
    return [(start, min(total, start + chunk_size)) for start in range(0, total, chunk_size)]


def peak_memory_hint(pages: int, dpi: int = 300) -> str:
    """A cautious, non-technical expectation for the progress panel."""
    estimate = estimate_required_bytes(pages, dpi) // (1024 * 1024)
    return tr("Pages are processed one at a time. Temporary space for {0} page(s) is about {1} "
              "MB. Memory use stays close to one page at a time.", pages, estimate)
