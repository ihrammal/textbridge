"""Consent-based update checks and verified downloads.

A check is a read-only HTTPS request. Nothing is downloaded or installed without an explicit
choice. A download must match the SHA-256 published in the update feed; a mismatch deletes the
partial file and installs nothing. Settings, recognized files and the license live outside the
program folder, so replacing the program never removes them.

When the network is unavailable the error is reported to the user and the application keeps
working offline.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from packaging.version import InvalidVersion, Version

from .cancellation import CancellationToken
from ..i18n import tr

Opener = Callable[[str, dict[str, str], float], tuple[int, bytes]]
_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")


class UpdateError(Exception):
    """An update could not be checked or downloaded. The message is safe to show."""


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    notes: str
    download_url: str
    sha256: str = ""
    size: int = 0
    page_url: str = ""

    @property
    def can_verify(self) -> bool:
        return bool(_SHA256.match(self.sha256 or ""))


def parse_version(text: str) -> tuple[int, ...]:
    """Return the numeric release components without the prerelease suffix."""
    try:
        return Version(str(text)).release[:4]
    except InvalidVersion:
        return (0,)


def is_newer(candidate: str, current: str) -> bool:
    try:
        return Version(candidate) > Version(current)
    except InvalidVersion:
        return False


def _require_https(url: str) -> str:
    parsed = urllib.parse.urlparse(str(url))
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise UpdateError(tr("The update address must use HTTPS. TextBridge will not download an update "
                             "over an unsecured connection."))
    return str(url)


def _default_opener(url: str, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as error:
        return int(error.code), error.read() if error.fp else b""
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise UpdateError(tr("TextBridge could not reach the update service. You can keep using the "
                             "installed version offline.")) from error


def current_version() -> str:
    from .. import __version__

    return __version__


def check_for_update(feed_url: Optional[str] = None, version: Optional[str] = None,
                     opener: Optional[Opener] = None, timeout: float = 20.0) -> Optional[UpdateInfo]:
    """Returns information about a newer version, or None when this copy is current."""
    url = _require_https(feed_url or "https://api.github.com/repos/ihrammal/textbridge/releases")
    status, body = (opener or _default_opener)(url, {"Accept": "application/vnd.github+json",
                                                     "User-Agent": "TextBridge"}, timeout)
    if status == 404:
        raise UpdateError(tr("The update service did not find a published release."))
    if status != 200:
        raise UpdateError(tr("The update service returned HTTP {0}. Try again later.", status))
    try:
        data = json.loads(body.decode("utf-8-sig", errors="replace"))
    except ValueError as error:
        raise UpdateError(tr("The update service returned an unreadable answer.")) from error
    if isinstance(data, list):
        if "/releases" not in urllib.parse.urlparse(url).path.rstrip("/"):
            raise UpdateError(tr("The update service returned an unexpected answer."))
        candidates = []
        for release in data:
            if isinstance(release, dict) and not release.get("draft"):
                candidate = _parse_release(release)
                if candidate is not None:
                    candidates.append(candidate)
        if not candidates:
            return None
        try:
            info = max(candidates, key=lambda item: Version(item.version))
        except InvalidVersion:
            raise UpdateError(tr("The update service returned an unexpected answer."))
    elif isinstance(data, dict):
        info = _parse_release(data)
    else:
        raise UpdateError(tr("The update service returned an unexpected answer."))
    if info is None:
        return None
    if not is_newer(info.version, version or current_version()):
        return None
    return info


def _parse_release(data: dict) -> Optional[UpdateInfo]:
    """Accepts a GitHub latest-release answer and a simple project feed."""
    if "version" in data and "download_url" in data:  # simple feed
        version = str(data.get("version", "")).strip()
        if not version:
            return None
        sha = str(data.get("sha256", "")).strip().lower()
        return UpdateInfo(version, str(data.get("notes", "")), _require_https(str(data["download_url"])),
                          sha if _SHA256.match(sha) else "", int(data.get("size", 0) or 0),
                          str(data.get("page_url", "")))
    tag = str(data.get("tag_name") or data.get("name") or "").strip()
    if not tag:
        return None
    version = tag.lstrip("vV")
    notes = str(data.get("body") or "")
    page = str(data.get("html_url") or "")
    assets = data.get("assets") if isinstance(data.get("assets"), list) else []
    preferred = None
    fallback = None
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "").lower()
        url = str(asset.get("browser_download_url") or "")
        if not url:
            continue
        digest = str(asset.get("digest") or "")
        if not digest:
            digest = str(asset.get("sha256") or "")
        digest = digest.lower().replace("sha256:", "").strip()
        size = int(asset.get("size") or 0)
        candidate = UpdateInfo(version, notes, _require_https(url),
                               digest if _SHA256.match(digest) else "", size, page)
        if name.endswith((".exe", ".msi")) and "textbridge" in name:
            preferred = preferred or candidate
        elif name.endswith((".exe", ".msi", ".zip")):
            fallback = fallback or candidate
    info = preferred or fallback
    if info is not None:
        return info
    return None


def verify_sha256(path: Path, expected: str) -> bool:
    expected = (expected or "").lower().strip()
    if not _SHA256.match(expected):
        return False
    digest = hashlib.sha256()
    try:
        with Path(path).open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 256), b""):
                digest.update(chunk)
    except OSError:
        return False
    return digest.hexdigest() == expected


def download_update(info: UpdateInfo, destination: Path,
                    opener: Optional[Opener] = None,
                    token: Optional[CancellationToken] = None,
                    timeout: float = 300.0) -> Path:
    """Downloads and verifies an update. Nothing is kept when verification fails."""
    if not info.can_verify:
        raise UpdateError(tr("This update does not publish a SHA-256 fingerprint, so TextBridge cannot "
                             "verify it. The update was not downloaded."))
    url = _require_https(info.download_url)
    destination = Path(destination)
    expected = info.sha256.lower()
    if token is not None:
        token.raise_if_cancelled()

    if opener is not None:
        status, body = opener(url, {"User-Agent": "TextBridge"}, timeout)
        if token is not None:
            token.raise_if_cancelled()
        if status != 200:
            raise UpdateError(tr("The update download returned HTTP {0}. Nothing was installed.", status))
        if not body:
            raise UpdateError(tr("The downloaded update was empty. Nothing was installed."))
        if hashlib.sha256(body).hexdigest() != expected:
            raise UpdateError(tr("The downloaded update did not match its published SHA-256 fingerprint. "
                                 "It was discarded and nothing was installed."))
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(destination.suffix + ".part")
        try:
            temporary.write_bytes(body)
            os.replace(temporary, destination)
        except OSError as error:
            try:
                temporary.unlink()
            except OSError:
                pass
            raise UpdateError(tr("The update could not be saved. Check that the folder is writable.")) from error
        return destination

    # Stream directly to disk so large installers do not have to fit in RAM.
    request = urllib.request.Request(url, headers={"User-Agent": "TextBridge"}, method="GET")
    temporary = destination.with_suffix(destination.suffix + ".part")
    digest = hashlib.sha256()
    total = 0
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(request, timeout=timeout) as response, temporary.open("wb") as stream:
            if int(response.status) != 200:
                raise UpdateError(tr("The update download returned HTTP {0}. Nothing was installed.",
                                     int(response.status)))
            while chunk := response.read(1024 * 1024):
                if token is not None:
                    token.raise_if_cancelled()
                digest.update(chunk)
                stream.write(chunk)
                total += len(chunk)
    except urllib.error.HTTPError as error:
        temporary.unlink(missing_ok=True)
        raise UpdateError(tr("The update download returned HTTP {0}. Nothing was installed.",
                             int(error.code))) from error
    except (urllib.error.URLError, TimeoutError) as error:
        temporary.unlink(missing_ok=True)
        raise UpdateError(tr("TextBridge could not reach the update service. You can keep using the "
                             "installed version offline.")) from error
    except OSError as error:
        temporary.unlink(missing_ok=True)
        raise UpdateError(tr("The update could not be saved. Check that the folder is writable.")) from error
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise

    if total == 0:
        temporary.unlink(missing_ok=True)
        raise UpdateError(tr("The downloaded update was empty. Nothing was installed."))
    if digest.hexdigest() != expected:
        temporary.unlink(missing_ok=True)
        raise UpdateError(tr("The downloaded update did not match its published SHA-256 fingerprint. "
                             "It was discarded and nothing was installed."))
    try:
        os.replace(temporary, destination)
    except OSError as error:
        temporary.unlink(missing_ok=True)
        raise UpdateError(tr("The update could not be saved. Check that the folder is writable.")) from error
    return destination


def launch_installer(
    path: Path,
    *,
    silent: bool = False,
    relaunch: bool = False,
    log_path: Optional[Path] = None,
) -> None:
    """Runs the verified installer after the user explicitly chose to install it."""
    path = Path(path)
    if not path.is_file():
        raise UpdateError(tr("The downloaded installer is no longer on this computer."))
    try:
        if not silent:
            os.startfile(str(path))  # type: ignore[attr-defined]
            return
        args = [
            str(path),
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/CLOSEAPPLICATIONS",
        ]
        if log_path is not None:
            log_path = Path(log_path)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            args.append(f"/LOG={log_path}")
        if relaunch:
            args.append("/RELAUNCH=1")
        creationflags = 0
        if os.name == "nt":
            creationflags = (
                getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            )
        subprocess.Popen(args, cwd=str(path.parent), close_fds=True, creationflags=creationflags)
    except OSError as error:
        raise UpdateError(tr("The installer could not be started. Open it from the downloads folder instead.")) from error
