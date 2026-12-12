"""English/Arabic parity for help, shortcuts, choice lists and the author's contact details."""

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from textbridge import i18n  # noqa: E402

PYTHON = Path(__file__).resolve().parent.parent
ROOT = PYTHON.parent
HELP = ROOT / "help"
MAIN_FRAME = PYTHON / "textbridge" / "ui" / "main_frame.py"

CURRENT_CONTACTS = (
    "iman.rammal@gmail.com",
    "https://www.youtube.com/@ihrammal",
    "https://t.me/ihrammal",
    "https://www.facebook.com/sawaaccess",
    "https://x.com/ihrammal",
    "https://www.tiktok.com/@ihrammal",
)
RETIRED_CONTACTS = (
    re.compile(r"linkedin\.com/in/imanrammal", re.I),
    re.compile(r"facebook\.com/pretty\.ammoona", re.I),
    re.compile(r"instagram\.com/rammal_iman", re.I),
    re.compile(r"x\.com/imanrammal", re.I),
    re.compile(r"twitter\.com/imanrammal", re.I),
    re.compile(r"youtube\.com/@welcome2sawa", re.I),
    re.compile(r"t\.me/imansawa", re.I),
    re.compile(r"(?<!www\.)tiktok\.com/ihrammal", re.I),
    re.compile(r"\+974"),
)


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def _shipped_text_files():
    yield from (ROOT / name for name in ("README.md", "LICENSE", "USER_MANUAL.md", "USER_MANUAL.ar.md"))
    yield from HELP.rglob("*.html")
    yield ROOT / "build" / "TextBridge.iss"
    yield from (PYTHON / "textbridge").rglob("*.py")
    yield PYTHON / "textbridge" / "resources" / "ar.json"


class HelpPairTests(unittest.TestCase):
    def test_every_help_page_has_an_arabic_twin_laid_out_right_to_left(self):
        english = sorted(page.name for page in HELP.glob("*.html"))
        arabic = sorted(page.name for page in (HELP / "ar").glob("*.html"))
        self.assertEqual(english, arabic)
        for name in english:
            with self.subTest(page=name):
                en, ar = _text(HELP / name), _text(HELP / "ar" / name)
                self.assertIn('<html lang="en" dir="ltr">', en)
                self.assertIn('<html lang="ar" dir="rtl">', ar)
                self.assertIn(f'href="ar/{name}"', en)
                self.assertIn(f'href="../{name}"', ar)

    def test_navigation_lists_the_same_pages_in_both_languages(self):
        def nav(path):
            block = re.search(r"<nav.*?</nav>", _text(path), re.S).group(0)
            return re.findall(r'href="([^"]+)"', block)

        pages = sorted(page.name for page in HELP.glob("*.html"))
        for name in pages:
            with self.subTest(page=name):
                self.assertEqual(sorted(nav(HELP / name)), pages)
                self.assertEqual(sorted(nav(HELP / "ar" / name)), pages)


class ShortcutHelpTests(unittest.TestCase):
    def test_every_menu_shortcut_is_listed_in_both_shortcut_pages(self):
        source = MAIN_FRAME.read_text(encoding="utf-8")
        keys = set(re.findall(r'\\t([A-Za-z0-9+,]+)"', source))
        self.assertIn("Ctrl+O", keys)
        for page in (HELP / "shortcuts.html", HELP / "ar" / "shortcuts.html"):
            listed = set(re.findall(r"<kbd>([^<]+)</kbd>", _text(page)))
            with self.subTest(page=str(page.relative_to(HELP))):
                self.assertEqual(sorted(keys - listed), [])


class ContactTests(unittest.TestCase):
    def test_no_retired_contact_details_remain(self):
        for path in _shipped_text_files():
            text = _text(path)
            for pattern in RETIRED_CONTACTS:
                with self.subTest(file=str(path.relative_to(ROOT)), pattern=pattern.pattern):
                    self.assertIsNone(pattern.search(text))

    def test_current_contact_details_are_complete(self):
        from textbridge.ui.about_dialog import build_details

        places = {
            "README.md": _text(ROOT / "README.md"),
            "USER_MANUAL.md": _text(ROOT / "USER_MANUAL.md"),
            "USER_MANUAL.ar.md": _text(ROOT / "USER_MANUAL.ar.md"),
            "help/contact.html": _text(HELP / "contact.html"),
            "help/ar/contact.html": _text(HELP / "ar" / "contact.html"),
        }
        try:
            for language in ("en", "ar"):
                i18n.configure(language)
                places[f"About ({language})"] = build_details()
        finally:
            i18n.configure("en")
        for place, text in places.items():
            for contact in CURRENT_CONTACTS:
                with self.subTest(place=place, contact=contact):
                    self.assertIn(contact, text)


class ArabicLabelTests(unittest.TestCase):
    def tearDown(self):
        i18n.configure("en")

    def test_choice_tables_are_translated(self):
        from textbridge import appearance
        from textbridge.services import ai_descriptions, translation
        from textbridge.ui import pro_dialogs, settings_dialogs

        tables = (settings_dialogs.LANGUAGE_CHOICES, settings_dialogs.DOCUMENT_LANGUAGES,
                  settings_dialogs.ENGINES, settings_dialogs.MODES, settings_dialogs.PROGRESS_CHOICES,
                  appearance.CONTRASTS, pro_dialogs._FORMATS, translation.LANGUAGES, translation.MODES,
                  ai_descriptions.LANGUAGES, ai_descriptions.DETAILS)
        brand_names = {"PaddleOCR", "OpenAI", "Gemini", "Groq", "HTML", "Markdown"}
        i18n.configure("ar")
        for table in tables:
            for _value, label in table:
                if label in brand_names:
                    continue
                with self.subTest(label=label):
                    self.assertNotEqual(i18n.tr(label), label)

    def test_status_kind_and_issue_labels_are_readable_in_both_languages(self):
        from textbridge.services import proofreading
        from textbridge.services.batch import status_label
        from textbridge.ui.pro_dialogs import _BLOCK_KINDS, _block_kind_label

        kinds = (proofreading.LOW_CONFIDENCE, proofreading.NUMBER, proofreading.PUNCTUATION,
                 proofreading.ARABIC, proofreading.REPEATED, proofreading.BRACKET,
                 proofreading.DICTIONARY)
        statuses = ("Waiting", "Working", "Retrying", "Done", "Failed", "Stopped")
        i18n.configure("en")
        self.assertEqual(proofreading.kind_label(proofreading.LOW_CONFIDENCE), "Low confidence")
        self.assertEqual(_block_kind_label("ListItem"), "List item")
        i18n.configure("ar")
        arabic = re.compile("[؀-ۿ]")
        for label in [proofreading.kind_label(kind) for kind in kinds] + \
                     [status_label(status) for status in statuses] + \
                     [_block_kind_label(kind) for kind in _BLOCK_KINDS]:
            with self.subTest(label=label):
                self.assertRegex(label, arabic)

    def test_service_messages_follow_the_interface_language(self):
        from textbridge.services import proofreading

        issues = proofreading.analyze("the the (1O0")
        i18n.configure("ar")
        arabic_issues = proofreading.analyze("the the (1O0")
        self.assertEqual(len(issues), len(arabic_issues))
        for issue in arabic_issues:
            self.assertRegex(issue.message, "[؀-ۿ]")
        self.assertRegex(proofreading.summary_text(arabic_issues), "[؀-ۿ]")


if __name__ == "__main__":
    unittest.main()
