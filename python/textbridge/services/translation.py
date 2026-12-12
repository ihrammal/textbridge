"""Optional translation between Arabic, English and French.

Translation is deliberately separate from OCR and from correction. It never edits the source
text: the caller chooses whether to save only the translation, only the original, or both in
clearly labelled sections. The online call happens only with an explicit consent flag, using the
customer's own provider key.

Only configured providers are used, and image support is irrelevant here: translation needs a
text model. A model that cannot translate produces a clear error instead of a silent failure.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

from .ai_descriptions import AiError, ConsentRequired, PROVIDERS, Transport, _default_transport
from .cancellation import CancellationToken
from .language import detect_language
from ..i18n import tr

LANGUAGES = (("ar", "Arabic"), ("en", "English"), ("fr", "French"))
LANGUAGE_NAMES = {code: name for code, name in LANGUAGES}
MODES = (("original", "Original document only"),
         ("translated", "Translated document only"),
         ("both", "Original and translation in separate sections"))
MAX_CHUNK_CHARS = 2400


@dataclass(frozen=True)
class TranslationOptions:
    provider: str = "Gemini"
    model: str = ""
    source_language: str = "auto"
    target_language: str = "en"
    chunk_chars: int = MAX_CHUNK_CHARS
    keep_paragraphs: bool = True

    def resolved_model(self) -> str:
        return self.model.strip() or PROVIDERS.get(self.provider, {}).get("model", "")


@dataclass(frozen=True)
class TranslationResult:
    text: str
    source_language: str
    target_language: str
    chunks: int
    provider: str


def normalize_pair(source: str, target: str) -> tuple[str, str]:
    """Validates a language pair and returns it in normalized form."""
    source = (source or "auto").lower()
    target = (target or "").lower()
    if source not in ("auto", "ar", "en", "fr"):
        raise AiError(tr("Choose Arabic, English, French, or automatic detection as the source language."))
    if target not in ("ar", "en", "fr"):
        raise AiError(tr("Choose Arabic, English or French as the translation language."))
    if source != "auto" and source == target:
        raise AiError(tr("The source and translation languages are the same."))
    return source, target


def resolve_source(text: str, source: str) -> str:
    if source != "auto":
        return source
    detected = detect_language(text[:4000])
    if detected == "unknown":
        raise AiError(tr("The source language could not be detected. Choose Arabic, English or French "
                         "explicitly."))
    return detected


def build_prompt(source_name: str, target_name: str, text: str) -> str:
    return (
        f"Translate the following text from {source_name} to {target_name}.\n"
        "Return only the translation. Do not explain, summarize, add headings, or repeat the "
        "source. Preserve paragraph breaks, list structure, numbers, dates, names and punctuation. "
        "If a word is unclear, translate it as written rather than inventing a meaning.\n\n"
        f"Text to translate:\n{text}"
    )


def split_chunks(text: str, limit: int = MAX_CHUNK_CHARS) -> list[str]:
    """Splits text at paragraph, then sentence, then word boundaries without losing characters."""
    limit = max(200, int(limit))
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    cursor = 0
    while cursor < len(text):
        end = min(len(text), cursor + limit)
        if end < len(text):
            for pattern in ("\n\n", "\n", ". ", "\u060c ", "; ", " "):
                cut = text.rfind(pattern, cursor + limit // 3, end)
                if cut > cursor:
                    end = cut + len(pattern)
                    break
        chunks.append(text[cursor:end])
        cursor = end
    return [chunk for chunk in chunks if chunk]


def _clean_answer(answer: str, source: str) -> str:
    text = str(answer).strip()
    if text.startswith("```"):
        text = re.sub(r"^```[A-Za-z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    # Some providers repeat the prompt label despite instructions.
    for prefix in ("Translation:", "Translated text:", "الترجمة:", "Traduction :"):
        if text.startswith(prefix):
            text = text[len(prefix):].lstrip()
    if not text:
        raise AiError(tr("The translation provider returned an empty answer. Your original text is "
                         "unchanged."))
    return text


def _call_provider(provider: dict, model: str, prompt: str, api_key: str, transport: Transport,
                   token: Optional[CancellationToken], timeout: float) -> str:
    if provider["kind"] == "openai":
        url = provider["base"].rstrip("/") + "/chat/completions"
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": "You are a careful professional translator."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0,
        }
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key.strip()}"}
    else:
        url = provider["base"].rstrip("/") + f"/models/{urllib.parse.quote(model, safe='')}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0},
        }
        headers = {"Content-Type": "application/json", "x-goog-api-key": api_key.strip()}
    if token is not None:
        token.raise_if_cancelled()
    status, body = transport(url, headers, json.dumps(payload).encode("utf-8"), timeout)
    if token is not None:
        token.raise_if_cancelled()
    if status in (401, 403):
        raise AiError(tr("The translation provider refused the API key. Check the key in your provider "
                         "account. Your original text is unchanged."))
    if status == 429:
        raise AiError(tr("The translation provider's quota or rate limit was reached. Wait, or check "
                         "your provider plan. Your original text is unchanged."))
    if status >= 500:
        raise AiError(tr("The translation provider is temporarily unavailable. Try again later."))
    if status != 200:
        raise AiError(tr("The translation provider returned an error (HTTP {0}). Check the provider and "
                         "model name.", status))
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except ValueError as error:
        raise AiError(tr("The translation provider returned an unreadable answer.")) from error
    try:
        if provider["kind"] == "openai":
            answer = data["choices"][0]["message"]["content"]
            if isinstance(answer, list):
                answer = "".join(part.get("text", "") for part in answer if isinstance(part, dict))
        else:
            parts = data["candidates"][0]["content"]["parts"]
            answer = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
    except (KeyError, IndexError, TypeError) as error:
        raise AiError(tr("The translation provider did not return a translation. Your original text "
                         "is unchanged.")) from error
    return str(answer)


def translate(text: str, options: TranslationOptions, api_key: str, consent: bool,
              transport: Optional[Transport] = None, token: Optional[CancellationToken] = None,
              timeout: float = 120.0) -> TranslationResult:
    """Translates text after explicit consent. The caller must still show the result for review."""
    if not consent:
        raise ConsentRequired(tr("TextBridge needs your permission before sending document text to an "
                                 "online translation service. Nothing was sent."))
    if not text.strip():
        raise AiError(tr("There is no text to translate."))
    if not api_key.strip():
        raise AiError(tr("Enter your provider API key first. It is stored only in Windows Credential "
                         "Manager."))
    provider = PROVIDERS.get(options.provider)
    if provider is None:
        raise AiError(tr("Choose a supported translation provider."))
    model = options.resolved_model()
    if not model:
        raise AiError(tr("Enter the model name for this provider."))
    source, target = normalize_pair(options.source_language, options.target_language)
    source = resolve_source(text, source)
    if source == target:
        raise AiError(tr("The source and translation languages are the same."))
    source_name = LANGUAGE_NAMES[source]
    target_name = LANGUAGE_NAMES[target]
    chunks = split_chunks(text, options.chunk_chars)
    answers: list[str] = []
    for chunk in chunks:
        prompt = build_prompt(source_name, target_name, chunk)
        answer = _call_provider(provider, model, prompt, api_key, transport or _default_transport,
                                token, timeout)
        answers.append(_clean_answer(answer, chunk))
    # The separator mirrors how the source was split. Paragraphs stay separate; a chunk split at
    # a newline keeps a newline, so the translation remains readable.
    translated = ""
    for index, answer in enumerate(answers):
        if index:
            previous = chunks[index - 1]
            translated += "\n\n" if previous.endswith("\n\n") else (
                "\n" if previous.endswith("\n") else " ")
        translated += answer
    return TranslationResult(translated.strip(), source, target, len(chunks), options.provider)


def bilingual_text(original: str, translated: str, mode: str, source_language: str = "ar",
                   target_language: str = "en") -> str:
    """Returns the chosen export form. The original is never replaced in the editor by this call."""
    source_name = LANGUAGE_NAMES.get(source_language, source_language)
    target_name = LANGUAGE_NAMES.get(target_language, target_language)
    mode = mode if mode in {value for value, _label in MODES} else "both"
    original = original.strip()
    translated = translated.strip()
    if mode == "original":
        return original + ("\n" if original else "")
    if mode == "translated":
        return translated + ("\n" if translated else "")
    return (tr("--- Original ({0}) ---", tr(source_name)) + f"\n{original}\n\n" +
            tr("--- Translation ({0}) ---", tr(target_name)) + f"\n{translated}\n")


def review_lines(original: str, translated: str) -> list[str]:
    """Short side-by-side review lines for the accessible review list."""
    left = [line for line in original.splitlines() if line.strip()]
    right = [line for line in translated.splitlines() if line.strip()]
    lines: list[str] = []
    for number in range(max(len(left), len(right))):
        source = left[number] if number < len(left) else ""
        target = right[number] if number < len(right) else ""
        lines.append(tr("Line {0}. Original: {1} Translation: {2}", number + 1, source, target))
    return lines


def redact(text: str, api_key: str) -> str:
    """Removes a key from any text before it could be logged or shown."""
    if not api_key:
        return text
    return str(text).replace(api_key, "[hidden]")
