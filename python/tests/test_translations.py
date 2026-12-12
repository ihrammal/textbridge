"""Every text passed to tr() or menu_label() must have an Arabic translation."""

import ast
import json
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "textbridge"
ARABIC = json.loads((PACKAGE / "resources" / "ar.json").read_text(encoding="utf-8-sig"))

# Names of translated texts that are built from several literals, or that are the same in both languages.
SAME_IN_BOTH = {"TextBridge", "PaddleOCR", "OpenAI", "Gemini", "Groq"}


def used_texts() -> dict[str, str]:
    found: dict[str, str] = {}
    for path in PACKAGE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) in ("tr", "menu_label"):
                if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    found[node.args[0].value] = f"{path.name}:{node.lineno}"
    return found


class TranslationTests(unittest.TestCase):
    def test_every_text_has_an_arabic_translation(self):
        missing = {text: where for text, where in used_texts().items() if text not in ARABIC and text not in SAME_IN_BOTH}
        self.assertEqual(missing, {}, "Add these texts to textbridge/resources/ar.json")

    def test_placeholders_match(self):
        for text, where in used_texts().items():
            if text in ARABIC:
                for placeholder in ("{0}", "{1}", "{2}"):
                    self.assertEqual(placeholder in text, placeholder in ARABIC[text], f"{where}: {text}")

    def test_arabic_texts_are_arabic(self):
        for text in used_texts():
            if text in ARABIC:
                self.assertTrue(any("؀" <= c <= "ۿ" for c in ARABIC[text]), text)


if __name__ == "__main__":
    unittest.main()
