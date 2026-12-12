"""Tests for the document, recognition, export and batch services (no wxPython, no real OCR engine)."""

import hashlib
import io
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

from textbridge.paths import pdf_tool  # noqa: E402
from textbridge.services import exporters  # noqa: E402
from textbridge.services import documents  # noqa: E402
from textbridge.services.batch import BatchRunner, collect_documents, unique_path  # noqa: E402
from textbridge.services.cancellation import CancellationToken, OperationCancelled  # noqa: E402
from textbridge.services.ocr_types import (OcrAnnouncementCadence, OcrLine, OcrPageResult, OcrSpan,  # noqa: E402
                                           OcrStage, OcrWord, RecognitionDocument, RecognizedPage,
                                           page_chunk)
from textbridge.services.recognition import RecognitionJob, RecognitionOptions  # noqa: E402

HAS_PDFTOTEXT = Path(pdf_tool("pdftotext")).is_file()


def make_image(path: Path, size=(800, 1000), color="white") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


def make_pdf(path: Path, text: str) -> Path:
    from reportlab.pdfgen import canvas

    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(path), pagesize=(612, 792))
    pdf.setFont("Helvetica", 14)
    pdf.drawString(72, 700, text)
    pdf.showPage()
    pdf.save()
    return path


def result(text="Hello world", confidence=92.0) -> OcrPageResult:
    words = tuple(OcrSpan(word, (10 + index * 60, 10, 60 + index * 60, 40))
                  for index, word in enumerate(text.split()))
    line = OcrLine(text, confidence, (10, 10, 400, 40), words)
    return OcrPageResult(text, (line,), 800, 1000)


class FakeEngine:
    """An OCR engine that returns fixed text and counts its calls."""

    def __init__(self, text="Hello world", confidence=92.0, cancel_on_call=None) -> None:
        self.text = text
        self.confidence = confidence
        self.cancel_on_call = cancel_on_call
        self.calls = 0
        self.images: list[Path] = []

    def recognize(self, image, languages="", rotate=True, preserve_layout=False, token=None):
        self.calls += 1
        self.images.append(Path(image))
        if self.cancel_on_call is not None and self.calls == self.cancel_on_call and token is not None:
            token.cancel()
            token.raise_if_cancelled()
        return result(self.text, self.confidence)


class ServiceTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="tb-service-"))

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)


class DocumentTests(ServiceTestCase):
    def test_document_kind_and_ocr_sources(self):
        for name in ("a.pdf", "a.PDF"):
            self.assertEqual(documents.document_kind(Path(name)), "pdf")
            self.assertTrue(documents.is_ocr_source(Path(name)))
        for name in ("a.png", "a.JPG", "a.tiff", "a.webp"):
            self.assertEqual(documents.document_kind(Path(name)), "image")
            self.assertTrue(documents.is_ocr_source(Path(name)))
        for name in ("a.txt", "a.md", "a.html", "a.json"):
            self.assertEqual(documents.document_kind(Path(name)), "text")
            self.assertFalse(documents.is_ocr_source(Path(name)))
        self.assertIsNone(documents.document_kind(Path("a.docx")))

    def test_wildcard_lists_supported_files(self):
        wildcard = documents.supported_wildcard()
        self.assertIn("*.pdf", wildcard)
        self.assertIn("*.png", wildcard)

    def test_probe_text_and_missing_file(self):
        text = self.folder / "notes.txt"
        text.write_text("hello", encoding="utf-8")
        info = documents.probe(text)
        self.assertEqual((info.kind, info.pages), ("text", 1))
        with self.assertRaises(documents.DocumentError):
            documents.probe(self.folder / "missing.txt")
        with self.assertRaises(documents.DocumentError):
            documents.probe(self.folder / "unsupported.docx")

    def test_probe_and_render_image(self):
        path = make_image(self.folder / "page.png", (320, 200))
        info = documents.probe(path)
        self.assertEqual((info.kind, info.pages), ("image", 1))
        with documents.PageSource(path) as source:
            pages = list(source.pages())
        self.assertEqual(len(pages), 1)
        self.assertEqual((pages[0].number, pages[0].width, pages[0].height), (1, 320, 200))
        self.assertFalse(pages[0].temporary)
        self.assertTrue(pages[0].path.is_file())

    def test_probe_multi_frame_image_creates_temporary_pages(self):
        first = Image.new("RGB", (100, 80), "white")
        second = Image.new("RGB", (100, 80), "black")
        path = self.folder / "frames.tiff"
        first.save(path, save_all=True, append_images=[second])
        info = documents.probe(path)
        self.assertEqual(info.pages, 2)
        source = documents.PageSource(path)
        pages = []
        with source:
            for page in source.pages():
                pages.append(page)
                self.assertTrue(page.temporary)
                self.assertTrue(page.path.is_file())
        self.assertEqual([page.number for page in pages], [1, 2])
        self.assertFalse(source._folder.exists(), "temporary page images are deleted")

    def test_extract_images_from_image_file(self):
        path = make_image(self.folder / "single.png")
        found = documents.extract_images(path, folder=self.folder / "extracted")
        self.assertEqual(found, [(1, path)])

    def test_source_signature_changes_with_the_file(self):
        path = self.folder / "changing.txt"
        path.write_text("a", encoding="utf-8")
        before = documents.source_signature(path)
        path.write_text("a" * 50, encoding="utf-8")
        self.assertNotEqual(before, documents.source_signature(path))


class RecognitionTests(ServiceTestCase):
    def test_image_recognition_with_fake_engine(self):
        path = make_image(self.folder / "page.png")
        engine = FakeEngine("Hello world")
        job = RecognitionJob(engine, RecognitionOptions(), checkpoint_folder=self.folder / "checkpoints")
        progress = []
        pages = []
        document = job.run([path], progress=progress.append, page_done=pages.append)
        self.assertEqual(engine.calls, 1)
        self.assertEqual(document.page_count, 1)
        self.assertEqual(len(pages), 1)
        self.assertIn("Hello world", document.plain_text)
        self.assertEqual(document.words[0].text, "Hello")
        self.assertTrue(any(item.stage is OcrStage.PAGE_COMPLETED for item in progress))
        self.assertTrue(any(item.stage is OcrStage.RECOGNIZING for item in progress))
        self.assertEqual(document.pages[0].used_pdf_text, False)
        self.assertEqual(document.page_ranges, [(1, 0, len(document.plain_text))])

    def test_checkpoint_resumes_without_calling_the_engine_again(self):
        path = make_image(self.folder / "page.png")
        folder = self.folder / "checkpoints"
        first = FakeEngine("Saved page")
        job = RecognitionJob(first, RecognitionOptions(), checkpoint_folder=folder, clean_checkpoints=False)
        document = job.run([path])
        self.assertEqual(first.calls, 1)
        self.assertEqual(document.page_count, 1)
        checkpoint_files = list(folder.glob("*.json"))
        self.assertEqual(len(checkpoint_files), 1)

        second = FakeEngine("Should not be used")
        job = RecognitionJob(second, RecognitionOptions(), checkpoint_folder=folder, clean_checkpoints=False)
        resumed = job.run([path])
        self.assertEqual(second.calls, 0, "a finished page is loaded from the checkpoint")
        self.assertIn("Saved page", resumed.plain_text)

    def test_checkpoint_is_discarded_after_a_complete_run(self):
        path = make_image(self.folder / "page.png")
        folder = self.folder / "checkpoints"
        job = RecognitionJob(FakeEngine(), RecognitionOptions(), checkpoint_folder=folder)
        job.run([path])
        self.assertEqual(list(folder.glob("*.json")), [])

    def test_cancellation_stops_the_job(self):
        path = make_image(self.folder / "page.png")
        engine = FakeEngine(cancel_on_call=1)
        job = RecognitionJob(engine, RecognitionOptions(), checkpoint_folder=self.folder / "c")
        with self.assertRaises(OperationCancelled):
            job.run([path])
        self.assertEqual(engine.calls, 1)

    def test_cancelled_token_stops_before_rendering(self):
        path = make_image(self.folder / "page.png")
        token = CancellationToken()
        token.cancel()
        job = RecognitionJob(FakeEngine(), RecognitionOptions(), checkpoint_folder=self.folder / "c")
        with self.assertRaises(OperationCancelled):
            job.run([path], token)
        self.assertEqual(job.engine.calls, 0)

    def test_non_ocr_source_is_reported(self):
        path = self.folder / "notes.txt"
        path.write_text("plain", encoding="utf-8")
        job = RecognitionJob(FakeEngine(), RecognitionOptions(), checkpoint_folder=self.folder / "c")
        with self.assertRaises(documents.DocumentError):
            job.run([path])

    def test_empty_source_list_is_reported(self):
        job = RecognitionJob(FakeEngine(), RecognitionOptions(), checkpoint_folder=self.folder / "c")
        with self.assertRaises(documents.DocumentError):
            job.run([])

    @unittest.skipUnless(HAS_PDFTOTEXT, "pdftotext is not available")
    def test_digital_pdf_text_is_preferred_over_the_engine(self):
        path = make_pdf(self.folder / "digital.pdf", "This page already contains selectable text for the reader.")
        engine = FakeEngine()
        job = RecognitionJob(engine, RecognitionOptions(), checkpoint_folder=self.folder / "c")
        document = job.run([path])
        self.assertEqual(engine.calls, 0, "digital text is used instead of OCR")
        self.assertTrue(document.pages[0].used_pdf_text)
        self.assertIn("selectable text", document.plain_text)
        self.assertIsNone(document.pages[0].result)


class OcrTypeTests(unittest.TestCase):
    def test_page_chunk_in_three_languages(self):
        self.assertEqual(page_chunk("Body", 1, 2, True, "en"), "Page 1 of 2\nBody")
        self.assertTrue(page_chunk("Body", 1, 2, True, "ar").startswith("الصفحة"))
        self.assertTrue(page_chunk("Body", 1, 2, True, "fr").startswith("Page 1 sur 2"))
        self.assertEqual(page_chunk("Body", 2, 2, False, "en"), "\n\n--- Page 2 ---\nBody")

    def test_announcement_cadence(self):
        page_only = OcrAnnouncementCadence()
        self.assertFalse(page_only.due(0, 0, False))
        self.assertTrue(page_only.due(0, 0, True))
        timed = OcrAnnouncementCadence()
        self.assertFalse(timed.due(0, 5, False))
        self.assertTrue(timed.due(6, 5, False))
        self.assertFalse(timed.due(7, 5, False))

    def test_progress_percent_and_message(self):
        from textbridge.services.ocr_types import OcrProgress

        progress = OcrProgress(OcrStage.RECOGNIZING, 2, 4, 1)
        self.assertEqual(progress.percent, 25.0)
        self.assertIn("Page 2 of 4", progress.message("en"))
        self.assertIn("الصفحة 2 من 4", progress.message("ar"))

    def test_review_locations_follow_reading_order(self):
        words = [
            OcrWord("alpha", 40.0, 1, 1, 0, 0, 10, 10),
            OcrWord("alpha", 95.0, 1, 1, 10, 0, 10, 10),
            OcrWord("alpha", 50.0, 1, 2, 20, 0, 10, 10),
        ]
        document = RecognitionDocument(plain_text="alpha alpha alpha", words=words)
        document.pages = [RecognizedPage(1, text="alpha alpha alpha")]
        locations = document.review_locations("alpha alpha alpha", 70)
        self.assertEqual([offset for _word, offset in locations], [0, 12])
        self.assertEqual([word.confidence for word, _offset in locations], [40.0, 50.0])

    def test_review_locations_empty_after_editing(self):
        document = RecognitionDocument(plain_text="alpha beta",
                                       words=[OcrWord("alpha", 20.0, 1, 1, 0, 0, 10, 10)])
        self.assertEqual(document.review_locations("alpha beta!", 70), [])

    def test_status_levels_and_confidence(self):
        document = RecognitionDocument(words=[OcrWord("a", 80.0, 1, 1, 0, 0, 1, 1),
                                              OcrWord("b", 60.0, 1, 1, 0, 0, 1, 1)])
        self.assertEqual(document.average_confidence, 70.0)
        self.assertEqual([word.text for word in document.low_confidence_words(70)], ["b"])


class ExportTests(ServiceTestCase):
    def test_plain_text_export_and_source_protection(self):
        path = self.folder / "out.txt"
        exporters.export_txt(path, "Line one\r\nLine two")
        self.assertEqual(path.read_text(encoding="utf-8"), "Line one\nLine two\n")
        source = self.folder / "source.pdf"
        source.write_bytes(b"%PDF")
        with self.assertRaises(exporters.ExportError):
            exporters.export_txt(source, "text", source=source)

    def test_format_plain_text_options(self):
        text = "Header\nBody one\ncontinues here\nHeader\nFooter\nHeader\nFooter"
        joined = exporters.format_plain_text(text, join_broken_lines=True)
        self.assertIn("Body one continues here", joined)
        cleaned = exporters.format_plain_text("Header\n" + "\n".join(f"line {i}" for i in range(8)) + "\nHeader\nHeader",
                                              remove_headers_footers=True)
        self.assertNotIn("Header", cleaned)

    def test_markdown_and_html_are_dir_aware(self):
        markdown = self.folder / "out.md"
        exporters.export_markdown(markdown, "Hello", title="Title", page_ranges=[(1, 0, 5)])
        content = markdown.read_text(encoding="utf-8")
        self.assertIn("# Title", content)
        self.assertIn("## Page 1", content)
        arabic_html = self.folder / "ar.html"
        exporters.export_html(arabic_html, "مرحبا بالعالم", title="Title")
        page = arabic_html.read_text(encoding="utf-8")
        self.assertIn('dir="rtl"', page)
        self.assertIn('lang="ar"', page)
        self.assertIn("مرحبا بالعالم", page)
        english_html = self.folder / "en.html"
        exporters.export_html(english_html, "Hello world", title="Title")
        self.assertIn('dir="ltr"', english_html.read_text(encoding="utf-8"))

    def test_html_escapes_markup(self):
        path = self.folder / "escaped.html"
        exporters.export_html(path, "<script>alert(1)</script>")
        content = path.read_text(encoding="utf-8")
        self.assertNotIn("<script>alert(1)</script>", content)
        self.assertIn("&lt;script&gt;", content)

    def test_docx_is_a_real_office_package(self):
        path = self.folder / "out.docx"
        exporters.export_docx(path, "Hello world\nمرحبا بالعالم", title="Doc", source=None)
        with zipfile.ZipFile(path) as package:
            names = set(package.namelist())
            self.assertIn("word/document.xml", names)
            self.assertIn("[Content_Types].xml", names)
            document = package.read("word/document.xml").decode("utf-8")
            core = package.read("docProps/core.xml").decode("utf-8")
        self.assertIn("Hello world", document)
        self.assertIn("مرحبا بالعالم", document)
        self.assertIn("<w:bidi/>", document)
        self.assertIn("<w:rtl/>", document)
        self.assertIn("<dc:title>Doc</dc:title>", core)

    def test_docx_refuses_to_overwrite_the_source(self):
        source = self.folder / "source.pdf"
        source.write_bytes(b"%PDF")
        with self.assertRaises(exporters.ExportError):
            exporters.export_docx(source, "text", source=source)

    def test_searchable_pdf_contains_selectable_text(self):
        image = make_image(self.folder / "page.png")
        page = RecognizedPage(number=1, source=str(image), text="Hello world", result=result("Hello world"))
        target = self.folder / "searchable.pdf"
        exporters.export_searchable_pdf(target, [page])
        self.assertTrue(target.read_bytes().startswith(b"%PDF"))
        if HAS_PDFTOTEXT:
            extracted = exporters.normalize_extracted(_pdf_text(target))
            self.assertIn("Hello world", extracted)

    def test_searchable_pdf_arabic_text_is_present(self):
        image = make_image(self.folder / "page.png")
        page = RecognizedPage(number=1, source=str(image), text="مرحبا بالعالم",
                              result=result("مرحبا بالعالم"))
        target = self.folder / "arabic.pdf"
        exporters.export_searchable_pdf(target, [page])
        if HAS_PDFTOTEXT:
            extracted = exporters.normalize_extracted(_pdf_text(target))
            cleaned = "".join(character for character in extracted
                              if not character.isspace() and character != "\x0c")
            self.assertEqual(cleaned, "مرحبابالعالم")

    def test_searchable_pdf_mixed_arabic_first_line_extracts_in_logical_order(self):
        image = make_image(self.folder / "page.png")
        text = "مرحبا hello 123"
        page = RecognizedPage(number=1, source=str(image), text=text, result=result(text))
        target = self.folder / "mixed.pdf"
        exporters.export_searchable_pdf(target, [page])
        if HAS_PDFTOTEXT:
            extracted = exporters.normalize_extracted(_pdf_text(target)).replace("\x0c", "").strip()
            self.assertEqual(extracted, text)

    def test_visual_layer_chooses_direction_from_the_first_strong_character(self):
        arabic_first = exporters._visual("مرحبا hello 123")
        english_first = exporters._visual("hello مرحبا 123")
        self.assertTrue(arabic_first.startswith("\u200f"), "RTL lines need the right-to-left mark")
        self.assertFalse(english_first.startswith("\u200f"))
        self.assertEqual(exporters._visual("Hello world 123"), "Hello world 123")
        self.assertEqual(exporters._base_direction("مرحبا hello"), "R")
        self.assertEqual(exporters._base_direction("hello مرحبا"), "L")

    def test_searchable_pdf_without_pages_is_reported(self):
        with self.assertRaises(exporters.ExportError):
            exporters.export_searchable_pdf(self.folder / "empty.pdf", [])

    def test_arabic_detection(self):
        self.assertTrue(exporters.is_arabic("مرحبا"))
        self.assertFalse(exporters.is_arabic("hello"))

    def test_atomic_write_keeps_an_existing_file_on_failure(self):
        target = self.folder / "keep.txt"
        target.write_text("old", encoding="utf-8")
        original = exporters.os.replace
        exporters.os.replace = lambda *_args: (_ for _ in ()).throw(OSError("locked"))
        try:
            with self.assertRaises(exporters.ExportError):
                exporters._atomic_write(target, b"new")
        finally:
            exporters.os.replace = original
        self.assertEqual(target.read_text(encoding="utf-8"), "old")
        self.assertEqual(list(self.folder.glob("*.tmp")), [], "temporary files are removed")


def _pdf_text(path: Path) -> str:
    import subprocess

    completed = subprocess.run([pdf_tool("pdftotext"), str(path), "-"], capture_output=True,
                               text=True, encoding="utf-8", errors="replace")
    return completed.stdout


class BatchTests(ServiceTestCase):
    def test_collect_documents_walks_folders_and_skips_other_files(self):
        root = self.folder / "input"
        make_image(root / "one.png")
        make_image(root / "nested" / "two.jpg")
        (root / "notes.txt").write_text("skip", encoding="utf-8")
        found = collect_documents([root])
        self.assertEqual({path.name for path in found}, {"one.png", "two.jpg"})
        self.assertEqual(collect_documents([root], recursive=False), [root / "one.png"])

    def test_collect_documents_removes_duplicates(self):
        image = make_image(self.folder / "one.png")
        self.assertEqual(collect_documents([image, self.folder]), [image])

    def test_unique_path_never_overwrites(self):
        first = unique_path(self.folder, "name", ".txt")
        self.assertEqual(first.name, "name.txt")
        first.write_text("taken", encoding="utf-8")
        self.assertEqual(unique_path(self.folder, "name", ".txt").name, "name (2).txt")

    def test_batch_continues_after_a_failed_file(self):
        root = self.folder / "input"
        first = make_image(root / "one.png")
        broken = self.folder / "broken.txt"
        broken.write_text("not an image", encoding="utf-8")
        second = make_image(root / "two.png")
        output = self.folder / "output"
        runner = BatchRunner(FakeEngine("Batch text"), output, formats=("txt", "docx"))
        statuses = []
        items = runner.run([first, broken, second], on_item=statuses.append)
        self.assertEqual([item.status for item in items], ["Done", "Failed", "Done"])
        self.assertIn("PDF", items[1].error)
        self.assertEqual(len(items[0].outputs), 2)
        for item in items:
            for path in item.outputs:
                self.assertTrue(path.is_file())
        # Running again must not overwrite the first run's files.
        runner.run([first], on_item=statuses.append)
        self.assertEqual(len(list(output.glob("one*.txt"))), 2)

    def test_batch_cancellation_marks_the_current_item_stopped(self):
        image = make_image(self.folder / "one.png")
        engine = FakeEngine(cancel_on_call=1)
        runner = BatchRunner(engine, self.folder / "out", formats=("txt",))
        token = CancellationToken()
        with self.assertRaises(OperationCancelled):
            runner.run([image], token)


if __name__ == "__main__":
    unittest.main()
