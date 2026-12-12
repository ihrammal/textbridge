"""Messages for recognition and start/stop, in English, Arabic and French.

The message language is chosen separately from the interface language and from the document
language, as in the C# version.
"""

from __future__ import annotations

import ctypes

_MESSAGES: dict[str, dict[str, str]] = {
    "welcome": {
        "ar": "مرحباً بك في TextBridge من إيمان رمال",
        "fr": "Bienvenue dans TextBridge, par Iman Rammal",
        "en": "Welcome to TextBridge by Iman Rammal",
    },
    "goodbye": {
        "ar": "شكراً لاستخدامك البرنامج. إلى اللقاء.",
        "fr": "Merci d’avoir utilisé mon programme. Au revoir.",
        "en": "Thank you for using my program. Goodbye.",
    },
    "started": {"ar": "بدأ التعرف على النص.", "fr": "Reconnaissance démarrée.", "en": "Recognition started."},
    "complete": {"ar": "اكتمل التعرف على النص.", "fr": "Reconnaissance terminée.", "en": "Recognition complete."},
    "noText": {
        "ar": "لم يُستخرج أي نص. جرّب صورة أوضح أو لغة مستند مختلفة.",
        "fr": "Aucun texte reconnu. Essayez une image plus nette ou une autre langue de document.",
        "en": "No text was recognized. Try a clearer image or a different document language.",
    },
    "failed": {"ar": "تعذر التعرف على النص.", "fr": "Échec de la reconnaissance.", "en": "Recognition failed."},
    "openFirst": {
        "ar": "افتح ملف PDF أو صورة أولاً.",
        "fr": "Ouvrez d’abord un PDF ou une image.",
        "en": "Open a PDF or image file first.",
    },
    "unsaved": {
        "ar": "هل تريد حفظ النص قبل المتابعة؟ اختر لا لتجاهل التغييرات، أو إلغاء لمواصلة العمل.",
        "fr": "Enregistrer le texte avant de continuer ? Choisissez Non pour abandonner les modifications, ou Annuler pour continuer à travailler.",
        "en": "Save the recognized text before continuing? Choose No to discard unsaved text, or Cancel to keep working.",
    },
}


def language(value: str | None) -> str:
    """Resolves "ar", "en" or "fr"; anything else follows the Windows display language."""
    if value in ("ar", "en", "fr"):
        return value  # type: ignore[return-value]
    try:
        primary = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
    except (AttributeError, OSError):
        return "en"
    return {0x01: "ar", 0x0C: "fr"}.get(primary, "en")


def get(key: str, message_language: str | None) -> str:
    return _MESSAGES[key][language(message_language)]
