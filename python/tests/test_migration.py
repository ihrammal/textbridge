"""Settings and credential migration from Clear Read and Accessible OCR Studio.

The credential tests use Windows DPAPI and Credential Manager, so they are skipped on systems where
the secure store is unavailable. They never touch real customer keys: every provider name is random
and every test removes what it created.
"""

import ctypes
import json
import shutil
import sys
import tempfile
import unittest
import uuid
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from textbridge import credentials  # noqa: E402
from textbridge import paths  # noqa: E402
from textbridge.settings import Settings  # noqa: E402


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]


def dpapi_protect(data: bytes) -> bytes:
    """The same current-user DPAPI call the old C# version used, with no optional entropy."""
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.POINTER(_DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob)]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    source = ctypes.create_string_buffer(data, len(data))
    blob_in = _DataBlob(len(data), ctypes.cast(source, ctypes.c_void_p))
    blob_out = _DataBlob()
    if not crypt32.CryptProtectData(ctypes.byref(blob_in), None, None, None, None, 1,
                                    ctypes.byref(blob_out)):
        raise OSError("CryptProtectData failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


class LegacyFolderTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="tb-migration-"))
        self.settings_path = self.root / "TextBridge" / "settings.json"

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def write_legacy(self, folder: str, data: dict) -> Path:
        path = self.root / folder / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        return path


class SettingsMigrationTests(LegacyFolderTest):
    def test_missing_keys_are_merged_and_existing_keys_win(self):
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        self.settings_path.write_text(json.dumps({
            "OcrLanguages": "eng",
            "CSharpOnlyKey": 7,
        }), encoding="utf-8")
        clear_read = self.write_legacy("Clear Read", {
            "OcrLanguages": "ara",
            "InterfaceLanguage": "ar",
            "UnknownLegacyKey": "kept",
        })
        studio = self.write_legacy("Accessible OCR Studio", {
            "InterfaceLanguage": "en",
            "OcrMode": "fast",
            "SecondLegacyKey": True,
        })
        before = (clear_read.read_bytes(), studio.read_bytes())

        settings = Settings(self.settings_path)

        self.assertEqual(settings.ocr_languages, "eng", "the current file is never overwritten")
        self.assertEqual(settings.interface_language, "ar", "the first legacy folder wins")
        self.assertEqual(settings.ocr_mode, "fast", "a later folder fills a key the first one lacks")
        self.assertEqual(settings.get("CSharpOnlyKey"), 7, "unknown current keys are preserved")
        self.assertEqual(settings.get("UnknownLegacyKey"), "kept")
        self.assertTrue(settings.get("SecondLegacyKey"))
        self.assertTrue(settings.get("LegacySettingsMigrated"))
        self.assertEqual((clear_read.read_bytes(), studio.read_bytes()), before,
                         "legacy files are read, never changed")

        saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["LegacySettingsMigrated"], True)
        self.assertEqual(saved["OcrLanguages"], "eng")

    def test_upgrade_from_1_1_keeps_the_published_settings_file(self):
        # 2.0.0 uses the published TextBridge folder itself: 1.1 settings are kept as they are.
        published = self.write_legacy("TextBridge", {
            "OcrLanguages": "ara+eng",
            "InterfaceLanguage": "ar",
        })

        settings = Settings(published)

        self.assertEqual(settings.ocr_languages, "ara+eng")
        self.assertEqual(settings.interface_language, "ar")

    def test_alpha_settings_fill_only_missing_keys_once(self):
        published = self.write_legacy("TextBridge", {"InterfaceLanguage": "ar"})
        alpha = self.write_legacy("TextBridge Alpha", {"InterfaceLanguage": "en", "OcrMode": "fast"})
        before = alpha.read_bytes()

        settings = Settings(published)

        self.assertEqual(settings.interface_language, "ar", "the 1.1 value wins")
        self.assertEqual(settings.ocr_mode, "fast", "the alpha fills a missing key")
        self.assertEqual(alpha.read_bytes(), before, "the alpha folder is read, never changed")

    def test_2_0_uses_the_published_textbridge_folders(self):
        self.assertEqual(paths.PROFILE_FOLDER_NAME, "TextBridge")
        self.assertEqual(paths.app_data_dir().name, "TextBridge")
        self.assertEqual(paths.local_data_dir().name, "TextBridge")
        from textbridge import licensing
        self.assertEqual(licensing.TRIAL_REGISTRY_KEY, r"Software\TextBridge")
        self.assertEqual(licensing.app_data_folder().name, "TextBridge")

    def test_the_alpha_licence_is_copied_once_and_never_overwrites(self):
        from textbridge import licensing
        alpha = self.root / "TextBridge Alpha"
        alpha.mkdir(parents=True, exist_ok=True)
        (alpha / "license.dat").write_bytes(b"alpha-key")
        target = self.root / "TextBridge"

        self.assertTrue(licensing.migrate_alpha_license(target))
        self.assertEqual((target / "license.dat").read_bytes(), b"alpha-key")
        (target / "license.dat").write_bytes(b"own-key")
        self.assertFalse(licensing.migrate_alpha_license(target))
        self.assertEqual((target / "license.dat").read_bytes(), b"own-key")
        self.assertEqual((alpha / "license.dat").read_bytes(), b"alpha-key")

    def test_a_key_added_after_migration_is_not_merged_on_the_next_start(self):
        self.write_legacy("Clear Read", {"OcrLanguages": "ara"})
        Settings(self.settings_path)
        self.write_legacy("Accessible OCR Studio", {"OcrMode": "fast"})

        settings = Settings(self.settings_path)

        self.assertEqual(settings.ocr_languages, "ara")
        self.assertEqual(settings.ocr_mode, "accurate", "the one-time marker stops a second merge")

    def test_no_legacy_files_means_no_marker_and_no_write(self):
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        self.settings_path.write_text(json.dumps({"OcrLanguages": "fra"}), encoding="utf-8")
        before = self.settings_path.read_bytes()

        settings = Settings(self.settings_path)

        self.assertEqual(settings.ocr_languages, "fra")
        self.assertFalse(settings.get("LegacySettingsMigrated"))
        self.assertEqual(self.settings_path.read_bytes(), before)

    def test_invalid_values_are_replaced_by_their_defaults(self):
        self.write_legacy("Clear Read", {
            "ProgressAnnouncementSeconds": 999,
            "OcrLanguages": 5,
            "DocumentFontSize": "large",
            "Deskew": "yes",
        })

        settings = Settings(self.settings_path)

        self.assertEqual(settings.progress_announcement_seconds, 10)
        self.assertEqual(settings.ocr_languages, "ara+eng+fra")
        self.assertEqual(settings.document_font_size, 18.0)
        self.assertTrue(settings.deskew)

    def test_a_broken_legacy_file_is_ignored(self):
        broken = self.root / "Clear Read" / "settings.json"
        broken.parent.mkdir(parents=True, exist_ok=True)
        broken.write_text("{not json", encoding="utf-8")

        settings = Settings(self.settings_path)

        self.assertEqual(settings.ocr_languages, "ara+eng+fra")
        self.assertFalse(settings.get("LegacySettingsMigrated"))


@unittest.skipUnless(credentials.available(), "Windows Credential Manager is not available")
class CredentialMigrationTests(LegacyFolderTest):
    def setUp(self):
        super().setUp()
        self.provider = "TextBridgeMigrationTest-" + uuid.uuid4().hex
        self.settings = Settings(self.settings_path)
        self.addCleanup(self._remove_key)

    def _remove_key(self):
        try:
            credentials.delete_secret(self.provider)
        except credentials.CredentialError:
            pass

    def write_key(self, folder: str, provider: str, secret: str) -> Path:
        path = self.root / folder / "credentials" / (provider + ".bin")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(dpapi_protect(secret.encode("utf-8")))
        return path

    def test_a_legacy_key_is_copied_and_the_original_is_kept(self):
        legacy = self.write_key("Clear Read", self.provider, "sk-from-clear-read")
        before = legacy.read_bytes()

        imported = credentials.migrate_legacy_keys(self.settings, self.root)

        self.assertEqual(imported, [self.provider])
        self.assertEqual(credentials.get_secret(self.provider), "sk-from-clear-read")
        self.assertEqual(legacy.read_bytes(), before)
        self.assertTrue(self.settings.get(credentials.CREDENTIAL_MIGRATION_SETTING))

    def test_the_published_textbridge_folder_is_also_imported(self):
        self.write_key("TextBridge", self.provider, "sk-from-textbridge")

        imported = credentials.migrate_legacy_keys(self.settings, self.root)

        self.assertEqual(imported, [self.provider])
        self.assertEqual(credentials.get_secret(self.provider), "sk-from-textbridge")

    def test_an_existing_credential_is_never_overwritten(self):
        credentials.set_secret(self.provider, "sk-current")
        self.write_key("Accessible OCR Studio", self.provider, "sk-old")

        credentials.migrate_legacy_keys(self.settings, self.root)

        self.assertEqual(credentials.get_secret(self.provider), "sk-current")

    def test_a_corrupt_file_is_skipped_and_reported_as_no_import(self):
        path = self.root / "Clear Read" / "credentials" / (self.provider + ".bin")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"this is not a DPAPI blob")

        imported = credentials.migrate_legacy_keys(self.settings, self.root)

        self.assertEqual(imported, [])
        self.assertIsNone(credentials.get_secret(self.provider))
        self.assertTrue(self.settings.get(credentials.CREDENTIAL_MIGRATION_SETTING))

    def test_the_marker_stops_a_second_import(self):
        self.write_key("Clear Read", self.provider, "sk-first")
        credentials.migrate_legacy_keys(self.settings, self.root)
        credentials.delete_secret(self.provider)
        self.write_key("Accessible OCR Studio", self.provider, "sk-second")

        imported = credentials.migrate_legacy_keys(self.settings, self.root)

        self.assertEqual(imported, [])
        self.assertIsNone(credentials.get_secret(self.provider))

    def test_utf16_and_utf8_secrets_are_decoded(self):
        self.assertEqual(credentials._decode_secret("sk-utf8".encode("utf-8")), "sk-utf8")
        self.assertEqual(credentials._decode_secret("sk-utf16".encode("utf-16-le")), "sk-utf16")
        self.assertEqual(credentials._decode_secret(b"\x00\x00"), "")


if __name__ == "__main__":
    unittest.main()
