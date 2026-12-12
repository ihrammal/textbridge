"""Optional AI image descriptions using the customer's own provider account.

This module is provider-independent. It talks to OpenAI-compatible chat completions endpoints
(OpenAI and Groq) and to Google Gemini's generateContent endpoint. The call happens only when the
caller passes consent=True; the dialog asks for that consent in plain language every time the key
is first used. Offline OCR never imports or calls this module.

Provider keys live in Windows Credential Manager (see credentials.py), never in settings, logs,
exports or diagnostics.
"""

from __future__ import annotations

import base64
import io
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .cancellation import CancellationToken
from ..i18n import tr

DETAILS = (("short", "Short"), ("standard", "Standard"), ("detailed", "Detailed"))
LANGUAGES = (("en", "English"), ("ar", "Arabic"), ("fr", "French"))
MAX_IMAGE_EDGE = 1600

# Both Groq and OpenAI use the same /chat/completions shape. Gemini has its own.
PROVIDERS = {
    "OpenAI": {"kind": "openai", "base": "https://api.openai.com/v1", "model": "gpt-4o"},
    "Groq": {"kind": "openai", "base": "https://api.groq.com/openai/v1",
             "model": "meta-llama/llama-4-scout-17b-16e-instruct"},
    "Gemini": {"kind": "gemini", "base": "https://generativelanguage.googleapis.com/v1beta",
               "model": "gemini-2.0-flash"},
}

Transport = Callable[[str, dict[str, str], bytes, float], tuple[int, bytes]]


class AiError(Exception):
    """An online description could not be produced. The message never contains the API key."""


class ConsentRequired(AiError):
    """The user has not agreed to send this image to the provider."""


@dataclass(frozen=True)
class DescriptionOptions:
    provider: str = "Gemini"
    model: str = ""
    language: str = "en"
    detail: str = "standard"
    charts: bool = False
    educational: bool = False
    context: str = ""

    def resolved_model(self) -> str:
        return self.model.strip() or PROVIDERS.get(self.provider, {}).get("model", "")


def build_prompt(options: DescriptionOptions) -> str:
    language = {"ar": "Arabic", "fr": "French", "en": "English"}.get(options.language, "English")
    length = {
        "short": "one or two sentences",
        "standard": "one short paragraph",
        "detailed": "several short paragraphs, in a logical reading order",
    }.get(options.detail, "one short paragraph")
    parts = [
        f"Describe this image in {language} for a blind reader. Write {length}.",
        "Say only what is visible. Do not guess names, identities, locations, or positions that you cannot see.",
        "If the image contains text, quote only the text that is clearly readable and say that it is text in the image.",
    ]
    if options.charts:
        parts.append("This is a chart or graph: state the chart type, the axes and units when visible, "
                     "the main trend, and the most important values. Do not invent values.")
    if options.educational:
        parts.append("This is an educational illustration: explain the concept it teaches, the labels, "
                     "and the relationship between the parts.")
    if options.context.strip():
        parts.append("Extra context supplied by the user, use it only if it matches the image: " +
                     options.context.strip()[:500])
    return "\n".join(parts)


def _prepare_image(path: Path, token: Optional[CancellationToken] = None) -> tuple[bytes, str]:
    if token is not None:
        token.raise_if_cancelled()
    try:
        from PIL import Image
    except ImportError as error:  # pragma: no cover
        raise AiError(tr("The image library is missing. Reinstall TextBridge.")) from error
    try:
        with Image.open(path) as opened:
            opened.load()
            image = opened.convert("RGB")
            scale = min(1.0, MAX_IMAGE_EDGE / max(1, max(image.width, image.height)))
            if scale < 1.0:
                image = image.resize((max(1, int(image.width * scale)), max(1, int(image.height * scale))))
            buffer = io.BytesIO()
            image.save(buffer, "JPEG", quality=88)
            return buffer.getvalue(), "image/jpeg"
    except AiError:
        raise
    except Exception as error:
        raise AiError(tr("The image could not be prepared for online description.")) from error


def _default_transport(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as error:
        return int(error.code), error.read() if error.fp else b""
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise AiError(tr("The AI service could not be reached. Check your internet connection, or use "
                         "offline OCR without descriptions.")) from error


def describe(image: Path, options: DescriptionOptions, api_key: str, consent: bool,
             transport: Optional[Transport] = None, token: Optional[CancellationToken] = None,
             timeout: float = 90.0) -> str:
    """Returns a description. Raises AiError with a message that is safe to show and copy."""
    if not consent:
        raise ConsentRequired(tr("TextBridge needs your permission before sending an image to an online "
                                 "service. Nothing was sent."))
    if not api_key.strip():
        raise AiError(tr("Enter your provider API key first. It is stored only in Windows Credential Manager."))
    provider = PROVIDERS.get(options.provider)
    if provider is None:
        raise AiError(tr("Choose a supported AI provider."))
    model = options.resolved_model()
    if not model:
        raise AiError(tr("Enter the model name for this provider."))
    if options.detail not in {value for value, _label in DETAILS}:
        raise AiError(tr("Choose a description length."))
    if options.language not in {value for value, _label in LANGUAGES}:
        raise AiError(tr("Choose a description language."))
    image_bytes, mime = _prepare_image(image, token)
    prompt = build_prompt(options)
    if provider["kind"] == "openai":
        url = provider["base"].rstrip("/") + "/chat/completions"
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": "You write accurate image descriptions for blind readers."},
                {"role": "user", "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {
                        "url": f"data:{mime};base64," + base64.b64encode(image_bytes).decode("ascii")}},
                ]},
            ],
            "temperature": 0.2,
        }
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key.strip()}"}
    else:
        url = provider["base"].rstrip("/") + f"/models/{urllib.parse.quote(model, safe='')}:generateContent"
        payload = {
            "contents": [{"parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": mime, "data": base64.b64encode(image_bytes).decode("ascii")}},
            ]}],
            "generationConfig": {"temperature": 0.2},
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
                         "Your local OCR text is unchanged."))
    if status >= 500:
        raise AiError(tr("The AI provider is temporarily unavailable. Try again later."))
    if status != 200:
        raise AiError(tr("The AI provider returned an error (HTTP {0}). Check the provider and model name.", status))
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except ValueError as error:
        raise AiError(tr("The AI provider returned an unreadable answer.")) from error
    try:
        if provider["kind"] == "openai":
            text = data["choices"][0]["message"]["content"]
            if isinstance(text, list):
                text = "".join(part.get("text", "") for part in text if isinstance(part, dict))
        else:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
    except (KeyError, IndexError, TypeError) as error:
        raise AiError(tr("The AI provider did not return a description. Your local OCR text is unchanged.")) from error
    text = str(text).strip()
    if not text:
        raise AiError(tr("The AI provider returned an empty description."))
    return text


def redact(text: str, api_key: str) -> str:
    """Removes a key from any text before it could be shown in a log or a report."""
    if not api_key:
        return text
    return str(text).replace(api_key, "[hidden]")
