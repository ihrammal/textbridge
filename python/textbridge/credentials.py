"""Windows Credential Manager storage for AI provider keys.

Keys are stored per Windows user with CredWriteW and never written to settings.json, logs,
diagnostics or exported documents. On a system without the Windows credential store the functions
report that secure storage is unavailable instead of writing a key to a plain file.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path
from typing import Any, Optional
from .i18n import tr

_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_PREFIX = "TextBridge/"
_ERROR_NOT_FOUND = 1168

# Old folders, in the order the published version used them. Each may hold credentials\<provider>.bin.
LEGACY_CREDENTIAL_FOLDERS = ("TextBridge", "Clear Read", "Accessible OCR Studio")
CREDENTIAL_MIGRATION_SETTING = "LegacyCredentialsMigrated"


class CredentialError(Exception):
    """A key could not be stored or read securely."""


class _FileTime(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class _CredentialAttributeW(ctypes.Structure):
    _fields_ = [("Keyword", wintypes.LPWSTR), ("Flags", wintypes.DWORD),
                ("ValueSize", wintypes.DWORD), ("Value", ctypes.POINTER(ctypes.c_byte))]


class _CredentialW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", _FileTime),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.POINTER(_CredentialAttributeW)),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


def available() -> bool:
    return os.name == "nt" and _advapi() is not None


def _advapi():
    if os.name != "nt":
        return None
    try:
        api = ctypes.windll.advapi32
    except (AttributeError, OSError):
        return None
    if not getattr(api, "_textbridge_ready", False):
        api.CredWriteW.argtypes = [ctypes.POINTER(_CredentialW), wintypes.DWORD]
        api.CredWriteW.restype = wintypes.BOOL
        api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  ctypes.POINTER(ctypes.POINTER(_CredentialW))]
        api.CredReadW.restype = wintypes.BOOL
        api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        api.CredDeleteW.restype = wintypes.BOOL
        api.CredFree.argtypes = [ctypes.c_void_p]
        api.CredFree.restype = None
        api._textbridge_ready = True
    return api


def _target(provider: str) -> str:
    clean = "".join(character for character in str(provider) if character.isalnum() or character in "-_.")[:60]
    if not clean:
        raise CredentialError(tr("Choose a provider before saving a key."))
    return _PREFIX + clean


def set_secret(provider: str, secret: str) -> None:
    api = _advapi()
    if api is None:
        raise CredentialError(tr("Secure key storage is available only on Windows."))
    if not str(secret):
        raise CredentialError(tr("The key is empty."))
    target = _target(provider)
    blob = str(secret).encode("utf-16-le")
    buffer = (ctypes.c_byte * len(blob)).from_buffer_copy(blob)
    credential = _CredentialW()
    credential.Flags = 0
    credential.Type = _CRED_TYPE_GENERIC
    credential.TargetName = target
    credential.Comment = "TextBridge AI provider key"
    credential.CredentialBlobSize = len(blob)
    credential.CredentialBlob = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))
    credential.Persist = _CRED_PERSIST_LOCAL_MACHINE
    credential.AttributeCount = 0
    credential.Attributes = ctypes.POINTER(_CredentialAttributeW)()
    credential.TargetAlias = None
    credential.UserName = "TextBridge"
    if not api.CredWriteW(ctypes.byref(credential), 0):
        raise CredentialError(tr("Windows could not save the key in Credential Manager."))


def get_secret(provider: str) -> Optional[str]:
    api = _advapi()
    if api is None:
        raise CredentialError(tr("Secure key storage is available only on Windows."))
    pointer = ctypes.POINTER(_CredentialW)()
    target = _target(provider)
    if not api.CredReadW(target, _CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
        code = ctypes.GetLastError()
        if code == _ERROR_NOT_FOUND:
            return None
        raise CredentialError(tr("Windows could not read the saved key from Credential Manager."))
    try:
        credential = pointer.contents
        size = int(credential.CredentialBlobSize)
        if size <= 0 or not credential.CredentialBlob:
            return ""
        data = ctypes.string_at(credential.CredentialBlob, size)
        return data.decode("utf-16-le", errors="replace")
    finally:
        api.CredFree(pointer)


def delete_secret(provider: str) -> bool:
    api = _advapi()
    if api is None:
        raise CredentialError(tr("Secure key storage is available only on Windows."))
    target = _target(provider)
    if api.CredDeleteW(target, _CRED_TYPE_GENERIC, 0):
        return True
    code = ctypes.GetLastError()
    if code == _ERROR_NOT_FOUND:
        return False
    raise CredentialError(tr("Windows could not remove the saved key from Credential Manager."))


# --------------------------------------------------------- one-time legacy key import

class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]


def _dpapi_unprotect(data: bytes) -> Optional[bytes]:
    """Decrypt a DPAPI blob made by the current Windows user, without a UI prompt."""
    if os.name != "nt" or not data:
        return None
    try:
        crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.POINTER(_DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob)]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        source = ctypes.create_string_buffer(data, len(data))
        blob_in = _DataBlob(len(data), ctypes.cast(source, ctypes.c_void_p))
        blob_out = _DataBlob()
        # 1 = CRYPTPROTECT_UI_FORBIDDEN; the legacy C# writer used the current-user scope and no
        # optional entropy, so no entropy blob is passed here.
        if not crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 1,
                                          ctypes.byref(blob_out)):
            return None
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            kernel32.LocalFree(blob_out.pbData)
    except (AttributeError, OSError, ValueError):
        return None


def _decode_secret(data: bytes) -> str:
    """Turn the decrypted bytes back into the key text, rejecting unreadable data."""
    if not data:
        return ""
    for encoding in ("utf-8-sig", "utf-16-le"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        text = text.strip("\x00").strip()
        if text and "\x00" not in text:
            return text
    return ""


def migrate_legacy_keys(settings: Any = None, root: Optional[Path] = None) -> list[str]:
    """Copy legacy DPAPI-protected keys into Credential Manager once.

    Old versions kept one protected file per provider in
    ``%APPDATA%\\<app>\\credentials\\<provider>.bin``. Those files are read but never changed or
    deleted. A key that is already in Credential Manager always wins. The operation is marked in
    settings only after at least one legacy file is found, so a legacy folder that appears later is
    still picked up on a future start.
    """
    try:
        if settings is not None and settings.get(CREDENTIAL_MIGRATION_SETTING):
            return []
    except (AttributeError, OSError):
        return []
    if root is None:
        from .paths import app_data_dir
        root = app_data_dir().parent
    root = Path(root)
    candidates: list[Path] = []
    for app_name in LEGACY_CREDENTIAL_FOLDERS:
        folder = root / app_name / "credentials"
        try:
            candidates.extend(sorted(path for path in folder.glob("*.bin") if path.is_file()))
        except OSError:
            continue
    imported: list[str] = []
    found = False
    for path in candidates:
        found = True
        provider = path.stem.strip()
        if not provider:
            continue
        try:
            secret = _decode_secret(_dpapi_unprotect(path.read_bytes()) or b"")
        except OSError:
            continue
        if not secret:
            continue
        try:
            if get_secret(provider) is not None:
                continue
            set_secret(provider, secret)
            imported.append(provider)
        except CredentialError:
            continue
    if found and settings is not None:
        try:
            settings.set(CREDENTIAL_MIGRATION_SETTING, True)
            settings.save()
        except (AttributeError, OSError):
            pass
    return imported
