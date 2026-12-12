"""Optional online correction of recognized text, using the customer's own provider account.

This is not OCR. Local recognition stays the default and works with no key, no account and no
internet. A correction is sent only after the customer enables the permission in Settings, chooses
a provider, saves a key and confirms each request. The answer is reviewed before it can replace
anything, and applying it is one undoable edit.

Input is limited to 12,000 characters. Over-limit text is refused, never silently truncated.
Provider keys live in Windows Credential Manager and are never written to settings, logs, exports or
diagnostics. Request URLs and bodies never contain the key for OpenAI-compatible providers; Gemini
uses a header, not the query string.
"""

from __future__ import annotations

import json
import urllib.parse
from dataclasses import dataclass
from typing import Optional

from .ai_descriptions import AiError, ConsentRequired, PROVIDERS, Transport, _default_transport
from .cancellation import CancellationToken
from ..i18n import tr

MAX_CORRECTION_CHARS = 12000
LANGUAGES = (("auto", "Same as the text"), ("en", "English"), ("ar", "Arabic"), ("fr", "French"))


@dataclass(frozen=True)
class CorrectionOptions:
    """What the customer chose in the correction window."""

    provider: str = "Gemini"
    model: str = ""
    language: str = "auto"

    def resolved_model(self) -> str:
        return self.model.strip() or PROVIDERS.get(self.provider, {}).get("model", "")


def build_prompt(options: CorrectionOptions) -> str:
    """A strict, narrow instruction: correct OCR noise, change nothing else, answer with text only."""
    language = {
        "ar": "Arabic",
        "fr": "French",
        "en": "English",
    }.get(options.language, "the same language as the text")
    return "\n".join([
        "You are correcting text produced by optical character recognition.",
        f"Write the corrected text in {language}.",
        "Return only the corrected text, with no introduction, notes, headings, quotation marks or code fences.",
        "Keep the original line breaks, paragraph order, punctuation style and numbers.",
        "Fix only clear recognition errors such as broken words, wrong look-alike letters and stray symbols.",
        "Do not translate, summarize, shorten, lengthen, explain, or add facts that are not in the text.",
        "If you are unsure about a word, leave it exactly as it is.",
    ])


def check_length(text: str) -> str:
    """Returns the text unchanged, or raises when it is empty or over the published limit."""
    if not str(text).strip():
        raise AiError(tr("There is no text to correct."))
    if len(text) > MAX_CORRECTION_CHARS:
        raise AiError(tr("The selected text is longer than {0} characters. Select a smaller part; "
                         "nothing was sent.").format(MAX_CORRECTION_CHARS))
    return text


def _strip_fence(text: str) -> str:
    """Removes a surrounding Markdown code fence. Anything else is returned as it came."""
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()
    if len(lines) >= 2 and lines[-1].strip().startswith("```"):
        return "\n".join(lines[1:-1]).strip()
    return stripped


def _clean_answer(answer: str, sent: str) -> str:
    """Rejects an empty or implausibly large answer instead of applying it."""
    text = _strip_fence(str(answer))
    if not text:
        raise AiError(tr("The AI provider returned an empty correction. Your local text is unchanged."))
    limit = max(2000, len(sent) * 3 + 500)
    if len(text) > limit:
        raise AiError(tr("The AI provider returned far more text than was sent, so the answer was not "
                         "used. Your local text is unchanged."))
    return text


def correct(text: str, options: CorrectionOptions, api_key: str, consent: bool,
            transport: Optional[Transport] = None, token: Optional[CancellationToken] = None,
            timeout: float = 60.0) -> str:
    """Returns corrected text, or raises AiError with a safe message. Nothing is applied here."""
    if not consent:
        raise ConsentRequired(tr("TextBridge needs your permission before sending document text to an "
                                 "online service. Nothing was sent."))
    if not api_key.strip():
        raise AiError(tr("Enter your provider API key first in Settings, Online correction and privacy."))
    provider = PROVIDERS.get(options.provider)
    if provider is None:
        raise AiError(tr("Choose a supported correction provider in Settings."))
    model = options.resolved_model()
    if not model:
        raise AiError(tr("Enter the model name for this provider."))
    if options.language not in {value for value, _label in LANGUAGES}:
        raise AiError(tr("Choose a correction language."))
    check_length(text)
    prompt = build_prompt(options)
    if provider["kind"] == "openai":
        url = provider["base"].rstrip("/") + "/chat/completions"
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": "You return corrected text only."},
                {"role": "user", "content": prompt + "\n\nText to correct:\n" + text},
            ],
            "temperature": 0,
        }
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key.strip()}"}
    else:
        url = provider["base"].rstrip("/") + f"/models/{urllib.parse.quote(model, safe='')}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": prompt + "\n\nText to correct:\n" + text}]}],
            "generationConfig": {"temperature": 0},
        }
        headers = {"Content-Type": "application/json", "x-goog-api-key": api_key.strip()}
    if token is not None:
        token.raise_if_cancelled()
    status, body = (transport or _default_transport)(url, headers, json.dumps(payload).encode("utf-8"), timeout)
    if token is not None:
        token.raise_if_cancelled()
    if status in (401, 403):
        raise AiError(tr("The AI provider refused the API key. Check the key in your provider account."))
    if status == 429:
        raise AiError(tr("The AI provider's quota or rate limit was reached. Wait, or check your provider plan. "
                         "Your local text is unchanged."))
    if status >= 500:
        raise AiError(tr("The AI provider is temporarily unavailable. Try again later."))
    if status != 200:
        raise AiError(tr("The AI provider returned an error (HTTP {0}). Check the provider and model "
                         "name.").format(status))
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except ValueError as error:
        raise AiError(tr("The AI provider returned an unreadable answer. Your local text is unchanged.")) from error
    try:
        if provider["kind"] == "openai":
            answer = data["choices"][0]["message"]["content"]
            if isinstance(answer, list):
                answer = "".join(part.get("text", "") for part in answer if isinstance(part, dict))
        else:
            parts = data["candidates"][0]["content"]["parts"]
            answer = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
    except (KeyError, IndexError, TypeError) as error:
        raise AiError(tr("The AI provider did not return a correction. Your local text is unchanged.")) from error
    return _clean_answer(answer, text)


def redact(text: str, api_key: str) -> str:
    """Removes a key from any text before it could be shown in a log or a report."""
    if not api_key:
        return text
    return str(text).replace(api_key, "[hidden]")
