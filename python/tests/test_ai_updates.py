"""Tests for the optional AI descriptions, the update checker and the credential store."""

import base64
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

from textbridge import credentials  # noqa: E402
from textbridge.services import ai_descriptions  # noqa: E402
from textbridge.services import updates  # noqa: E402
from textbridge.services.ai_descriptions import (AiError, ConsentRequired, DescriptionOptions,  # noqa: E402
                                                  build_prompt, describe, redact)
from textbridge.services.cancellation import CancellationToken, OperationCancelled  # noqa: E402


class AiTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="tb-ai-"))
        self.image = self.folder / "picture.png"
        Image.new("RGB", (200, 120), (200, 30, 30)).save(self.image)

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)


def openai_answer(text="A red rectangle.") -> bytes:
    return json.dumps({"choices": [{"message": {"content": text}}]}).encode("utf-8")


def gemini_answer(text="A red rectangle.") -> bytes:
    return json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}}]}).encode("utf-8")


class AiDescriptionTests(AiTestCase):
    def test_consent_is_required_before_anything_is_sent(self):
        called = []
        options = DescriptionOptions(provider="OpenAI")
        with self.assertRaises(ConsentRequired):
            describe(self.image, options, "sk-test", consent=False,
                     transport=lambda *args: called.append(args) or (200, openai_answer()))
        self.assertEqual(called, [])

    def test_missing_key_is_reported(self):
        with self.assertRaises(AiError):
            describe(self.image, DescriptionOptions(provider="OpenAI"), "", consent=True)

    def test_unsupported_provider_and_options_are_reported(self):
        with self.assertRaises(AiError):
            describe(self.image, DescriptionOptions(provider="Unknown"), "k", consent=True)
        with self.assertRaises(AiError):
            describe(self.image, DescriptionOptions(provider="OpenAI", detail="huge"), "k", consent=True)
        with self.assertRaises(AiError):
            describe(self.image, DescriptionOptions(provider="OpenAI", language="xx"), "k", consent=True)

    def test_openai_request_and_answer(self):
        captured = {}

        def transport(url, headers, body, timeout):
            captured.update(url=url, headers=headers, body=json.loads(body.decode("utf-8")), timeout=timeout)
            return 200, openai_answer("A red rectangle on a white page.")

        text = describe(self.image, DescriptionOptions(provider="OpenAI", model="gpt-4o", language="en",
                                                      detail="short"), "sk-secret", consent=True,
                        transport=transport)
        self.assertEqual(text, "A red rectangle on a white page.")
        self.assertTrue(captured["url"].endswith("/chat/completions"))
        self.assertEqual(captured["url"], "https://api.openai.com/v1/chat/completions")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer sk-secret")
        self.assertEqual(captured["body"]["model"], "gpt-4o")
        contents = captured["body"]["messages"][1]["content"]
        image_part = next(part for part in contents if part["type"] == "image_url")
        self.assertTrue(image_part["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        self.assertTrue(base64.b64decode(image_part["image_url"]["url"].split(",", 1)[1]))

    def test_gemini_request_and_answer(self):
        captured = {}

        def transport(url, headers, body, timeout):
            captured.update(url=url, headers=headers, body=json.loads(body.decode("utf-8")))
            return 200, gemini_answer("مستطيل أحمر.")

        text = describe(self.image, DescriptionOptions(provider="Gemini", model="gemini-2.0-flash",
                                                      language="ar"), "gem-key", consent=True,
                        transport=transport)
        self.assertEqual(text, "مستطيل أحمر.")
        self.assertIn("models/gemini-2.0-flash:generateContent", captured["url"])
        self.assertEqual(captured["headers"]["x-goog-api-key"], "gem-key")
        self.assertIn("inline_data", captured["body"]["contents"][0]["parts"][1])

    def test_large_image_is_scaled_before_sending(self):
        large = self.folder / "large.png"
        Image.new("RGB", (2400, 800), "white").save(large)
        captured = {}

        def transport(url, headers, body, timeout):
            captured["body"] = json.loads(body.decode("utf-8"))
            return 200, openai_answer()

        describe(large, DescriptionOptions(provider="OpenAI"), "key", consent=True, transport=transport)
        data = captured["body"]["messages"][1]["content"][1]["image_url"]["url"].split(",", 1)[1]
        with Image.open(io.BytesIO(base64.b64decode(data))) as sent:
            self.assertLessEqual(max(sent.size), ai_descriptions.MAX_IMAGE_EDGE)

    def test_provider_errors_never_contain_the_key(self):
        cases = {
            401: "refused",
            403: "refused",
            429: "quota",
            500: "temporarily",
            418: "HTTP 418",
        }
        for status, marker in cases.items():
            with self.subTest(status=status):
                with self.assertRaises(AiError) as caught:
                    describe(self.image, DescriptionOptions(provider="OpenAI"), "sk-very-secret", consent=True,
                             transport=lambda *_args, _status=status: (_status, b"error"))
                self.assertIn(marker, str(caught.exception))
                self.assertNotIn("sk-very-secret", str(caught.exception))

    def test_unreadable_and_empty_answers_are_reported(self):
        with self.assertRaises(AiError):
            describe(self.image, DescriptionOptions(provider="OpenAI"), "k", consent=True,
                     transport=lambda *_args: (200, b"not json"))
        with self.assertRaises(AiError):
            describe(self.image, DescriptionOptions(provider="OpenAI"), "k", consent=True,
                     transport=lambda *_args: (200, json.dumps({"choices": []}).encode()))
        with self.assertRaises(AiError):
            describe(self.image, DescriptionOptions(provider="OpenAI"), "k", consent=True,
                     transport=lambda *_args: (200, openai_answer("   ")))

    def test_cancellation_before_the_request(self):
        token = CancellationToken()
        token.cancel()
        with self.assertRaises(OperationCancelled):
            describe(self.image, DescriptionOptions(provider="OpenAI"), "k", consent=True, token=token)

    def test_unreadable_image_is_reported(self):
        broken = self.folder / "broken.png"
        broken.write_bytes(b"not an image")
        with self.assertRaises(AiError):
            describe(broken, DescriptionOptions(provider="OpenAI"), "k", consent=True)

    def test_redact_removes_the_key(self):
        self.assertEqual(redact("failed with sk-123", "sk-123"), "failed with [hidden]")
        self.assertEqual(redact("nothing to hide", ""), "nothing to hide")

    def test_prompt_contains_language_length_and_context(self):
        prompt = build_prompt(DescriptionOptions(language="ar", detail="detailed", charts=True,
                                                 educational=True, context="water cycle"))
        self.assertIn("Arabic", prompt)
        self.assertIn("several short paragraphs", prompt)
        self.assertIn("chart or graph", prompt)
        self.assertIn("educational illustration", prompt)
        self.assertIn("water cycle", prompt)
        self.assertIn("Do not guess", prompt)

    def test_model_falls_back_to_the_provider_default(self):
        self.assertEqual(DescriptionOptions(provider="Gemini").resolved_model(),
                         ai_descriptions.PROVIDERS["Gemini"]["model"])
        self.assertEqual(DescriptionOptions(provider="Gemini", model=" custom ").resolved_model(), "custom")


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="tb-update-"))

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_version_ordering(self):
        self.assertEqual(updates.parse_version("v1.2.3.4-beta"), (1, 2, 3, 4))
        self.assertEqual(updates.parse_version("1.2.3"), (1, 2, 3))
        self.assertTrue(updates.is_newer("1.2.0", "1.1.9"))
        self.assertFalse(updates.is_newer("1.1.0", "1.1.0.0"))
        self.assertTrue(updates.is_newer("1.1.0.1", "1.1.0"))
        self.assertTrue(updates.is_newer("v2.0.0", "2.0.0a1"))
        self.assertTrue(updates.is_newer("2.0.0-alpha2", "2.0.0a1"))
        self.assertFalse(updates.is_newer("2.0.0a1", "2.0.0"))

    def test_http_is_refused_before_any_request(self):
        called = []
        with self.assertRaises(updates.UpdateError):
            updates.check_for_update("http://example.com/feed", opener=lambda *args: called.append(args))
        self.assertEqual(called, [])

    def test_simple_feed_reports_a_newer_version(self):
        payload = json.dumps({"version": "2.0.0", "notes": "New things", "sha256": "a" * 64,
                              "download_url": "https://example.com/TextBridge.exe", "size": 1048576}).encode()
        info = updates.check_for_update("https://example.com/feed", version="1.0.0",
                                        opener=lambda *_args: (200, payload))
        self.assertIsNotNone(info)
        self.assertEqual(info.version, "2.0.0")
        self.assertTrue(info.can_verify)
        self.assertEqual(info.size, 1048576)
        self.assertEqual(info.page_url, "")

    def test_simple_feed_returns_none_for_the_current_version(self):
        payload = json.dumps({"version": "1.0.0", "download_url": "https://example.com/a.exe"}).encode()
        self.assertIsNone(updates.check_for_update("https://example.com/feed", version="1.0.0",
                                                   opener=lambda *_args: (200, payload)))

    def test_github_release_prefers_the_textbridge_installer(self):
        payload = json.dumps({
            "tag_name": "v3.1.0",
            "body": "Release notes",
            "html_url": "https://github.com/example/textbridge/releases/tag/v3.1.0",
            "assets": [
                {"name": "textbridge.zip", "browser_download_url": "https://example.com/tb.zip"},
                {"name": "TextBridgeSetup.exe", "browser_download_url": "https://example.com/tb.exe",
                 "digest": "sha256:" + "b" * 64, "size": 99},
            ],
        }).encode()
        info = updates.check_for_update("https://api.github.com/repos/x/y/releases/latest", version="3.0.0",
                                        opener=lambda *_args: (200, payload))
        self.assertEqual(info.version, "3.1.0")
        self.assertEqual(info.download_url, "https://example.com/tb.exe")
        self.assertEqual(info.sha256, "b" * 64)
        self.assertTrue(info.can_verify)
        self.assertEqual(info.notes, "Release notes")

    def test_github_releases_feed_can_discover_a_prerelease(self):
        payload = json.dumps([
            {
                "tag_name": "v2.0.0-alpha1",
                "body": "Alpha",
                "html_url": "https://github.com/example/textbridge/releases/tag/v2.0.0-alpha1",
                "prerelease": True,
                "assets": [
                    {"name": "TextBridge-Setup-2.0.0-alpha1.exe",
                     "browser_download_url": "https://example.com/TextBridge-alpha.exe",
                     "digest": "sha256:" + "c" * 64, "size": 123},
                ],
            },
            {
                "tag_name": "v1.1.0.1",
                "assets": [
                    {"name": "TextBridge-Setup-1.1.0.1.exe",
                     "browser_download_url": "https://example.com/TextBridge.exe",
                     "digest": "sha256:" + "d" * 64, "size": 100},
                ],
            },
        ]).encode()
        info = updates.check_for_update(
            "https://api.github.com/repos/x/y/releases", version="1.1.0.1",
            opener=lambda *_args: (200, payload),
        )
        self.assertIsNotNone(info)
        self.assertEqual(info.version, "2.0.0-alpha1")
        self.assertEqual(info.download_url, "https://example.com/TextBridge-alpha.exe")

    def test_feed_errors_are_reported(self):
        for status, marker in ((404, "did not find"), (500, "HTTP 500")):
            with self.subTest(status=status):
                with self.assertRaises(updates.UpdateError) as caught:
                    updates.check_for_update("https://example.com/feed", opener=lambda *_a, _s=status: (_s, b""))
                self.assertIn(marker, str(caught.exception))
        with self.assertRaises(updates.UpdateError):
            updates.check_for_update("https://example.com/feed", opener=lambda *_a: (200, b"not json"))
        with self.assertRaises(updates.UpdateError):
            updates.check_for_update("https://example.com/feed", opener=lambda *_a: (200, b"[]"))

    def test_download_is_verified_and_saved(self):
        body = b"installer bytes"
        digest = hashlib.sha256(body).hexdigest()
        info = updates.UpdateInfo("2.0", "", "https://example.com/TextBridge.exe", digest, len(body))
        target = self.folder / "downloads" / "TextBridge.exe"
        saved = updates.download_update(info, target, opener=lambda *_args: (200, body))
        self.assertEqual(saved, target)
        self.assertEqual(target.read_bytes(), body)
        self.assertFalse((self.folder / "downloads" / "TextBridge.exe.part").exists())

    def test_bad_download_is_discarded(self):
        info = updates.UpdateInfo("2.0", "", "https://example.com/TextBridge.exe", "c" * 64, 3)
        target = self.folder / "TextBridge.exe"
        with self.assertRaises(updates.UpdateError):
            updates.download_update(info, target, opener=lambda *_args: (200, b"bad"))
        self.assertFalse(target.exists())
        self.assertFalse(target.with_suffix(".exe.part").exists())

    def test_download_requires_a_published_fingerprint(self):
        info = updates.UpdateInfo("2.0", "", "https://example.com/TextBridge.exe", "", 0)
        with self.assertRaises(updates.UpdateError):
            updates.download_update(info, self.folder / "x.exe", opener=lambda *_args: (200, b"x"))

    def test_download_errors_are_reported(self):
        info = updates.UpdateInfo("2.0", "", "https://example.com/TextBridge.exe", "d" * 64, 1)
        with self.assertRaises(updates.UpdateError):
            updates.download_update(info, self.folder / "x.exe", opener=lambda *_args: (404, b""))
        with self.assertRaises(updates.UpdateError):
            updates.download_update(info, self.folder / "x.exe", opener=lambda *_args: (200, b""))

    def test_download_can_be_cancelled(self):
        token = CancellationToken()
        token.cancel()
        info = updates.UpdateInfo("2.0", "", "https://example.com/a.exe", "e" * 64, 1)
        with self.assertRaises(OperationCancelled):
            updates.download_update(info, self.folder / "a.exe", opener=lambda *_args: (200, b"x"), token=token)

    def test_verify_sha256(self):
        path = self.folder / "file.bin"
        data = b"some data"
        path.write_bytes(data)
        self.assertTrue(updates.verify_sha256(path, hashlib.sha256(data).hexdigest()))
        self.assertFalse(updates.verify_sha256(path, "0" * 64))
        self.assertFalse(updates.verify_sha256(path, "not-a-digest"))
        self.assertFalse(updates.verify_sha256(self.folder / "missing", "0" * 64))

    def test_launch_installer_reports_a_missing_file(self):
        with self.assertRaises(updates.UpdateError):
            updates.launch_installer(self.folder / "missing.exe")

    def test_launch_installer_silent_passes_relaunch_flags(self):
        from unittest import mock

        installer = self.folder / "TextBridge-Setup-2.0.1.exe"
        installer.write_bytes(b"exe")
        log_path = self.folder / "logs" / "update.log"
        with mock.patch("textbridge.services.updates.subprocess.Popen") as popen:
            updates.launch_installer(installer, silent=True, relaunch=True, log_path=log_path)
        args = popen.call_args.args[0]
        self.assertEqual(args[0], str(installer))
        for flag in ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/RELAUNCH=1"):
            self.assertIn(flag, args)
        self.assertIn(f"/LOG={log_path}", args)

    def test_streaming_download_verifies_and_discards_bad_data(self):
        from unittest import mock

        class FakeResponse:
            def __init__(self, chunks, status=200):
                self._chunks = list(chunks)
                self.status = status

            def read(self, _size=-1):
                return self._chunks.pop(0) if self._chunks else b""

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        body = b"chunk-one-" + b"chunk-two"
        digest = hashlib.sha256(body).hexdigest()
        info = updates.UpdateInfo("2.0.1", "", "https://example.com/TextBridge.exe", digest, len(body))
        target = self.folder / "stream" / "TextBridge.exe"
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse([b"chunk-one-", b"chunk-two"])):
            saved = updates.download_update(info, target)
        self.assertEqual(saved, target)
        self.assertEqual(target.read_bytes(), body)
        self.assertFalse(target.with_suffix(".exe.part").exists())

        bad_target = self.folder / "stream" / "bad.exe"
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse([b"wrong"])):
            with self.assertRaises(updates.UpdateError):
                updates.download_update(info, bad_target)
        self.assertFalse(bad_target.exists())
        self.assertFalse(bad_target.with_suffix(".exe.part").exists())

        # Cancellation mid-stream removes the partial file.
        cancel_target = self.folder / "stream" / "cancel.exe"
        token = CancellationToken()

        class CancellingResponse(FakeResponse):
            def read(self, _size=-1):
                chunk = super().read(_size)
                if chunk:
                    token.cancel()
                return chunk

        with mock.patch("urllib.request.urlopen", return_value=CancellingResponse([b"part1", b"part2"])):
            with self.assertRaises(OperationCancelled):
                updates.download_update(info, cancel_target, token=token)
        self.assertFalse(cancel_target.exists())
        self.assertFalse(cancel_target.with_suffix(".exe.part").exists())


@unittest.skipUnless(credentials.available(), "Windows Credential Manager is not available")
class CredentialTests(unittest.TestCase):
    def setUp(self):
        self.provider = "TextBridgeTest-" + uuid.uuid4().hex

    def tearDown(self):
        try:
            credentials.delete_secret(self.provider)
        except credentials.CredentialError:
            pass

    def test_round_trip_and_removal(self):
        self.assertIsNone(credentials.get_secret(self.provider))
        credentials.set_secret(self.provider, "sk-round-trip")
        self.assertEqual(credentials.get_secret(self.provider), "sk-round-trip")
        self.assertTrue(credentials.delete_secret(self.provider))
        self.assertIsNone(credentials.get_secret(self.provider))
        self.assertFalse(credentials.delete_secret(self.provider))

    def test_empty_key_and_provider_are_rejected(self):
        with self.assertRaises(credentials.CredentialError):
            credentials.set_secret(self.provider, "")
        with self.assertRaises(credentials.CredentialError):
            credentials.set_secret("***", "key")

    def test_provider_name_is_sanitised(self):
        target = credentials._target("OpenAI/../../x y")
        self.assertTrue(target.startswith("TextBridge/"))
        self.assertNotIn("/", target[len("TextBridge/"):])
        self.assertNotIn(" ", target)


if __name__ == "__main__":
    unittest.main()
