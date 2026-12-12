"""Tests for optional online correction: consent, limits, requests and safe failures."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from textbridge.services import text_correction  # noqa: E402
from textbridge.services.cancellation import CancellationToken, OperationCancelled  # noqa: E402
from textbridge.services.text_correction import (MAX_CORRECTION_CHARS, AiError, ConsentRequired,  # noqa: E402
                                                 CorrectionOptions, check_length, correct, redact)


def openai_answer(text="Corrected text.") -> bytes:
    return json.dumps({"choices": [{"message": {"content": text}}]}).encode("utf-8")


def gemini_answer(text="Corrected text.") -> bytes:
    return json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}}]}).encode("utf-8")


class CorrectionServiceTests(unittest.TestCase):
    def test_consent_is_required_before_anything_is_sent(self):
        called = []
        with self.assertRaises(ConsentRequired):
            correct("hello", CorrectionOptions(provider="OpenAI"), "sk-test", False,
                    transport=lambda *args: called.append(args) or (200, openai_answer()))
        self.assertEqual(called, [])

    def test_a_missing_key_is_rejected_before_the_network(self):
        called = []
        with self.assertRaises(AiError):
            correct("hello", CorrectionOptions(provider="OpenAI"), "  ", True,
                    transport=lambda *args: called.append(args) or (200, openai_answer()))
        self.assertEqual(called, [])

    def test_unsupported_provider_and_language_are_rejected(self):
        with self.assertRaises(AiError):
            correct("hello", CorrectionOptions(provider="Unknown"), "key", True)
        with self.assertRaises(AiError):
            correct("hello", CorrectionOptions(provider="OpenAI", language="xx"), "key", True)
        self.assertEqual(CorrectionOptions(provider="OpenAI", model=" ").resolved_model(), "gpt-4o")

    def test_empty_and_oversized_text_are_refused_without_truncation(self):
        with self.assertRaises(AiError):
            check_length("   ")
        with self.assertRaises(AiError):
            check_length("a" * (MAX_CORRECTION_CHARS + 1))
        self.assertEqual(check_length("a" * MAX_CORRECTION_CHARS), "a" * MAX_CORRECTION_CHARS)

        called = []
        with self.assertRaises(AiError):
            correct("a" * (MAX_CORRECTION_CHARS + 1), CorrectionOptions(provider="OpenAI"), "key", True,
                    transport=lambda *args: called.append(args) or (200, openai_answer()))
        self.assertEqual(called, [])

    def test_openai_request_keeps_the_key_out_of_the_url_and_body(self):
        captured = {}

        def transport(url, headers, body, timeout):
            captured.update(url=url, headers=headers, body=body.decode("utf-8"), timeout=timeout)
            return 200, openai_answer("نص مصحح")

        result = correct("نص به خطأ", CorrectionOptions(provider="OpenAI", model="gpt-4o", language="ar"),
                         "sk-secret", True, transport=transport, timeout=12.5)

        self.assertEqual(result, "نص مصحح")
        self.assertEqual(captured["url"], "https://api.openai.com/v1/chat/completions")
        self.assertNotIn("sk-secret", captured["url"])
        self.assertNotIn("sk-secret", captured["body"])
        self.assertEqual(captured["headers"]["Authorization"], "Bearer sk-secret")
        self.assertEqual(captured["timeout"], 12.5)
        payload = json.loads(captured["body"])
        self.assertEqual(payload["model"], "gpt-4o")
        self.assertIn("Arabic", payload["messages"][1]["content"])
        self.assertIn("نص به خطأ", payload["messages"][1]["content"])

    def test_gemini_uses_a_header_and_never_a_query_string(self):
        captured = {}

        def transport(url, headers, body, timeout):
            captured.update(url=url, headers=headers, body=body.decode("utf-8"))
            return 200, gemini_answer("Texte corrigé")

        result = correct("Texte à corriger", CorrectionOptions(
            provider="Gemini", model="gemini-test", language="fr"), "sk-gemini", True,
            transport=transport)

        self.assertEqual(result, "Texte corrigé")
        self.assertNotIn("sk-gemini", captured["url"])
        self.assertNotIn("sk-gemini", captured["body"])
        self.assertEqual(captured["headers"]["x-goog-api-key"], "sk-gemini")
        self.assertIn("models/gemini-test:generateContent", captured["url"])
        self.assertIn("French", captured["body"])

    def test_a_markdown_fence_is_removed(self):
        answer = "```text\nCorrected line one.\nCorrected line two.\n```"
        result = correct("Corrected line one.\nCorrected line two.",
                         CorrectionOptions(provider="OpenAI"), "key", True,
                         transport=lambda *args: (200, openai_answer(answer)))
        self.assertEqual(result, "Corrected line one.\nCorrected line two.")

    def test_provider_errors_are_safe_and_specific(self):
        cases = ((401, "refused"), (403, "refused"), (429, "quota"), (500, "unavailable"),
                 (418, "HTTP 418"))
        for status, marker in cases:
            with self.subTest(status=status):
                with self.assertRaises(AiError) as caught:
                    correct("text", CorrectionOptions(provider="OpenAI"), "sk-super-secret", True,
                            transport=lambda *args, s=status: (s, b""))
                self.assertIn(marker, str(caught.exception))
                self.assertNotIn("sk-super-secret", str(caught.exception))

    def test_unreadable_empty_and_oversized_answers_are_refused(self):
        for body in (b"not json", openai_answer(""), openai_answer("x" * 10000)):
            with self.subTest(body=body[:16]):
                with self.assertRaises(AiError):
                    correct("short text", CorrectionOptions(provider="OpenAI"), "key", True,
                            transport=lambda *args, b=body: (200, b))

    def test_a_missing_answer_structure_is_refused(self):
        with self.assertRaises(AiError):
            correct("text", CorrectionOptions(provider="OpenAI"), "key", True,
                    transport=lambda *args: (200, b'{"choices": []}'))
        with self.assertRaises(AiError):
            correct("text", CorrectionOptions(provider="Gemini"), "key", True,
                    transport=lambda *args: (200, b'{"candidates": []}'))

    def test_cancellation_is_honoured_before_and_after_the_request(self):
        token = CancellationToken()
        token.cancel()
        called = []
        with self.assertRaises(OperationCancelled):
            correct("text", CorrectionOptions(provider="OpenAI"), "key", True, token=token,
                    transport=lambda *args: called.append(args) or (200, openai_answer()))
        self.assertEqual(called, [])

        token = CancellationToken()

        def cancel_then_answer(*args):
            token.cancel()
            return 200, openai_answer()

        with self.assertRaises(OperationCancelled):
            correct("text", CorrectionOptions(provider="OpenAI"), "key", True, token=token,
                    transport=cancel_then_answer)

    def test_a_key_can_be_redacted_from_report_text(self):
        self.assertEqual(redact("key sk-secret failed", "sk-secret"), "key [hidden] failed")
        self.assertEqual(redact("no key here", ""), "no key here")


if __name__ == "__main__":
    unittest.main()
