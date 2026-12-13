"""Settings, kept in %APPDATA%\\TextBridge\\settings.json.

The key names match the C# version, so both versions can share the file. Keys this version does
not know about are kept when the file is saved, so the other version's settings are never lost.
Use the Python names (ocr_languages) in code; get() and set() take the file names (OcrLanguages).

On the first run that finds them, settings from the earlier Clear Read and Accessible OCR Studio
folders are merged in. Only keys that are missing from the shared file are added; nothing in the
current file is overwritten. The legacy files are left untouched.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from .paths import app_data_dir

# First-run migration sources, in the order the published version used them. The Alpha reads the
# published TextBridge folder (and the two older folders) once, adding only keys it lacks. Those
# files are never changed or deleted, so the published application keeps working unchanged.
LEGACY_APP_FOLDERS = ("TextBridge", "TextBridge Alpha", "Clear Read", "Accessible OCR Studio")
_MIGRATION_MARKER = "LegacySettingsMigrated"

# (python name, file name, default). The order is the order in the file.
_FIELDS: list[tuple[str, str, Any]] = [
    ("github_repository_url", "GitHubRepositoryUrl", "https://github.com/ihrammal/textbridge"),
    ("interface_language", "InterfaceLanguage", "auto"),
    ("message_language", "MessageLanguage", "auto"),
    ("play_startup_sound", "PlayStartupSound", True),
    ("play_exit_sound", "PlayExitSound", True),
    ("show_welcome_message", "ShowWelcomeMessage", True),
    ("follow_recognized_pages", "FollowRecognizedPages", True),
    ("announce_ocr_progress", "AnnounceOcrProgress", True),
    ("progress_announcement_seconds", "ProgressAnnouncementSeconds", 10),
    ("show_status_bar", "ShowStatusBar", True),
    ("document_font_family", "DocumentFontFamily", "Segoe UI"),
    ("document_font_size", "DocumentFontSize", 18.0),
    ("interface_font_size", "InterfaceFontSize", 14.0),
    ("document_bold", "DocumentBold", False),
    ("reading_colors", "ReadingColors", "system"),
    ("check_updates_on_startup", "CheckUpdatesOnStartup", True),
    ("trial_end_notice_shown", "TrialEndNoticeShown", False),
    ("screen_reader_optimization", "ScreenReaderOptimization", True),
    ("accessible_reading_mode", "AccessibleReadingMode", True),
    ("follow_windows_high_contrast", "FollowWindowsHighContrast", True),
    ("preserve_text_layout", "PreserveTextLayout", False),
    ("prefer_digital_pdf_text", "PreferDigitalPdfText", True),
    ("deskew", "Deskew", True),
    ("auto_rotate", "AutoRotate", True),
    ("grayscale", "Grayscale", False),
    ("ocr_languages", "OcrLanguages", "ara+eng+fra"),
    ("ocr_engine", "OcrEngine", "auto"),
    ("ocr_mode", "OcrMode", "accurate"),
    ("offline_only_mode", "OfflineOnlyMode", True),
    ("allow_api_document_content", "AllowApiDocumentContent", False),
    ("allow_api_ocr_correction", "AllowApiOcrCorrection", False),
    ("allow_image_description", "AllowImageDescription", False),
    ("allow_table_reconstruction", "AllowTableReconstruction", False),
    ("low_confidence_threshold", "LowConfidenceThreshold", 70.0),
    ("gemini_model", "GeminiModel", "gemini-3.5-flash-lite"),
    ("groq_model", "GroqModel", "openai/gpt-oss-20b"),
    ("open_ai_model", "OpenAiModel", "gpt-5.6-terra"),
    ("api_provider", "ApiProvider", "None"),
    ("update_feed_url", "UpdateFeedUrl",
     "https://api.github.com/repos/ihrammal/textbridge/releases/latest"),
]
_BY_FILE_NAME = {file_name: (name, default) for name, file_name, default in _FIELDS}

PROGRESS_INTERVALS = (0, 5, 10, 15, 30, 60)


def normalize_progress_interval(seconds: Any) -> int:
    try:
        return int(seconds) if int(seconds) in PROGRESS_INTERVALS else 10
    except (TypeError, ValueError):
        return 10


def _coerce(default: Any, value: Any) -> Any:
    """Keep a stored value only when it has the same simple type as the default."""
    if isinstance(default, bool):
        return value if isinstance(value, bool) else default
    if isinstance(default, float):
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else default
    if isinstance(default, str):
        return value if isinstance(value, str) else default
    return value


def _legacy_value(file_name: str, default: Any, value: Any) -> Any:
    """Clean one migrated value the same way the current file is cleaned."""
    value = _coerce(default, value)
    if file_name == "ProgressAnnouncementSeconds":
        return normalize_progress_interval(value)
    if file_name in ("UpdateFeedUrl", "GitHubRepositoryUrl") and not value.strip():
        return default
    if file_name == "UpdateFeedUrl" and value.rstrip("/").lower() == (
            "https://api.github.com/repos/ihrammal/clear-read/releases/latest"):
        return default
    if file_name == "GitHubRepositoryUrl" and value.rstrip("/").lower() == (
            "https://github.com/ihrammal/clear-read"):
        return default
    return value


class AppSettings:
    """All settings as attributes, loaded from and saved to settings.json."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = Path(path) if path else app_data_dir() / "settings.json"
        self._values: dict[str, Any] = {}
        try:
            loaded = json.loads(self._path.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                self._values = loaded
        except (OSError, ValueError):
            pass
        # Remember which keys the file itself contained, before defaults fill the gaps. Migration
        # must add only missing keys and must never replace a value the user already has.
        original_keys = set(self._values)
        for _name, file_name, default in _FIELDS:
            value = _coerce(default, self._values.get(file_name, default))
            self._values[file_name] = value
        self._values["ProgressAnnouncementSeconds"] = normalize_progress_interval(
            self._values["ProgressAnnouncementSeconds"])
        for file_name in ("UpdateFeedUrl", "GitHubRepositoryUrl"):
            if not str(self._values[file_name]).strip():
                self._values[file_name] = _BY_FILE_NAME[file_name][1]
        if str(self._values["UpdateFeedUrl"]).rstrip("/").lower() == (
                "https://api.github.com/repos/ihrammal/clear-read/releases/latest"):
            self._values["UpdateFeedUrl"] = _BY_FILE_NAME["UpdateFeedUrl"][1]
        if str(self._values["GitHubRepositoryUrl"]).rstrip("/").lower() == (
                "https://github.com/ihrammal/clear-read"):
            self._values["GitHubRepositoryUrl"] = _BY_FILE_NAME["GitHubRepositoryUrl"][1]
        self._migrate_legacy_settings(original_keys)

    def _migrate_legacy_settings(self, original_keys: set[str]) -> None:
        """Merge the first legacy settings file once, adding only missing keys.

        The legacy files are read, never changed or deleted. If no legacy file is found, no marker
        is written, so a legacy file that appears later is still picked up on the next start.
        """
        if self._values.get(_MIGRATION_MARKER):
            return
        root = self._legacy_root()
        present = set(original_keys)
        merged = False
        for folder in LEGACY_APP_FOLDERS:
            legacy_path = root / folder / "settings.json"
            try:
                data = json.loads(legacy_path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            for file_name, value in data.items():
                if file_name == _MIGRATION_MARKER or file_name in present:
                    continue
                if file_name in _BY_FILE_NAME:
                    value = _legacy_value(file_name, _BY_FILE_NAME[file_name][1], value)
                self._values[file_name] = value
                present.add(file_name)
                merged = True
        if not merged:
            return
        self._values[_MIGRATION_MARKER] = True
        # Best effort: a failed save only means the merge runs again next time.
        self.save()

    def _legacy_root(self) -> Path:
        """The folder that holds the TextBridge, Clear Read, and Accessible OCR Studio folders."""
        parent = self._path.parent
        if parent.name.lower() in ("textbridge", "textbridge alpha"):
            return parent.parent
        return app_data_dir().parent

    def get(self, file_name: str) -> Any:
        return self._values.get(file_name, _BY_FILE_NAME.get(file_name, (None, None))[1])

    def set(self, file_name: str, value: Any) -> None:
        self._values[file_name] = value

    def save(self) -> bool:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(self._values, indent=2, ensure_ascii=False), encoding="utf-8")
            return True
        except OSError:
            return False

    def copy(self) -> "AppSettings":
        """A detached copy for a preview window; saving it does not change the real file."""
        clone = AppSettings.__new__(AppSettings)
        clone._path = self._path
        clone._values = dict(self._values)
        return clone

    @property
    def path(self) -> Path:
        return self._path


def _make_property(name: str, file_name: str) -> property:
    def getter(self: AppSettings) -> Any:
        return self._values[file_name]

    def setter(self: AppSettings, value: Any) -> None:
        self._values[file_name] = (
            normalize_progress_interval(value) if file_name == "ProgressAnnouncementSeconds" else value)
    return property(getter, setter, doc=f"The {file_name} setting.")


for _name, _file_name, _default in _FIELDS:
    setattr(AppSettings, _name, _make_property(_name, _file_name))

Settings = AppSettings
