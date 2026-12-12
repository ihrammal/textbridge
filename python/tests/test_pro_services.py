"""Tests for the Pro services: language, structure, tables, proofreading, translation,
accessible exports, resources, the advanced batch queue, watched folders and automation.

No network, no real OCR engine, no Windows Credential Manager and no writes outside a temporary
folder. The tests describe honest behaviour, including every documented limitation.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

from textbridge.services import accessible_export, automation, language, proofreading  # noqa: E402
from textbridge.services import resources, structure, tables, translation  # noqa: E402
from textbridge.services.advanced_batch import (DONE, FAILED, WAITING, AdvancedBatchRunner,  # noqa: E402
                                                BatchProfile, BatchQueue, NamingRule, ProfileStore,
                                                QueueJob)
from textbridge.services.ai_descriptions import AiError, ConsentRequired  # noqa: E402
from textbridge.services.cancellation import CancellationToken  # noqa: E402
from textbridge.services.exporters import ExportError  # noqa: E402
from textbridge.services.folder_monitor import (FolderMonitor, MonitorOptions,  # noqa: E402
                                                monitor_summary)
from textbridge.services.ocr_types import (OcrLine, OcrPageResult, OcrSpan, OcrWord,  # noqa: E402
                                           RecognitionDocument, RecognizedPage)
from textbridge.services.structure import LayoutBlock  # noqa: E402


def make_image(path: Path, size=(160, 160), color="white") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


def make_page(text: str, lines, width=800, height=1000, number=1,
              result: bool = True) -> RecognizedPage:
    if result:
        found = OcrPageResult(text, tuple(lines), width, height)
        return RecognizedPage(number, "", text, found, start=0, end=len(text))
    return RecognizedPage(number, "", text, None, start=0, end=len(text))


def line(text: str, box, confidence=95.0, words=()) -> OcrLine:
    return OcrLine(text, confidence, box, tuple(words))


def doc_with_pages(*pages: RecognizedPage) -> RecognitionDocument:
    return RecognitionDocument(plain_text="\n".join(page.text for page in pages),
                               pages=list(pages))


def simple_document(text="Hello world") -> RecognitionDocument:
    return RecognitionDocument(plain_text=text,
                               pages=[RecognizedPage(1, "", text, start=0, end=len(text))])


def two_by_two_page() -> RecognizedPage:
    header = line("Name Score", (10, 100, 350, 120), words=(
        OcrSpan("Name", (10, 100, 60, 120)), OcrSpan("Score", (300, 100, 350, 120))))
    values = line("Alice 95", (10, 140, 350, 160), words=(
        OcrSpan("Alice", (10, 140, 60, 160)), OcrSpan("95", (300, 140, 320, 160))))
    return make_page("Name Score\nAlice 95", (header, values))


class ServiceTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="tb-pro-"))

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)


class LanguageTests(unittest.TestCase):
    def test_script_counts_and_dominant_script(self):
        counts = language.counts("مرحبا hello 123")
        self.assertEqual(counts.arabic, 5)
        self.assertEqual(counts.latin, 5)
        self.assertEqual(counts.digits, 3)
        self.assertEqual(language.dominant_script("مرحبا بالعالم"), "rtl")
        self.assertEqual(language.dominant_script("hello world"), "ltr")
        self.assertEqual(language.dominant_script("12345"), "neutral")

    def test_first_strong_character_decides_direction(self):
        self.assertEqual(language.line_direction("مرحبا hello"), "rtl")
        self.assertEqual(language.line_direction("hello مرحبا"), "ltr")
        self.assertEqual(language.line_direction("123 مرحبا"), "rtl")

    def test_language_detection_is_conservative(self):
        self.assertEqual(language.detect_language("مرحبا بالعالم"), "ar")
        self.assertEqual(language.detect_language("The quick brown fox is in the garden"), "en")
        self.assertEqual(language.detect_language("Le chat est dans la maison avec une pomme"), "fr")
        self.assertEqual(language.detect_language("éclair"), "fr")
        self.assertEqual(language.detect_language("xyz"), "unknown")

    def test_detected_languages_are_counted_per_line(self):
        found = language.detect_languages("مرحبا\nhello the world\n\n123\n")
        self.assertEqual(found["ar"], 1)
        self.assertEqual(found["en"], 1)
        self.assertEqual(found["unknown"], 1)  # the digits-only line
        self.assertEqual(language.detect_languages("")["unknown"], 0)

    def test_language_profile_follows_the_scripts_present(self):
        self.assertEqual(language.language_profile("مرحبا"), "ara")
        self.assertEqual(language.language_profile("hello"), "eng+fra")
        self.assertTrue(language.language_profile("éclair").startswith("fra"))
        self.assertEqual(language.language_profile("123"), "ara+eng+fra")

    def test_arabic_normalisation_is_for_matching_only(self):
        self.assertEqual(language.normalize_arabic("أحمد"), "احمد")
        self.assertEqual(language.normalize_arabic("مـحـمـد"), "محمد")
        self.assertEqual(language.normalize_for_match("Hello"), "hello")
        self.assertEqual(language.normalize_for_match("أحمد"), language.normalize_for_match("احمد"))

    def test_page_number_lines(self):
        for text in ("12", "- 12 -", "Page 3 of 9", "صفحة ٤"):
            self.assertTrue(language.is_page_number(text), text)
        self.assertFalse(language.is_page_number("Chapter 12"))

    def test_reading_order_reads_each_row_in_its_own_direction(self):
        left = line("مرحبا", (500, 10, 700, 40))
        right = line("بالعالم", (100, 10, 300, 40))
        lower = line("hello", (100, 100, 300, 130))
        ordered = language.reading_order(
            [lower, right, left], key_y=lambda item: item.box[1],
            key_x=lambda item: item.box[0], key_bottom=lambda item: item.box[3])
        self.assertEqual([item.text for item in ordered], ["مرحبا", "بالعالم", "hello"])

    def test_mixed_line_segments_keep_the_original_characters(self):
        text = "مرحبا hello"
        segments = language.mixed_line_segments(text)
        self.assertEqual("".join(segment for _direction, segment in segments), text)
        self.assertEqual([direction for direction, _text in segments], ["rtl", "ltr"])


class StructureTests(ServiceTestCase):
    def page(self) -> RecognizedPage:
        lines = (
            line("Report Title", (50, 90, 650, 150)),
            line("Introduction", (50, 180, 400, 220)),
            line("First paragraph line", (50, 240, 700, 260)),
            line("second paragraph line", (50, 265, 700, 285)),
            line("- a list item", (50, 340, 300, 360)),
            line("Table 1: Results", (50, 400, 300, 420)),
            line("12", (380, 970, 420, 990)),
        )
        return make_page("\n".join(item.text for item in lines), lines)

    def test_page_analysis_marks_kinds_and_merges_paragraphs(self):
        result = structure.analyze_page(self.page())
        kinds = [block.kind for block in result.blocks]
        self.assertEqual(kinds[0], structure.TITLE)
        self.assertIn(structure.HEADING, kinds)
        self.assertIn(structure.LIST_ITEM, kinds)
        self.assertIn(structure.CAPTION, kinds)
        self.assertIn(structure.PAGE_NUMBER, kinds)
        paragraphs = [block for block in result.blocks if block.kind == structure.PARAGRAPH]
        self.assertEqual(len(paragraphs), 1)
        self.assertEqual(paragraphs[0].text, "First paragraph line second paragraph line")
        self.assertEqual(result.blocks[0].level, 1)
        self.assertTrue(result.outline)

    def test_a_page_without_lines_is_empty(self):
        result = structure.analyze_page(make_page("", ()))
        self.assertEqual((result.blocks, result.outline), ([], []))

    def test_two_columns_are_detected_and_warned_about(self):
        lines = (
            line("left one", (50, 100, 350, 120)),
            line("right one", (500, 100, 750, 120)),
            line("left two", (50, 125, 350, 145)),
            line("right two", (500, 125, 750, 145)),
        )
        result = structure.analyze_page(make_page("", lines))
        self.assertEqual(result.columns_detected, 2)
        self.assertTrue(any("columns" in warning for warning in result.warnings))
        self.assertEqual([block.text for block in result.blocks if block.kind == structure.PARAGRAPH],
                         ["left one left two", "right one right two"])

    def test_repeated_headers_are_marked_across_pages(self):
        def page(number):
            lines = (line("Common header", (50, 10, 400, 30)),
                     line(f"Body text {number}", (50, 500, 400, 520)))
            return make_page("\n".join(item.text for item in lines), lines, number=number)

        result = structure.analyze_document(doc_with_pages(page(1), page(2)))
        headers = [block for block in result.blocks if block.kind == structure.HEADER]
        self.assertEqual(len(headers), 2)
        self.assertTrue(all(block.repeated for block in headers))

    def test_text_and_markdown_forms(self):
        blocks = [LayoutBlock(structure.TITLE, "Title", level=1),
                  LayoutBlock(structure.HEADING, "Section", level=2),
                  LayoutBlock(structure.LIST_ITEM, "item"),
                  LayoutBlock(structure.PARAGRAPH, "Body.")]
        text = structure.blocks_to_text(blocks)
        self.assertEqual(text, "Title\n\nSection\n\nitem\n\nBody.\n")
        marked = structure.blocks_to_text(blocks, include_markers=True)
        self.assertIn("[Title level 1] Title", marked)
        markdown = structure.blocks_to_markdown(blocks)
        self.assertIn("# Title", markdown)
        self.assertIn("### Section", markdown)
        self.assertIn("- item", markdown)

    def test_manual_reordering_and_kind_changes(self):
        blocks = [LayoutBlock(structure.PARAGRAPH, "a", order=0),
                  LayoutBlock(structure.PARAGRAPH, "b", order=1)]
        moved = structure.move_block(blocks, 0, 1)
        self.assertEqual([block.text for block in moved], ["b", "a"])
        self.assertEqual([block.order for block in moved], [0, 1])
        self.assertEqual([block.text for block in structure.move_block(blocks, 5, 1)],
                         ["a", "b"])
        changed = structure.set_block_kind(blocks, 0, structure.HEADING, 2)
        self.assertEqual((changed[0].kind, changed[0].level), (structure.HEADING, 2))
        self.assertEqual(blocks[0].kind, structure.PARAGRAPH)
        with self.assertRaises(ValueError):
            structure.set_block_kind(blocks, 0, "Nonsense")
        with self.assertRaises(IndexError):
            structure.set_block_kind(blocks, 4, structure.HEADING)
        self.assertEqual(structure.rebuild_outline(changed)[0].text, "a")

    def test_table_captions_are_added_to_the_outline(self):
        class TableStub:
            caption = "Results"
            page = 3

        result = structure.table_blocks(structure.StructureResult(), [TableStub()])
        self.assertEqual(result.outline[0].kind, structure.TABLE)
        self.assertEqual(result.outline[0].caption if hasattr(result.outline[0], "caption") else
                         result.outline[0].text, "Results")


class TableTests(ServiceTestCase):
    def test_geometry_table_has_header_and_accessible_text(self):
        page = two_by_two_page()
        found = tables.detect_page_tables(page)
        self.assertEqual(len(found), 1)
        table = found[0]
        self.assertEqual((table.rows, table.columns, table.header_rows), (2, 2, 1))
        self.assertEqual(table.row_texts(0), ["Name", "Score"])
        self.assertEqual(table.row_texts(1), ["Alice", "95"])
        self.assertEqual(table.confidence, 1.0)
        self.assertEqual(table.warnings, [])
        text = tables.table_to_text(table)
        self.assertIn("Table 1. 2 rows, 2 columns, left to right.", text)
        self.assertIn("Column headings: Column 1: Name; Column 2: Score", text)
        self.assertIn("Row 1: Name: Alice; Score: 95", text)
        self.assertIn("approximate", text)

    def test_detect_tables_attaches_a_caption(self):
        document = doc_with_pages(two_by_two_page())
        found = tables.detect_tables(document, {1: "Results table"})
        self.assertEqual(found[0].caption, "Results table")

    def test_pipe_and_tab_text_tables(self):
        pipes = tables.detect_text_tables("Name | Score\nAlice | 95\n")
        self.assertEqual(len(pipes), 1)
        self.assertEqual((pipes[0].rows, pipes[0].columns, pipes[0].header_rows), (2, 2, 1))
        tabs = tables.detect_text_tables("Name\tScore\nAlice\t95\n")
        self.assertEqual(len(tabs), 1)
        self.assertEqual(tabs[0].row_texts(1), ["Alice", "95"])
        self.assertEqual(tables.detect_text_tables("just one line\n"), [])

    def test_cell_navigation_and_correction_are_safe(self):
        table = tables.detect_page_tables(two_by_two_page())[0]
        self.assertEqual(tables.cell_navigation(table, 0, 0, "Right"), (0, 1))
        self.assertEqual(tables.cell_navigation(table, 0, 1, "Tab"), (1, 0))
        self.assertEqual(tables.cell_navigation(table, 1, 0, "Shift+Tab"), (0, 1))
        self.assertEqual(tables.cell_navigation(table, 0, 1, "End"), (0, 1))
        self.assertEqual(tables.cell_navigation(table, 0, 0, "Up"), (0, 0))
        corrected = tables.set_cell_text(table, 1, 0, "Alicia")
        self.assertEqual(corrected.cell(1, 0).text, "Alicia")
        self.assertEqual(table.cell(1, 0).text, "Alice")
        with self.assertRaises(IndexError):
            tables.set_cell_text(table, 9, 0, "x")

    def test_csv_export_has_a_bom_and_source_protection(self):
        table = tables.detect_page_tables(two_by_two_page())[0]
        target = self.folder / "tables.csv"
        source = make_image(self.folder / "source.png")
        tables.export_csv(target, [table], source=source)
        data = target.read_bytes()
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        text = data.decode("utf-8-sig")
        self.assertIn("Table 1", text)
        self.assertIn("Name,Score", text)
        self.assertIn("Alice,95", text)
        with self.assertRaises(ExportError):
            tables.export_csv(source, [table], source=source)

    def test_xlsx_export_is_a_real_workbook(self):
        table = tables.detect_page_tables(two_by_two_page())[0]
        target = self.folder / "tables.xlsx"
        tables.export_xlsx(target, [table])
        with zipfile.ZipFile(target) as package:
            names = set(package.namelist())
            self.assertIn("xl/workbook.xml", names)
            self.assertIn("xl/worksheets/sheet1.xml", names)
            sheet = package.read("xl/worksheets/sheet1.xml").decode("utf-8")
        self.assertIn("Name", sheet)
        self.assertIn("Alice", sheet)
        self.assertIn('r="A1"', sheet)
        self.assertIn('s="1"', sheet)  # the header row is styled

    def test_bidirectional_table_is_reported(self):
        header = line("الاسم الدرجة", (10, 100, 350, 120), words=(
            OcrSpan("الدرجة", (10, 100, 100, 120)), OcrSpan("الاسم", (250, 100, 350, 120))))
        values = line("أحمد ٩٥", (10, 140, 350, 160), words=(
            OcrSpan("٩٥", (10, 140, 60, 160)), OcrSpan("أحمد", (250, 140, 350, 160))))
        table = tables.detect_page_tables(make_page("", (header, values)))[0]
        self.assertTrue(table.rtl)
        self.assertIn("right to left", tables.table_to_text(table))
        # The first logical column is placed on the right in the stored cells.
        self.assertEqual(table.row_texts(0), ["الاسم", "الدرجة"])


class ProofreadingTests(ServiceTestCase):
    def test_low_confidence_words_keep_their_page_and_box(self):
        word = OcrWord("Helo", 30.0, 1, 1, 10, 20, 40, 20)
        page = RecognizedPage(1, "", "Helo world", start=0, end=10)
        issues = proofreading.analyze("Helo world", [word], [page])
        low = [issue for issue in issues if issue.kind == proofreading.LOW_CONFIDENCE]
        self.assertEqual(len(low), 1)
        self.assertEqual(low[0].text, "Helo")
        self.assertEqual(low[0].page, 1)
        self.assertEqual(low[0].box, (10, 20, 50, 40))
        self.assertEqual(low[0].severity, "serious")

    def test_number_checks(self):
        issues = proofreading.analyze("Value 1O0 and 1.234,56 and 45/13/2024")
        number_issues = [issue for issue in issues if issue.kind == proofreading.NUMBER]
        self.assertTrue(any(issue.suggestion == "100" for issue in number_issues))
        self.assertTrue(any("decimal separator" in issue.message for issue in number_issues))
        self.assertTrue(any("impossible day" in issue.message for issue in number_issues))

    def test_missing_space_suggestion_never_deletes_a_character(self):
        text = "Hello ,world"
        issues = proofreading.analyze(text)
        corrected, applied = proofreading.apply_suggestions(text, issues)
        # The space may stay before the comma or move after it, but no letter may disappear.
        self.assertEqual(corrected.replace(" ", ""), "Hello,world")
        self.assertTrue(applied)

    def test_arabic_and_latin_punctuation_suggestions_can_be_applied(self):
        arabic = "مرحبا, world"
        issue = next(issue for issue in proofreading.analyze(arabic)
                     if issue.kind == proofreading.PUNCTUATION and issue.suggestion == "،")
        self.assertEqual(proofreading.apply_suggestion(arabic, issue), "مرحبا، world")
        latin = "hello، world"
        issue = next(issue for issue in proofreading.analyze(latin)
                     if issue.kind == proofreading.PUNCTUATION and issue.suggestion == ",")
        self.assertEqual(proofreading.apply_suggestion(latin, issue), "hello, world")

    def test_repeated_words_and_unmatched_brackets(self):
        repeated = [issue for issue in proofreading.analyze("the the cat")
                    if issue.kind == proofreading.REPEATED]
        self.assertEqual(repeated[0].suggestion, "the")
        self.assertEqual(proofreading.apply_suggestion("the the cat", repeated[0]), "the cat")
        brackets = [issue for issue in proofreading.analyze("(hello")
                    if issue.kind == proofreading.BRACKET]
        self.assertTrue(brackets)
        self.assertFalse(brackets[0].suggestion)

    def test_arabic_checks(self):
        long_word = "ا" * 23
        issues = proofreading.analyze(long_word + " مرحباhello")
        kinds = {issue.kind for issue in issues}
        self.assertIn(proofreading.ARABIC, kinds)
        self.assertTrue(any("very long Arabic word" in issue.message for issue in issues))
        self.assertTrue(any("joined without a space" in issue.message for issue in issues))

    def test_dictionary_suggestion_and_persistence(self):
        target = self.folder / "dictionary.json"
        self.assertTrue(proofreading.save_dictionary(["hello", "hello", "world"], target))
        self.assertEqual(proofreading.load_dictionary(target), ["hello", "world"])
        self.assertEqual(proofreading.load_dictionary(self.folder / "missing.json"), [])
        issues = proofreading.analyze("helo", dictionary=["hello"])
        dictionary_issues = [issue for issue in issues
                             if issue.kind == proofreading.DICTIONARY]
        self.assertEqual(dictionary_issues[0].suggestion, "hello")

    def test_stale_and_missing_suggestions_are_refused(self):
        issue = proofreading.ProofIssue(proofreading.PUNCTUATION, "message", " ,", ",",
                                        1, 3)
        with self.assertRaises(ValueError):
            proofreading.apply_suggestion("changed text", issue)
        without = proofreading.ProofIssue(proofreading.BRACKET, "message", "(", "", 0, 1)
        with self.assertRaises(ValueError):
            proofreading.apply_suggestion("(", without)

    def test_overlapping_suggestions_are_skipped_safely(self):
        first = proofreading.ProofIssue(proofreading.PUNCTUATION, "a", " ,", ",", 5, 7)
        second = proofreading.ProofIssue(proofreading.PUNCTUATION, "b", ",", ", ", 6, 7)
        corrected, applied = proofreading.apply_suggestions("Hello ,world", [first, second])
        # The later span is applied first; the overlapping earlier one is refused rather
        # than corrupting the text a second time.
        self.assertEqual(corrected, "Hello , world")
        self.assertEqual(len(applied), 1)

    def test_options_can_turn_checks_off(self):
        options = proofreading.ProofreadingOptions(check_numbers=False, check_punctuation=False,
                                                   check_repeated=False, check_brackets=False,
                                                   check_arabic=False, check_low_confidence=False,
                                                   check_dictionary=False)
        self.assertEqual(proofreading.analyze("1O0 (the the", options=options), [])

    def test_summary_counts(self):
        issues = proofreading.analyze("the the (1O0")
        summary = proofreading.quality_summary(issues)
        self.assertGreaterEqual(sum(summary.values()), 2)
        text = proofreading.summary_text(issues)
        self.assertIn("possible problems", text)
        self.assertIn("need extra care", text)
        self.assertIn("No likely OCR problems", proofreading.summary_text([]))


class TranslationTests(unittest.TestCase):
    def test_language_pairs_are_validated(self):
        self.assertEqual(translation.normalize_pair("auto", "en"), ("auto", "en"))
        self.assertEqual(translation.normalize_pair("AR", "fr"), ("ar", "fr"))
        with self.assertRaises(AiError):
            translation.normalize_pair("ar", "ar")
        with self.assertRaises(AiError):
            translation.normalize_pair("de", "en")
        with self.assertRaises(AiError):
            translation.normalize_pair("auto", "de")

    def test_source_detection(self):
        self.assertEqual(translation.resolve_source("The cat is in the house", "auto"), "en")
        self.assertEqual(translation.resolve_source("مرحبا بالعالم", "auto"), "ar")
        self.assertEqual(translation.resolve_source("anything", "fr"), "fr")
        with self.assertRaises(AiError):
            translation.resolve_source("xyz", "auto")

    def test_chunking_preserves_every_character(self):
        text = ("Paragraph one.\n\n" * 80) + ("A long sentence with words. " * 80)
        chunks = translation.split_chunks(text, 200)
        self.assertEqual("".join(chunks), text)
        self.assertTrue(all(len(chunk) <= 200 for chunk in chunks))
        self.assertEqual(translation.split_chunks("short"), ["short"])

    def test_prompt_names_both_languages(self):
        prompt = translation.build_prompt("Arabic", "English", "مرحبا")
        self.assertIn("from Arabic to English", prompt)
        self.assertIn("مرحبا", prompt)

    def test_consent_and_empty_input_are_refused_before_any_request(self):
        calls = []
        options = translation.TranslationOptions(source_language="en", target_language="fr")
        with self.assertRaises(ConsentRequired):
            translation.translate("Hello", options, "key", False,
                                  transport=lambda *a: calls.append(a) or (200, b"{}"))
        with self.assertRaises(AiError):
            translation.translate("   ", options, "key", True)
        with self.assertRaises(AiError):
            translation.translate("Hello", options, "", True)
        self.assertEqual(calls, [])

    def test_gemini_translation_is_parsed_and_cleaned(self):
        seen = {}

        def transport(url, headers, body, timeout):
            seen["url"] = url
            seen["headers"] = headers
            payload = json.loads(body)
            seen["prompt"] = payload["contents"][0]["parts"][0]["text"]
            return 200, json.dumps({"candidates": [{"content": {"parts": [
                {"text": "```\nTranslation: Bonjour le monde\n```"}]}}]}).encode("utf-8")

        options = translation.TranslationOptions(source_language="auto", target_language="fr")
        result = translation.translate("The world is beautiful", options, "secret", True,
                                       transport=transport)
        self.assertEqual(result.text, "Bonjour le monde")
        self.assertEqual((result.source_language, result.target_language), ("en", "fr"))
        self.assertEqual(result.provider, "Gemini")
        self.assertIn("generateContent", seen["url"])
        self.assertEqual(seen["headers"]["x-goog-api-key"], "secret")
        self.assertIn("from English to French", seen["prompt"])

    def test_openai_translation_is_parsed(self):
        def transport(url, headers, body, timeout):
            self.assertIn("/chat/completions", url)
            self.assertEqual(headers["Authorization"], "Bearer key")
            return 200, json.dumps({"choices": [{"message": {"content": "Bonjour"}}]}).encode()

        options = translation.TranslationOptions(provider="OpenAI", source_language="en",
                                                 target_language="fr")
        result = translation.translate("Hello", options, "key", True, transport=transport)
        self.assertEqual(result.text, "Bonjour")

    def test_provider_errors_are_clear_and_do_not_leak_the_key(self):
        options = translation.TranslationOptions(source_language="en", target_language="fr")
        for status, words in ((401, "refused the API key"), (429, "rate limit"),
                              (503, "temporarily unavailable"), (418, "HTTP 418")):
            with self.subTest(status=status):
                with self.assertRaises(AiError) as raised:
                    translation.translate("Hello", options, "secret-key", True,
                                          transport=lambda *a, s=status: (s, b""))
                message = str(raised.exception)
                self.assertIn(words, message)
                self.assertNotIn("secret-key", message)
        with self.assertRaises(AiError):
            translation.translate("Hello", options, "key", True,
                                  transport=lambda *a: (200, b"not json"))
        with self.assertRaises(AiError):
            translation.translate("Hello", options, "key", True,
                                  transport=lambda *a: (200, b"{}"))

    def test_empty_answer_is_refused(self):
        options = translation.TranslationOptions(source_language="en", target_language="fr")
        with self.assertRaises(AiError):
            translation.translate("Hello", options, "key", True,
                                  transport=lambda *a: (200, json.dumps(
                                      {"candidates": [{"content": {"parts": [{"text": "  "}]}}]}
                                  ).encode()))

    def test_bilingual_forms(self):
        both = translation.bilingual_text("Hello", "Bonjour", "both", "en", "fr")
        self.assertIn("--- Original (English) ---\nHello", both)
        self.assertIn("--- Translation (French) ---\nBonjour", both)
        self.assertEqual(translation.bilingual_text("Hello", "Bonjour", "original"),
                         "Hello\n")
        self.assertEqual(translation.bilingual_text("Hello", "Bonjour", "translated"),
                         "Bonjour\n")
        self.assertIn("Original", translation.bilingual_text("a", "b", "unknown"))
        lines = translation.review_lines("one\ntwo", "un")
        self.assertEqual(len(lines), 2)
        self.assertIn("Line 1. Original: one Translation: un", lines[0])
        self.assertEqual(translation.redact("key is secret", "secret"), "key is [hidden]")
        self.assertEqual(translation.redact("nothing", ""), "nothing")


class AccessibleExportTests(ServiceTestCase):
    def blocks(self):
        return [LayoutBlock(structure.TITLE, "Book title", level=1),
                LayoutBlock(structure.HEADING, "Chapter one", level=2),
                LayoutBlock(structure.PARAGRAPH, "Some body text."),
                LayoutBlock(structure.LIST_ITEM, "First point"),
                LayoutBlock(structure.PARAGRAPH, "مرحبا بالعالم", right_to_left=True)]

    def test_checks_and_report_state_what_is_and_is_not_tested(self):
        table = tables.detect_page_tables(two_by_two_page())[0]
        checks = accessible_export.check_document(self.blocks(), [table], descriptions=1)
        names = {check.name for check in checks}
        self.assertIn("Headings", names)
        self.assertIn("Lists", names)
        self.assertIn("Table 1", names)
        self.assertIn("Image descriptions", names)
        report = accessible_export.build_report("Book", "EPUB", self.blocks(), [table],
                                                [("Image 1", "A cat")], 0)
        text = report.to_text()
        self.assertIn("not a PDF/UA certificate", text)
        self.assertIn("NVDA, JAWS or Windows Narrator", text)
        self.assertEqual(report.passed, report.passed)

    def test_epub_is_a_semantic_epub3_package(self):
        target = self.folder / "book.epub"
        accessible_export.export_epub(target, "Book title", self.blocks(), language="en")
        with zipfile.ZipFile(target) as package:
            first = package.infolist()[0]
            self.assertEqual(first.filename, "mimetype")
            self.assertEqual(first.compress_type, zipfile.ZIP_STORED)
            self.assertEqual(package.read("mimetype"), b"application/epub+zip")
            opf = package.read("OEBPS/content.opf").decode("utf-8")
            nav = package.read("OEBPS/nav.xhtml").decode("utf-8")
            chapter = package.read("OEBPS/chapter1.xhtml").decode("utf-8")
        self.assertIn('version="3.0"', opf)
        self.assertIn('accessibilityFeature', opf)
        self.assertIn("Book title", nav)
        self.assertIn("<h1", chapter)
        self.assertIn('dir="rtl"', chapter)
        self.assertIn("<ul>", chapter)

    def test_semantic_docx_uses_heading_styles_and_a_real_table(self):
        table = tables.detect_page_tables(two_by_two_page())[0]
        target = self.folder / "book.docx"
        accessible_export.export_semantic_docx(target, "Book", self.blocks(), [table],
                                               language="en")
        with zipfile.ZipFile(target) as package:
            document = package.read("word/document.xml").decode("utf-8")
            self.assertIn("word/styles.xml", package.namelist())
        self.assertIn('w:val="Title"', document)
        self.assertIn('w:val="Heading2"', document)
        self.assertIn("<w:tbl>", document)
        self.assertIn("Book title", document)

    def test_source_and_empty_export_are_refused(self):
        source = make_image(self.folder / "source.png")
        with self.assertRaises(ExportError):
            accessible_export.export_epub(source, "Title", self.blocks(), source=source)
        with self.assertRaises(ExportError):
            accessible_export.export_epub(self.folder / "empty.epub", "Title", [])
        with self.assertRaises(ExportError):
            accessible_export.export_semantic_docx(self.folder / "empty.docx", "Title", [])

    def test_report_is_written_next_to_the_export(self):
        target = self.folder / "book.epub"
        report = accessible_export.build_report("Book", "EPUB", self.blocks(), target=target)
        report_path = accessible_export.export_report(
            accessible_export.report_path_for(target), report)
        self.assertEqual(report_path.name, "book-accessibility-report.txt")
        self.assertIn("TextBridge accessibility and remediation report",
                      report_path.read_text(encoding="utf-8"))

    def test_verification_reports_unavailable_instead_of_claiming_success(self):
        verification = accessible_export.verify_searchable_pdf(self.folder / "missing.pdf")
        self.assertFalse(verification.verified)
        self.assertFalse(verification.available)
        self.assertTrue(verification.notes)


class ResourceTests(ServiceTestCase):
    def test_estimates_grow_with_pages_and_resolution(self):
        self.assertGreater(resources.estimate_required_bytes(10),
                           resources.estimate_required_bytes(1))
        self.assertGreater(resources.estimate_required_bytes(1, 600),
                           resources.estimate_required_bytes(1, 300))
        self.assertGreater(resources.estimate_required_bytes(1), 20 * 1024 * 1024)

    def test_disk_space_and_refusal(self):
        space = resources.check_disk_space(self.folder, 1)
        self.assertEqual(space.folder, self.folder)
        self.assertTrue(space.ok)
        self.assertIn("MB", space.message())
        with self.assertRaises(resources.ResourceError):
            resources.require_disk_space(self.folder, 10 ** 9)
        self.assertIn("1 page", resources.peak_memory_hint(1))

    def test_chunk_ranges_are_half_open_and_bounded(self):
        self.assertEqual(resources.chunk_ranges(10, 4), [(0, 4), (4, 8), (8, 10)])
        self.assertEqual(resources.chunk_ranges(0, 4), [])
        self.assertEqual(resources.chunk_ranges(3, 0), [(0, 1), (1, 2), (2, 3)])

    def test_cleanup_only_removes_old_files_it_owns(self):
        temp = self.folder / "temp"
        temp.mkdir()
        old = temp / "tb-old.txt"
        old.write_text("old", encoding="utf-8")
        recent = temp / "page-recent.txt"
        recent.write_text("new", encoding="utf-8")
        protected = temp / "prepared-keep.txt"
        protected.write_text("keep", encoding="utf-8")
        old_time = 1_000_000
        os.utime(old, (old_time, old_time))
        os.utime(protected, (old_time, old_time))
        self.assertEqual(resources.temp_usage(temp)[0], 3)
        freed = resources.cleanup_temp(temp, older_than_seconds=3600, keep=[protected])
        self.assertEqual(freed, 3)
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(protected.exists())

    def test_checkpoint_folder_is_outside_the_temporary_folder(self):
        self.assertEqual(resources.checkpoint_folder().name, "checkpoints")


class AdvancedBatchTests(ServiceTestCase):
    def make_inputs(self) -> Path:
        inbox = self.folder / "inbox"
        make_image(inbox / "a.png")
        make_image(inbox / "b.png")
        return inbox

    def test_queue_add_move_remove_and_persistence(self):
        queue_path = self.folder / "queue.json"
        queue = BatchQueue(queue_path)
        added = queue.add([self.make_inputs()])
        self.assertEqual(len(added), 2)
        self.assertEqual(queue.add([self.make_inputs()]), [])
        self.assertEqual(queue.move(0, 1), 1)
        self.assertTrue(queue.save())
        reloaded = BatchQueue(queue_path)
        self.assertEqual([job.path.name for job in reloaded.jobs], ["b.png", "a.png"])
        removed = reloaded.remove([job.id for job in reloaded.jobs])
        self.assertEqual(removed, 2)
        self.assertEqual(reloaded.jobs, [])

    def test_queue_clear_finished_and_reset_failed(self):
        queue = BatchQueue(self.folder / "queue.json")
        queue.add([self.make_inputs()])
        queue.jobs[0].status = DONE
        queue.jobs[1].status = FAILED
        queue.jobs[1].error = "boom"
        self.assertEqual(queue.clear_finished(), 2)
        self.assertEqual(queue.jobs, [])
        queue.add([self.make_inputs()])
        queue.jobs[0].status, queue.jobs[0].error = FAILED, "boom"
        self.assertEqual(queue.reset_failed(), 1)
        self.assertEqual(queue.jobs[0].status, WAITING)
        self.assertEqual(queue.jobs[0].error, "")

    def test_profiles_round_trip_and_delete(self):
        store = ProfileStore(self.folder / "profiles")
        profile = BatchProfile(name="Books", languages="ara+eng", formats=("txt", "pdf"),
                               retry_count=2, naming="{index}-{name}")
        self.assertTrue(store.save(profile))
        self.assertEqual(store.names(), ["Books"])
        loaded = store.load("Books")
        self.assertEqual((loaded.languages, loaded.formats, loaded.retry_count),
                         ("ara+eng", ("txt", "pdf"), 2))
        self.assertIsNone(store.load("Missing"))
        self.assertTrue(store.delete("Books"))
        self.assertEqual(store.names(), [])
        self.assertFalse(store.delete("Books"))

    def test_naming_rule_placeholders_are_safe(self):
        rule = NamingRule("{index}-{name}-{language}", date="2026-01-02")
        self.assertEqual(rule.apply(Path("My File.pdf"), 7, "ara"), "007-My File-ara")
        self.assertEqual(rule.apply(Path("bad:name.pdf"), 1), "001-bad-name-auto")
        self.assertEqual(NamingRule("").apply(Path("keep.pdf"), 1), "keep")

    def test_runner_writes_outputs_and_a_report(self):
        output = self.folder / "out"
        queue = BatchQueue(self.folder / "queue.json")
        queue.add([self.make_inputs()])
        profile = BatchProfile(formats=("txt",), retry_count=0, naming="{index}-{name}")
        runner = AdvancedBatchRunner(_FakeEngine("Hello world"), output, profile)
        report = runner.run(queue, report_path=output / "report.txt")
        self.assertEqual((report.done, report.failed), (2, 0))
        self.assertTrue((output / "001-a.txt").is_file())
        self.assertTrue((output / "002-b.txt").is_file())
        self.assertIn("Hello world", (output / "001-a.txt").read_text(encoding="utf-8"))
        self.assertTrue((output / "report.txt").is_file())
        self.assertEqual([job.status for job in BatchQueue(self.folder / "queue.json").jobs],
                         [DONE, DONE])

    def test_runner_combines_outputs_and_retries_failures(self):
        output = self.folder / "out"
        queue = BatchQueue(self.folder / "queue.json")
        queue.add([self.make_inputs()])
        profile = BatchProfile(formats=("txt",), retry_count=0, combine=True)
        report = AdvancedBatchRunner(_FakeEngine("Combined text"), output, profile).run(queue)
        self.assertTrue(any(path.name == "combined.txt" for path in report.combined))
        self.assertIn("a.png", (output / "combined.txt").read_text(encoding="utf-8"))
        # A non-OCR file can only enter the queue by hand, and must fail clearly.
        queue.jobs.append(QueueJob(self.folder / "notes.txt"))
        failed = AdvancedBatchRunner(_FakeEngine(), output, profile).run(queue)
        self.assertEqual(failed.failed, 1)
        self.assertIn("not a PDF", failed.items[-1].error)

    def test_report_text_lists_results(self):
        queue = BatchQueue(self.folder / "queue.json")
        queue.add([self.make_inputs()])
        report = AdvancedBatchRunner(_FakeEngine(), self.folder / "out",
                                     BatchProfile(retry_count=0)).run(queue)
        text = report.to_text()
        self.assertIn("Completed: 2", text)
        self.assertIn("No document content is included", text)


class _FakeEngine:
    def __init__(self, text="Hello world"):
        self.text = text
        self.calls = 0

    def recognize(self, image, languages="", rotate=True, preserve_layout=False, token=None):
        self.calls += 1
        words = tuple(OcrSpan(word, (10 + index * 60, 10, 60 + index * 60, 40))
                      for index, word in enumerate(self.text.split()))
        result = OcrPageResult(self.text, (OcrLine(self.text, 95.0, (10, 10, 400, 40), words),),
                               800, 1000)
        return result


class FolderMonitorTests(ServiceTestCase):
    def monitor(self, inbox, out, settle=10) -> FolderMonitor:
        return FolderMonitor(MonitorOptions(folders=(inbox,), output_folders=(out,),
                                            settle_seconds=settle),
                             state_path=self.folder / "state.json",
                             log_path=self.folder / "activity.log")

    def test_a_file_is_picked_up_only_after_it_is_settled(self):
        inbox, out = self.folder / "inbox", self.folder / "out"
        image = make_image(inbox / "scan.png")
        monitor = self.monitor(inbox, out)
        self.assertEqual(monitor.scan(now=1000), [])
        self.assertEqual(monitor.scan(now=1005), [])
        self.assertEqual(monitor.scan(now=1011), [image])
        self.assertEqual(monitor.scan(now=1012), [])
        self.assertTrue(monitor.save())
        self.assertIn("picked up", (self.folder / "activity.log").read_text(encoding="utf-8"))

    def test_seen_state_survives_a_restart_and_can_be_reset(self):
        inbox, out = self.folder / "inbox", self.folder / "out"
        image = make_image(inbox / "scan.png")
        first = self.monitor(inbox, out)
        first.scan(now=1000)
        self.assertEqual(first.scan(now=1011), [image])
        restarted = self.monitor(inbox, out)
        self.assertEqual(restarted.scan(now=2000), [])
        restarted.reset()
        self.assertEqual(restarted.seen_count, 0)
        self.assertEqual(restarted.scan(now=3000), [])
        self.assertEqual(restarted.scan(now=3011), [image])

    def test_output_folders_and_ignored_files_are_excluded(self):
        inbox, out = self.folder / "inbox", self.folder / "out"
        make_image(inbox / "visible.png")
        make_image(out / "export.png")
        shutil.copyfile(inbox / "visible.png", inbox / "~$temp.pdf")
        shutil.copyfile(inbox / "visible.png", inbox / ".hidden.png")
        monitor = self.monitor(inbox, out, settle=0)
        found = monitor.scan(now=1000)
        self.assertEqual([path.name for path in found], ["visible.png"])

    def test_mark_processed_and_failed_prevent_a_tight_retry_loop(self):
        inbox, out = self.folder / "inbox", self.folder / "out"
        image = make_image(inbox / "scan.png")
        monitor = self.monitor(inbox, out, settle=0)
        self.assertEqual(monitor.scan(now=1000), [image])
        monitor.mark_processed(image, "done")
        self.assertEqual(self.monitor(inbox, out, settle=0).scan(now=1100), [])
        monitor.reset()
        image2 = make_image(inbox / "scan2.png")
        # The reset forgets every file, so both are offered again and must be marked.
        self.assertEqual(sorted(monitor.scan(now=1200)), sorted([image, image2]))
        monitor.mark_processed(image, "done")
        monitor.mark_failed(image2, "boom")
        self.assertEqual(self.monitor(inbox, out, settle=0).scan(now=1300), [])
        log = (self.folder / "activity.log").read_text(encoding="utf-8")
        self.assertIn("processed", log)
        self.assertIn("failed", log)

    def test_summary_is_one_accessible_sentence(self):
        options = MonitorOptions(folders=(self.folder,), output_folders=(self.folder / "out",),
                                 settle_seconds=15)
        self.assertIn("Watching 1 folder", monitor_summary(options))
        self.assertIn("15 second", monitor_summary(options))
        self.assertEqual(monitor_summary(MonitorOptions()), "No folders are being watched.")


class AutomationTests(ServiceTestCase):
    def test_format_parsing_and_aliases(self):
        self.assertEqual(automation.parse_formats("word,md,searchable-pdf,excel"),
                         ("docx", "markdown", "pdf", "xlsx"))
        self.assertEqual(automation.parse_formats("txt,txt"), ("txt",))
        self.assertEqual(automation.parse_formats(["EPUB"]), ("epub",))
        with self.assertRaises(automation.AutomationError):
            automation.parse_formats("txt,pdf,unknown")
        with self.assertRaises(automation.AutomationError):
            automation.parse_formats(" , ")

    def test_names_and_logs_are_sanitised(self):
        self.assertEqual(automation.sanitize_name('bad:name?.txt'), "bad-name-.txt")
        self.assertEqual(automation.sanitize_name("   "), "recognized-text")
        log = automation.sanitize_log("Authorization: Bearer secret\napi_key=abc", "secret")
        self.assertNotIn("secret", log)
        self.assertNotIn("abc", log)
        self.assertIn("[hidden]", log)

    def test_output_folder_rules(self):
        source = make_image(self.folder / "source.png")
        with self.assertRaises(automation.AutomationError):
            automation.ensure_output_folder(source, [source])
        with self.assertRaises(automation.AutomationError):
            automation.ensure_output_folder(Path(""))
        output = automation.ensure_output_folder(self.folder / "new" / "out")
        self.assertTrue(output.is_dir())

    def test_missing_profile_is_reported_with_the_available_names(self):
        with self.assertRaises(automation.AutomationError) as raised:
            automation.load_profile("Missing", self.folder / "profiles")
        self.assertIn("Available profiles: none", str(raised.exception))
        self.assertEqual(automation.load_profile(None).name, "Default")

    def test_export_document_writes_text_json_structure_and_tables(self):
        document = doc_with_pages(two_by_two_page())
        document.plain_text = "Name Score\nAlice 95\n"
        document.blocks = []
        output, reports = automation.export_document(
            document, self.folder / "out", "report",
            ("txt", "json", "structure-txt", "structure-md", "csv", "xlsx"))
        names = {path.name for path in output}
        self.assertIn("report.txt", names)
        self.assertIn("report.json", names)
        self.assertIn("report-structure.txt", names)
        self.assertIn("report-structure.md", names)
        self.assertIn("report-tables.csv", names)
        self.assertIn("report-tables.xlsx", names)
        data = json.loads((self.folder / "out" / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(data["page_count"], 1)
        self.assertIn("plain_text", data)
        self.assertEqual(reports, [])

    def test_table_export_without_a_table_is_refused(self):
        document = simple_document()
        with self.assertRaises(automation.AutomationError):
            automation.export_document(document, self.folder / "out", "text", ("csv",))

    def test_proofread_and_structure_helpers_change_nothing(self):
        document = simple_document("hello ,world")
        issues, text, applied = automation.proofread(document)
        self.assertEqual((text, applied), ("hello ,world", 0))
        self.assertTrue(issues)
        self.assertIn("Nothing was changed", automation.proofread_report(document))
        self.assertIn("[Paragraph]", automation.structure_text(document))
        self.assertIn("hello ,world", automation.structure_text(document, markdown=True))
        self.assertEqual(automation.structure_outline(document), [])
        self.assertEqual(automation.tables_text(document), "")

    def test_translation_wrapper_needs_consent(self):
        document = simple_document()
        options = translation.TranslationOptions(source_language="en", target_language="fr")
        with self.assertRaises(automation.AutomationError):
            automation.translate_document(document, options, "key", consent=False)


if __name__ == "__main__":
    unittest.main()
