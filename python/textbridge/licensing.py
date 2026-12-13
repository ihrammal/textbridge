"""TextBridge licensing: editions, the opt-in Pro trial, signed license keys and the machine id.

This module holds only the public key. It can check license keys but can never make one.
The developer tool tools/licensing.py makes keys, using the private key that stays on the
developer's own computer.

How it fits together
  Edition         Free, Trial or Pro at one moment
  LicenseService  decides the edition: a valid license first, then the trial, otherwise free
  TrialService    the opt-in 14 day trial, kept in two signed places
  verify_key()    checks one license key
  require_pro()   the only guard for a new Pro feature; refreshes and verifies every time
  pro_feature()   wraps a Pro feature with the same guard

License keys use a signed, canonical, versioned JSON payload. New keys use schema 2 and the
product identifier TEXT_BRIDGE. Keys issued by the retired C# build (schema 1, product TextBridge)
are still accepted, so existing customers keep their licenses. Trial records written by earlier
builds are still accepted and keep counting down.

Honest limit: TextBridge is open source. Someone who edits this code can remove any check.
Signatures and signed local trial records stop casual edits, copying between computers and forged
keys; they are not a vault. Fully offline enforcement cannot prove that a trial was never reset.
"""

from __future__ import annotations

import base64
import ctypes
import datetime as dt
import functools
import hashlib
import hmac
import json
import math
import os
import re
import threading
from ctypes import wintypes
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Optional, Protocol

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

try:  # The program is for Windows; the import guard only keeps the key tool usable elsewhere.
    import winreg
except ImportError:  # pragma: no cover
    winreg = None  # type: ignore[assignment]

PRODUCT_NAME = "TextBridge"          # the display name of the product
PRODUCT_ID = "TEXT_BRIDGE"           # the signed product identifier in schema 2 keys
LEGACY_PRODUCT_IDS = frozenset({"textbridge"})  # schema 1 keys issued by the retired C# build
PRO_EDITION = "pro"
TRIAL_DAYS = 14                      # the only place the trial length is decided
SUPPORT_EMAIL = "iman.rammal@gmail.com"
# Phone and WhatsApp number shown in the contact details. Leave empty to hide it.
SUPPORT_PHONE = ""

# License formats. Schema 2 is canonical; schema 1 is accepted for existing customers.
FORMAT_VERSION_LEGACY = 1
FORMAT_VERSION = 2
SCHEMA_VERSION = 2
_SIGNATURE_SIZE = 64
_SIGNATURE_PREFIX = b"TextBridgeLicense1\x00"     # schema 1
_SIGNATURE_PREFIX_V2 = b"TextBridgeLicense2\x00"  # schema 2
_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_MACHINE_SALT = "TextBridge.MachineId.v1"
_LICENSE_ENTROPY = b"TextBridge.License.v1"
MAX_PAYLOAD_BYTES = 4096
_MAX_NAME_LENGTH = 200
_MAX_EMAIL_LENGTH = 254
_MAX_MACHINE_LENGTH = 64
_ALLOWED_PAYLOAD_FIELDS = frozenset({"v", "p", "d", "n", "e", "i", "x", "m"})

# Trial record signing. A domain separator keeps this HMAC independent of other hashes.
_TRIAL_HMAC_DOMAIN = "TextBridge.Trial.v1|"
# Backwards jumps larger than this are treated as a clock rollback. Smaller corrections
# (NTP, daylight saving, a manual time fix) are tolerated, so time zones and DST never
# produce a false rollback: all comparisons happen in UTC.
_CLOCK_TOLERANCE = dt.timedelta(hours=24)
_SNAPSHOT_SECONDS = 60

# The trial record mirrored in the registry. (The 2.0.0 Alpha 1 test build used
# Software\TextBridge Alpha; trial records are deliberately not carried over.)
TRIAL_REGISTRY_KEY = r"Software\TextBridge"


# ------------------------------------------------------------------ Pro feature IDs

@dataclass(frozen=True)
class ProFeature:
    """One genuinely new capability of the Pro edition.

    Feature ids are stable strings, so a menu item, CLI command or batch worker asks the same
    question as the dialog. An id that is not registered here cannot be checked, so a typo cannot
    quietly unlock a feature.
    """
    id: str
    label: str


# Batch OCR and batch export were Free in the published 1.1.0.1 edition, so they stay Free.
# Only genuinely new capabilities belong here. Keep this list in step with docs/LICENSING.md.
PRO_FEATURES: dict[str, ProFeature] = {
    feature.id: feature
    for feature in (
        ProFeature("ai_image_descriptions", "AI image descriptions"),
        ProFeature("intelligent_multilingual_ocr", "Intelligent multilingual OCR"),
        ProFeature("region_ocr", "Recognize a selected page region"),
        ProFeature("document_structure", "Document structure and outline"),
        ProFeature("advanced_tables", "Advanced table extraction"),
        ProFeature("accessible_exports", "Accessible EPUB and semantic exports"),
        ProFeature("pdf_verification", "Searchable PDF verification report"),
        ProFeature("professional_proofreading", "Professional proofreading"),
        ProFeature("translation", "Document translation"),
        ProFeature("advanced_batch", "Advanced batch queue and profiles"),
        ProFeature("folder_monitoring", "Watched-folder automation"),
        ProFeature("command_line_automation", "Command-line automation"),
        ProFeature("large_documents", "Large-document workspace and disk checks"),
    )
}


def pro_feature_object(feature_id: str) -> ProFeature:
    """Looks up a registered Pro feature. Raises ValueError for an unknown id."""
    feature = PRO_FEATURES.get(feature_id)
    if feature is None:
        raise ValueError(f"Unknown Pro feature id: {feature_id!r}")
    return feature


# ------------------------------------------------------------------ key text

def encode_base32(data: bytes) -> str:
    """Crockford Base32 without padding: digits and capital letters, no I, L, O or U."""
    buffer = bits = 0
    out = []
    for value in data:
        buffer = (buffer << 8) | value
        bits += 8
        while bits >= 5:
            out.append(_ALPHABET[(buffer >> (bits - 5)) & 31])
            bits -= 5
        buffer &= (1 << bits) - 1
    if bits:
        out.append(_ALPHABET[(buffer << (5 - bits)) & 31])
    return "".join(out)


def decode_base32(text: str) -> Optional[bytes]:
    """Returns None for a character outside the alphabet or for non-zero padding bits."""
    buffer = bits = 0
    out = bytearray()
    for letter in text:
        value = _ALPHABET.find(letter)
        if value < 0:
            return None
        buffer = (buffer << 5) | value
        bits += 5
        if bits >= 8:
            out.append((buffer >> (bits - 8)) & 255)
            bits -= 8
        buffer &= (1 << bits) - 1
    return bytes(out) if buffer == 0 else None


def group(text: str, size: int = 5) -> str:
    """Splits text into groups of five characters joined by hyphens."""
    return "-".join(text[i:i + size] for i in range(0, len(text), size))


# A key is groups of up to five letters and digits joined by hyphens; an email client may wrap
# it before or after a hyphen. At least ten groups, so ordinary hyphenated words are never taken for a key.
_KEY_RUN = re.compile(r"[0-9A-Za-z]{1,5}(?:(?:[ \t]*\r?\n[ \t]*)?-[ \t]*(?:\r?\n[ \t]*)?[0-9A-Za-z]{1,5}){9,}")
_KEY_SEPARATORS = "-_‐‑–—"


def extract_key(text: str) -> str:
    """The license key inside pasted text, so a whole pasted email still works.

    Text that holds only key characters (any case, spaces, line breaks) is returned unchanged.
    Otherwise the longest hyphen-joined run of key groups is taken.
    """
    text = (text or "").strip()
    if all((letter.isascii() and letter.isalnum()) or letter.isspace() or letter in _KEY_SEPARATORS
           for letter in text):
        return text
    runs = _KEY_RUN.findall(text)
    return max(runs, key=len) if runs else text


def normalize(typed: str) -> str:
    """Ignores spaces, line breaks, hyphens and case; reads the look-alike O, I and L as 0, 1 and 1."""
    clean = []
    for letter in typed:
        if letter.isspace() or letter in "-_‐‑–—":
            continue
        letter = letter.upper()
        clean.append({"O": "0", "I": "1", "L": "1"}.get(letter, letter))
    return "".join(clean)


# ------------------------------------------------------------------ checking a key

class LicenseStatus(str, Enum):
    VALID = "Valid"
    NO_PUBLIC_KEY = "NoPublicKey"
    BAD_FORMAT = "BadFormat"
    UNSUPPORTED_VERSION = "UnsupportedVersion"
    BAD_SIGNATURE = "BadSignature"
    WRONG_PRODUCT = "WrongProduct"
    WRONG_EDITION = "WrongEdition"
    EXPIRED = "Expired"
    WRONG_MACHINE = "WrongMachine"


@dataclass(frozen=True)
class LicenseInfo:
    """The customer details carried inside a signed license key.

    `name` is the only always-present customer claim: it identifies the licensee in the About
    window. `email` is optional so a key can be issued without keeping contact details.
    `schema` records which payload format produced this record (1 or 2).
    """
    name: str
    email: str
    product: str
    edition: str
    issued: dt.date
    expires: Optional[dt.date]
    machine_id: Optional[str]
    schema: int = FORMAT_VERSION_LEGACY


@dataclass(frozen=True)
class LicenseResult:
    status: LicenseStatus
    info: Optional[LicenseInfo] = None

    @property
    def is_valid(self) -> bool:
        return self.status is LicenseStatus.VALID


def canonical_payload(fields: dict) -> bytes:
    """The stable serialized form of a schema 2 payload: sorted keys, no whitespace, UTF-8.

    Both the issuing tool and the verifier build payloads through this function, so the signed
    bytes do not depend on the order the fields were added.
    """
    return json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def verify_key(key_text: str, public_key: Optional[Ed25519PublicKey], machine_id: str = "",
               today: Optional[dt.date] = None) -> LicenseResult:
    """Checks the signature, product, edition, expiry date and machine id of one license key.

    Key layout before text encoding: 1 byte format version (1 or 2), 2 bytes payload length
    (big endian), the payload (compact UTF-8 JSON), then a 64 byte Ed25519 signature over a
    version-specific prefix plus the payload. A key without a machine id works on any computer.

    Schema 2 keys must also be exactly the canonical serialization, so two issuers cannot sign
    different byte sequences for the same claims.
    """
    if public_key is None:
        return LicenseResult(LicenseStatus.NO_PUBLIC_KEY)
    today = today or dt.datetime.now(dt.timezone.utc).date()
    raw = decode_base32(normalize(extract_key(key_text or "")))
    if raw is None or len(raw) < 3 + _SIGNATURE_SIZE:
        return LicenseResult(LicenseStatus.BAD_FORMAT)
    version = raw[0]
    if version == FORMAT_VERSION:
        prefix = _SIGNATURE_PREFIX_V2
    elif version == FORMAT_VERSION_LEGACY:
        prefix = _SIGNATURE_PREFIX
    elif version > FORMAT_VERSION:
        return LicenseResult(LicenseStatus.UNSUPPORTED_VERSION)
    else:
        return LicenseResult(LicenseStatus.BAD_FORMAT)
    length = int.from_bytes(raw[1:3], "big")
    if length > MAX_PAYLOAD_BYTES or len(raw) != 3 + length + _SIGNATURE_SIZE:
        return LicenseResult(LicenseStatus.BAD_FORMAT)
    body, signature = raw[3:3 + length], raw[3 + length:]
    # Check the signature before reading any field, so changed data is never trusted.
    try:
        public_key.verify(signature, prefix + body)
    except InvalidSignature:
        return LicenseResult(LicenseStatus.BAD_SIGNATURE)
    info = _read_payload(body, version)
    if info is None:
        return LicenseResult(LicenseStatus.BAD_FORMAT)
    product_ok = (info.product == PRODUCT_ID if version == FORMAT_VERSION
                  else info.product.lower() == PRODUCT_NAME.lower())
    if not product_ok:
        return LicenseResult(LicenseStatus.WRONG_PRODUCT, info)
    if info.edition.lower() != PRO_EDITION:
        return LicenseResult(LicenseStatus.WRONG_EDITION, info)
    # The expiry date is the last day the key works.
    if info.expires is not None and today > info.expires:
        return LicenseResult(LicenseStatus.EXPIRED, info)
    if info.machine_id and normalize(info.machine_id) != normalize(machine_id):
        return LicenseResult(LicenseStatus.WRONG_MACHINE, info)
    return LicenseResult(LicenseStatus.VALID, info)


def _strict_object(body: bytes) -> Optional[dict]:
    """Parses a payload as a JSON object, refusing duplicate keys and unexpected types."""

    def reject_duplicates(pairs):
        seen = {}
        for key, value in pairs:
            if key in seen:
                raise ValueError("duplicate field")
            seen[key] = value
        return seen

    try:
        data = json.loads(body.decode("utf-8"), object_pairs_hook=reject_duplicates)
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _read_payload(body: bytes, version: int) -> Optional[LicenseInfo]:
    """Reads a signed payload. Returns None when it is not a safe, complete record."""
    data = _strict_object(body)
    if data is None or not set(data).issubset(_ALLOWED_PAYLOAD_FIELDS):
        return None
    if version == FORMAT_VERSION and data.get("v") != SCHEMA_VERSION:
        return None
    for field in ("n", "p", "d", "i"):
        if not isinstance(data.get(field), str):
            return None
    email = data.get("e")
    if email is None:
        email = ""  # the contact claim is optional, so PII is minimized
    if not isinstance(email, str) or len(email) > _MAX_EMAIL_LENGTH:
        return None
    if not data["n"].strip() or len(data["n"]) > _MAX_NAME_LENGTH:
        return None
    expires_text = data.get("x")
    if expires_text is not None and not isinstance(expires_text, str):
        return None
    machine = data.get("m")
    if machine is not None and not isinstance(machine, str):
        return None
    if machine and len(machine) > _MAX_MACHINE_LENGTH:
        return None
    try:
        issued = dt.date.fromisoformat(data["i"])
        expires = dt.date.fromisoformat(expires_text) if expires_text else None
    except (ValueError, TypeError):
        return None
    if expires is not None and issued > expires:
        return None
    if version == FORMAT_VERSION:
        # The signed bytes must be the canonical form, otherwise the format is not stable.
        if canonical_payload(data) != body:
            return None
    return LicenseInfo(
        name=data["n"], email=email, product=data["p"], edition=data["d"],
        issued=issued, expires=expires,
        machine_id=machine if isinstance(machine, str) and machine else None,
        schema=version)


def load_public_key(path: Optional[Path] = None) -> Optional[Ed25519PublicKey]:
    """Reads the public key embedded in the program. Returns None while it still says NOT-SET."""
    path = path or Path(__file__).with_name("resources") / "license-public-key.txt"
    try:
        return public_key_from_text(path.read_text(encoding="utf-8"))
    except OSError:
        return None


def public_key_from_text(text: str) -> Optional[Ed25519PublicKey]:
    try:
        raw = base64.b64decode(text.strip(), validate=True)
        return Ed25519PublicKey.from_public_bytes(raw) if len(raw) == 32 else None
    except ValueError:
        return None


# ------------------------------------------------------------------ machine id

def compute_machine_id(machine_guid: str, manufacturer: str, product_name: str) -> str:
    """Hashes stable Windows values with a salt, so the id reveals nothing readable."""
    text = "|".join([_MACHINE_SALT, machine_guid.strip().lower(), manufacturer.strip(), product_name.strip()])
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    # 20 characters carry 100 bits, shown as four groups of five.
    return group(encode_base32(digest)[:20])


def _read_machine_value(sub_key: str, name: str) -> Optional[str]:
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, sub_key, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            value, _ = winreg.QueryValueEx(key, name)
            return value if isinstance(value, str) else None
    except OSError:
        return None


@functools.lru_cache(maxsize=1)
def current_machine_id() -> str:
    guid = _read_machine_value(r"SOFTWARE\Microsoft\Cryptography", "MachineGuid")
    if not guid or not guid.strip():
        # Without a Windows machine guid, the computer name is the best stable fallback.
        guid = "name:" + os.environ.get("COMPUTERNAME", "")
    manufacturer = _read_machine_value(r"HARDWARE\DESCRIPTION\System\BIOS", "SystemManufacturer") or ""
    product = _read_machine_value(r"HARDWARE\DESCRIPTION\System\BIOS", "SystemProductName") or ""
    return compute_machine_id(guid, manufacturer, product)


# ------------------------------------------------------------------ the trial

class TrialStore(Protocol):
    def read(self) -> Optional[str]: ...
    def write(self, value: str) -> bool: ...


class FileTrialStore:
    """Keeps the record in a hidden file in the user application data folder."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    def read(self) -> Optional[str]:
        try:
            return self._path.read_text(encoding="utf-8").strip() if self._path.exists() else None
        except OSError:
            return None

    def write(self, value: str) -> bool:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            if self._path.exists():
                _set_hidden(self._path, False)
            self._path.write_text(value, encoding="utf-8")
            _set_hidden(self._path, True)
            return True
        except OSError:
            return False


def _set_hidden(path: Path, hidden: bool) -> None:
    attributes = 0x2 if hidden else 0x80  # FILE_ATTRIBUTE_HIDDEN or FILE_ATTRIBUTE_NORMAL
    ctypes.windll.kernel32.SetFileAttributesW(str(path), attributes)


class RegistryTrialStore:
    """Keeps the record in the current user part of the Windows registry."""

    def __init__(self, sub_key: str, value_name: str) -> None:
        self._sub_key = sub_key
        self._value_name = value_name

    def read(self) -> Optional[str]:
        if winreg is None:
            return None
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self._sub_key) as key:
                value, _ = winreg.QueryValueEx(key, self._value_name)
                return value.strip() if isinstance(value, str) else None
        except OSError:
            return None

    def write(self, value: str) -> bool:
        if winreg is None:
            return False
        try:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, self._sub_key, 0, winreg.KEY_WRITE) as key:
                winreg.SetValueEx(key, self._value_name, 0, winreg.REG_SZ, value)
            return True
        except OSError:
            return False


class TrialStatus(Enum):
    NOT_STARTED = "NotStarted"        # no trial was started; opening the program does not start one
    ACTIVE = "Active"
    EXPIRED = "Expired"
    CLOCK_ROLLED_BACK = "ClockRolledBack"  # the clock is earlier than a date already seen
    TAMPERED = "Tampered"                  # the saved records were changed
    UNAVAILABLE = "Unavailable"            # the trial could not be recorded anywhere


@dataclass(frozen=True)
class TrialState:
    status: TrialStatus
    days_remaining: int = 0
    start: Optional[dt.datetime] = None

    @property
    def is_active(self) -> bool:
        return self.status is TrialStatus.ACTIVE


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _whole_seconds(value: dt.datetime) -> dt.datetime:
    return dt.datetime.fromtimestamp(int(value.timestamp()), dt.timezone.utc)


class TrialService:
    """Runs the opt-in Pro trial.

    The trial is never started by opening TextBridge, by upgrading an existing Free install or by
    using a Free feature. `start()` begins it when the user asks for it or confirms a clearly
    marked Pro capability. `evaluate()` only reads and repairs what was already saved.

    The start date and the last date the program was used are saved twice, in two different
    places, and each copy is HMAC-signed. Deleting one copy does not restart the trial, because
    the other copy restores it. Moving the clock back further than the tolerance is noticed
    because the last used date is ahead of the clock.

    This is tamper evidence, not a security guarantee: the check is entirely local.
    """

    def __init__(self, first: TrialStore, second: TrialStore, machine_id: str,
                 utc_now: Callable[[], dt.datetime] = _utc_now) -> None:
        self._first, self._second = first, second
        self._utc_now = utc_now
        # Tying the HMAC to this computer makes a record copied elsewhere fail.
        self._signing_key = hashlib.sha256((_TRIAL_HMAC_DOMAIN + machine_id).encode("utf-8")).digest()
        self.last_seen: Optional[dt.datetime] = None

    @property
    def has_record(self) -> bool:
        """True when a trial record exists in either hiding place."""
        return bool(self._first.read() or self._second.read())

    def start(self) -> TrialState:
        """Starts the trial on the user's request. Does nothing when a record already exists."""
        existing = self.evaluate()
        if existing.status is not TrialStatus.NOT_STARTED:
            return existing
        now = _whole_seconds(self._utc_now())
        if not self._save(now, now):
            return TrialState(TrialStatus.UNAVAILABLE)
        self.last_seen = now
        return self._describe(now, now)

    def evaluate(self) -> TrialState:
        now = _whole_seconds(self._utc_now())
        raw_first, raw_second = self._first.read(), self._second.read()
        one, two = self._parse(raw_first), self._parse(raw_second)

        if one is None and two is None:
            # Something was saved but no copy passes the HMAC check: it was edited.
            if raw_first or raw_second:
                return TrialState(TrialStatus.TAMPERED)
            # Nothing saved anywhere: no trial was started. Opening the program never starts one.
            return TrialState(TrialStatus.NOT_STARTED)

        records = [r for r in (one, two) if r is not None]
        # When the two copies differ, trust the earlier start and the later last used date.
        start = min(r[0] for r in records)
        last_seen = max(r[1] for r in records)
        rolled_back = now < last_seen - _CLOCK_TOLERANCE
        if not rolled_back and now > last_seen:
            last_seen = now
        self.last_seen = last_seen

        # Repair a missing or damaged copy, and keep the last used date current.
        if one != (start, last_seen) or two != (start, last_seen):
            self._save(start, last_seen)
        return TrialState(TrialStatus.CLOCK_ROLLED_BACK, 0, start) if rolled_back else self._describe(start, now)

    @staticmethod
    def _describe(start: dt.datetime, now: dt.datetime) -> TrialState:
        remaining = start + dt.timedelta(days=TRIAL_DAYS) - now
        if remaining <= dt.timedelta(0):
            return TrialState(TrialStatus.EXPIRED, 0, start)
        return TrialState(TrialStatus.ACTIVE, math.ceil(remaining.total_seconds() / 86400), start)

    def _save(self, start: dt.datetime, last_seen: dt.datetime) -> bool:
        text = self._encode(start, last_seen)
        saved_first = self._first.write(text)
        saved_second = self._second.write(text)
        return saved_first or saved_second

    def _encode(self, start: dt.datetime, last_seen: dt.datetime) -> str:
        body = f"1|{int(start.timestamp())}|{int(last_seen.timestamp())}"
        signature = hmac.new(self._signing_key, body.encode("utf-8"), hashlib.sha256).hexdigest().upper()
        # Base64 keeps the text from being readable at a glance.
        return base64.b64encode((body + "|" + signature).encode("utf-8")).decode("ascii")

    def _parse(self, stored: Optional[str]) -> Optional[tuple[dt.datetime, dt.datetime]]:
        if not stored or not stored.strip():
            return None
        try:
            parts = base64.b64decode(stored, validate=True).decode("utf-8").split("|")
            if len(parts) != 4 or parts[0] != "1":
                return None
            expected = hmac.new(self._signing_key, "|".join(parts[:3]).encode("utf-8"), hashlib.sha256).digest()
            if not hmac.compare_digest(expected, bytes.fromhex(parts[3])):
                return None
            return (dt.datetime.fromtimestamp(int(parts[1]), dt.timezone.utc),
                    dt.datetime.fromtimestamp(int(parts[2]), dt.timezone.utc))
        except (ValueError, UnicodeDecodeError, OverflowError, OSError):
            return None


# ------------------------------------------------------------------ the saved license

class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]


def _dpapi(function_name: str, data: bytes) -> Optional[bytes]:
    """Windows data protection for the current user (CryptProtectData / CryptUnprotectData)."""
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    function = getattr(crypt32, function_name)
    function.argtypes = [ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.POINTER(_DataBlob),
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob)]
    function.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    source = ctypes.create_string_buffer(data, len(data))
    entropy = ctypes.create_string_buffer(_LICENSE_ENTROPY, len(_LICENSE_ENTROPY))
    blob_in = _DataBlob(len(data), ctypes.cast(source, ctypes.c_void_p))
    blob_entropy = _DataBlob(len(_LICENSE_ENTROPY), ctypes.cast(entropy, ctypes.c_void_p))
    blob_out = _DataBlob()
    # 1 = CRYPTPROTECT_UI_FORBIDDEN: never show a prompt.
    if not function(ctypes.byref(blob_in), None, ctypes.byref(blob_entropy), None, None, 1, ctypes.byref(blob_out)):
        return None
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def app_data_folder() -> Path:
    """The TextBridge profile folder that holds license.dat and the trial cache."""
    from .paths import app_data_dir
    return app_data_dir()


class LicenseFileStore:
    """Keeps the activated license in the user application data folder.

    The file holds the signed key protected for the current Windows user. It never holds a
    "pro is on" flag: the key is verified again every time, so editing the file cannot switch
    features on.
    """

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = Path(path) if path else app_data_folder() / "license.dat"

    def load(self) -> Optional[str]:
        try:
            if not self._path.exists():
                return None
            plain = _dpapi("CryptUnprotectData", self._path.read_bytes())
            return plain.decode("utf-8") if plain is not None else None
        except (OSError, UnicodeDecodeError):
            return None

    def save(self, key_text: str) -> bool:
        try:
            protected = _dpapi("CryptProtectData", key_text.encode("utf-8"))
            if protected is None:
                return False
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_bytes(protected)
            return True
        except OSError:
            return False

    def delete(self) -> None:
        try:
            self._path.unlink(missing_ok=True)
        except OSError:
            pass


# ------------------------------------------------------------------ the edition

class Edition(Enum):
    FREE = "Free"
    TRIAL = "Trial"
    PRO = "Pro"


@dataclass(frozen=True)
class LicenseSnapshot:
    """What the program knows about the edition at one moment."""
    edition: Edition
    trial: TrialState
    saved: Optional[LicenseResult]

    @property
    def is_pro(self) -> bool:
        return self.edition is not Edition.FREE


class LicenseService:
    """Decides which edition is active: a valid license first, then the trial, otherwise free."""

    def __init__(self, trial: TrialService, store: LicenseFileStore, public_key: Optional[Ed25519PublicKey],
                 machine_id: str, utc_now: Callable[[], dt.datetime] = _utc_now) -> None:
        self._trial, self._store, self._public_key = trial, store, public_key
        self.machine_id = machine_id
        self._utc_now = utc_now
        self._lock = threading.RLock()
        self._snapshot: Optional[LicenseSnapshot] = None
        self._snapshot_time = self._utc_now()

    @property
    def snapshot(self) -> LicenseSnapshot:
        with self._lock:
            age = self._utc_now() - self._snapshot_time
            if self._snapshot is None or age > dt.timedelta(seconds=_SNAPSHOT_SECONDS) or age < dt.timedelta(0):
                self.refresh()
            assert self._snapshot is not None
            return self._snapshot

    def _effective_today(self) -> dt.date:
        # Use the later of the clock and the last date seen, so winding the clock back cannot
        # make an expired key work again.
        now = self._utc_now()
        if self._trial.last_seen and self._trial.last_seen > now:
            now = self._trial.last_seen
        return now.date()

    def refresh(self) -> LicenseSnapshot:
        """Checks the trial and the saved license again right now."""
        with self._lock:
            trial = self._trial.evaluate()
            saved_key = self._store.load()
            result = verify_key(saved_key, self._public_key, self.machine_id, self._effective_today()) if saved_key else None
            if result is not None and result.is_valid:
                edition = Edition.PRO
            else:
                edition = Edition.TRIAL if trial.is_active else Edition.FREE
            self._snapshot_time = self._utc_now()
            self._snapshot = LicenseSnapshot(edition, trial, result)
            return self._snapshot

    def start_trial(self) -> TrialState:
        """Starts the Pro trial on the user's explicit request.

        Returns the resulting state; the edition is Free again if the records could not be saved.
        """
        with self._lock:
            state = self._trial.start()
            self.refresh()
            return state

    @property
    def trial_state(self) -> TrialState:
        """The saved trial state, without changing it."""
        return self._trial.evaluate()

    def check_feature(self, feature_id: str) -> bool:
        """Whether a privileged action may run: re-reads and re-verifies every time.

        This is the single entitlement check used by CLI commands, batch workers and menu paths.
        It never returns True because a snapshot was cached earlier.
        """
        pro_feature_object(feature_id)
        return self.refresh().is_pro

    def activate(self, key_text: str) -> LicenseResult:
        """Checks a typed key and, when it is good, saves it for this Windows user."""
        result = verify_key(key_text, self._public_key, self.machine_id, self._effective_today())
        if not result.is_valid:
            return result
        # A key that cannot be saved would vanish at the next start, so report it.
        if not self._store.save(group(normalize(extract_key(key_text)))):
            return LicenseResult(LicenseStatus.BAD_FORMAT)
        self.refresh()
        return result

    def deactivate(self) -> None:
        self._store.delete()
        self.refresh()

    @property
    def has_saved_license(self) -> bool:
        return self._store.load() is not None


_service: Optional[LicenseService] = None


def migrate_alpha_license(folder: Optional[Path] = None) -> bool:
    """Copy the 2.0.0 Alpha 1 saved key into the TextBridge folder once.

    Only when TextBridge has no saved key of its own. The file is DPAPI-protected for the same
    Windows user, so it is copied unchanged; the Alpha folder itself is left alone.
    """
    from .paths import ALPHA_PROFILE_FOLDER_NAME
    folder = Path(folder) if folder else app_data_folder()
    target = folder / "license.dat"
    source = folder.parent / ALPHA_PROFILE_FOLDER_NAME / "license.dat"
    try:
        if target.exists() or not source.is_file():
            return False
        folder.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        return True
    except OSError:
        return False


def default_service() -> LicenseService:
    """The shared service, built on first use with the real storage places."""
    global _service
    if _service is None:
        machine = current_machine_id()
        folder = app_data_folder()
        migrate_alpha_license(folder)
        trial = TrialService(FileTrialStore(folder / "cache" / "state.cache"),
                             RegistryTrialStore(TRIAL_REGISTRY_KEY, "Cache"), machine)
        _service = LicenseService(trial, LicenseFileStore(), load_public_key(), machine)
    return _service


def use_service(service: Optional[LicenseService]) -> None:
    """Replaces the shared service. Used by tests."""
    global _service
    _service = service


def is_pro() -> bool:
    """Cached edition test for display. Privileged actions must use require_pro()."""
    return default_service().snapshot.is_pro


# ------------------------------------------------------------------ wrapping Pro features

# The window layer installs a function that shows the accessible "this is a Pro feature" message.
# It receives the feature label and returns True when the user activated a license.
_locked_message: Optional[Callable[[str], bool]] = None


def set_locked_message_handler(handler: Optional[Callable[[str], bool]]) -> None:
    global _locked_message
    _locked_message = handler


def require_pro(feature_id: str) -> bool:
    """True when the feature may run. Otherwise shows the message and returns False.

    The saved license and the trial are re-verified on every call, so a removed, expired or
    wrong-device license cannot keep a privileged action running from a stale cache. The
    feature id must be registered in PRO_FEATURES; anything else raises ValueError instead of
    silently unlocking.
    """
    feature = pro_feature_object(feature_id)
    service = default_service()
    if service.refresh().is_pro:
        return True
    if _locked_message is not None:
        _locked_message(feature.label)
        service.refresh()  # the user may have just activated a key
    return service.snapshot.is_pro


def pro_feature(feature_id: str) -> Callable:
    """Decorator: the wrapped function runs only for a licensed or trial user.

    Without a license it shows the message and returns None. Pass a registered feature id such
    as "batch_ocr", never a display name.
    """
    pro_feature_object(feature_id)  # fail at import time, not when the user clicks the command

    def decorate(function: Callable) -> Callable:
        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            return function(*args, **kwargs) if require_pro(feature_id) else None
        return wrapper
    return decorate
