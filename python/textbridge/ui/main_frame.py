"""The main window.

The window follows the published menu structure. File, Edit, View, Settings and Help are working
basics of the Python rewrite; text recognition, review, export, updates and online correction show
an explicit message until their port stage lands. Every control has an accessible name, the status
area is focusable and announced, and focus shortcuts keep the document one key away.
"""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Optional

import wx

from .. import i18n, license_text, messages
from ..a11y import (Announcer, StatusBox, confirm, make_label, notify, set_accessible_name, show_modal,
                    translate_buttons)
from ..appearance import apply_document_appearance
from ..credentials import CredentialError, get_secret
from ..i18n import menu_label, tr
from ..licensing import Edition, TrialStatus, default_service, require_pro
from ..paths import help_dir
from ..services import text_correction
from ..services.accessible_export import (build_pdf_report, build_report, export_epub, export_report,
                                          export_semantic_docx, report_path_for, verify_searchable_pdf)
from ..services.cancellation import CancellationToken, OperationCancelled
from ..services.documents import document_kind, is_ocr_source, supported_wildcard
from ..services.exporters import (ExportError, ensure_not_source, export_docx, export_html, export_markdown,
                                  export_searchable_pdf, export_txt)
from ..services.language import detect_language
from ..services.ocr_types import (OcrAnnouncementCadence, OcrProgress, OcrStage, RecognitionDocument,
                                  RecognizedPage, page_chunk, realign_pages)
from ..services.paddle_engine import PaddleEngine
from ..services.recognition import RecognitionJob, RecognitionOptions
from ..services.structure import analyze_document
from ..services.tables import detect_tables, export_csv, export_xlsx
from ..services.updates import check_for_update
from ..settings import Settings
from .about_dialog import AboutDialog
from .ai_dialog import show_ai_description
from .batch_dialog import BatchDialog
from .correction_dialog import show_correction
from .diagnostics_dialog import DiagnosticsDialog
from .find_replace import show_find_replace
from .license_dialogs import ActivationDialog, LicenseCenterDialog, show_trial_ended
from .pro_dialogs import (show_advanced_batch, show_folder_monitor, show_large_documents,
                          show_language_profile, show_proofreading, show_report, show_structure,
                          show_tables, show_translation)
from .review_dialog import show_review
from .settings_dialogs import (DOCUMENT_LANGUAGES, AccessibilitySettingsDialog, ApiPrivacyDialog,
                               AppSettingsDialog, ReadingAppearanceDialog)
from .update_dialog import show_update_dialog

# The saved model name for each correction provider, matching the shared C# settings keys.
PROVIDER_MODEL_SETTING = {"OpenAI": "OpenAiModel", "Gemini": "GeminiModel", "Groq": "GroqModel"}

ID_FOCUS_DOCUMENT = wx.NewIdRef()
ID_FOCUS_STATUS = wx.NewIdRef()
ID_LICENSE = wx.NewIdRef()
ID_ENTER_KEY = wx.NewIdRef()
ID_OPEN_MULTIPLE = wx.NewIdRef()
ID_EXPORT_WORD = wx.NewIdRef()
ID_EXPORT_HTML = wx.NewIdRef()
ID_EXPORT_MARKDOWN = wx.NewIdRef()
ID_EXPORT_PDF = wx.NewIdRef()
ID_FIND = wx.NewIdRef()
ID_REPLACE = wx.NewIdRef()
ID_LINEARIZE = wx.NewIdRef()
ID_SHOW_STATUS = wx.NewIdRef()
ID_READING_APPEARANCE = wx.NewIdRef()
ID_RECOGNIZE = wx.NewIdRef()
ID_LATEST_PAGE = wx.NewIdRef()
ID_PREV_PAGE = wx.NewIdRef()
ID_NEXT_PAGE = wx.NewIdRef()
ID_CORRECT_API = wx.NewIdRef()
ID_CANCEL_API = wx.NewIdRef()
ID_REVIEW = wx.NewIdRef()
ID_NEXT_CHECK = wx.NewIdRef()
ID_PREV_CHECK = wx.NewIdRef()
ID_A11Y_SETTINGS = wx.NewIdRef()
ID_API_SETTINGS = wx.NewIdRef()
ID_APP_SETTINGS = wx.NewIdRef()
ID_HELP_INDEX = wx.NewIdRef()
ID_SHORTCUTS = wx.NewIdRef()
ID_ACCESSIBILITY_GUIDE = wx.NewIdRef()
ID_OFFLINE_HELP = wx.NewIdRef()
ID_TROUBLESHOOTING = wx.NewIdRef()
ID_DIAGNOSTICS = wx.NewIdRef()
ID_REPORT_PROBLEM = wx.NewIdRef()
ID_UPDATES = wx.NewIdRef()
ID_CONTACT = wx.NewIdRef()
ID_AI_DESCRIPTIONS = wx.NewIdRef()
ID_BATCH = wx.NewIdRef()
ID_EXPORT_TXT = wx.NewIdRef()
ID_PAUSE_RECOGNITION = wx.NewIdRef()
ID_CANCEL_RECOGNITION = wx.NewIdRef()
ID_EXPORT_EPUB = wx.NewIdRef()
ID_EXPORT_SEMANTIC_DOCX = wx.NewIdRef()
ID_EXPORT_TABLE_CSV = wx.NewIdRef()
ID_EXPORT_TABLE_XLSX = wx.NewIdRef()
ID_PRO_STRUCTURE = wx.NewIdRef()
ID_PRO_TABLES = wx.NewIdRef()
ID_PRO_PROOFREAD = wx.NewIdRef()
ID_PRO_TRANSLATE = wx.NewIdRef()
ID_PRO_LANGUAGES = wx.NewIdRef()
ID_PRO_LARGE = wx.NewIdRef()
ID_PRO_ADVANCED_BATCH = wx.NewIdRef()
ID_PRO_MONITOR = wx.NewIdRef()
ID_PRO_VERIFY_PDF = wx.NewIdRef()
ID_GO_TO_PAGE = wx.NewIdRef()
ID_STATISTICS = wx.NewIdRef()
ID_CLEAR_RECENT = wx.NewIdRef()

# How many recently opened documents the File menu remembers.
MAX_RECENT = 9

TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".csv", ".log", ".json", ".xml", ".html", ".htm",
                 ".ini", ".cfg", ".yaml", ".yml"}


class MainFrame(wx.Frame):
    def __init__(self, settings: Settings, announcer: Announcer,
                 startup_file: Optional[str] = None) -> None:
        super().__init__(None, title="TextBridge", size=wx.Size(1100, 720))
        self.settings = settings
        self.announcer = announcer
        self.path: Optional[Path] = None
        # Where the recognized text of a PDF or image was saved. The source document itself is
        # never a save target: Save must not replace a scan with its own text.
        self._text_path: Optional[Path] = None
        self._recent_ids = [wx.NewIdRef() for _ in range(MAX_RECENT)]
        self._dirty = False
        self._loading = False
        self._closing = False
        self._announced_license = False
        self._language_items: dict[str, tuple[int, str]] = {}
        self._recognition: Optional[RecognitionDocument] = None
        self._recognition_thread: Optional[threading.Thread] = None
        self._recognition_token: Optional[CancellationToken] = None
        self._recognition_engine: Optional[PaddleEngine] = None
        self._pause_event = threading.Event()
        self._export_thread: Optional[threading.Thread] = None
        self._export_token: Optional[CancellationToken] = None
        self._api_token: Optional[CancellationToken] = None
        self._total_pages = 0
        self._cadence = OcrAnnouncementCadence()
        self._progress_started = time.monotonic()
        self._message_language = str(settings.get("MessageLanguage") or "auto")
        self.SetLayoutDirection(wx.Layout_RightToLeft if i18n.is_arabic() else wx.Layout_LeftToRight)
        self.SetMinSize(wx.Size(360, 320))
        self._build_menus()
        self._build_body()
        self._bind_events()
        self._apply_settings()
        self._update_title()

        if startup_file:
            wx.CallAfter(self.open_path, Path(startup_file))

    # ---------------------------------------------------------------- layout

    def _build_menus(self) -> None:
        bar = wx.MenuBar()

        file_menu = wx.Menu()
        file_menu.Append(wx.ID_OPEN, menu_label("_Open...") + "\tCtrl+O")
        file_menu.Append(ID_OPEN_MULTIPLE, menu_label("Open _Multiple Files..."))
        self.recent_menu = wx.Menu()
        file_menu.AppendSubMenu(self.recent_menu, menu_label("_Recent documents"))
        self._rebuild_recent_menu()
        file_menu.AppendSeparator()
        file_menu.Append(wx.ID_SAVE, menu_label("_Save Recognized Text") + "\tCtrl+S")
        file_menu.Append(wx.ID_SAVEAS, menu_label("Save _As...") + "\tCtrl+Shift+S")
        export_menu = wx.Menu()
        export_menu.Append(ID_EXPORT_TXT, menu_label("Plain Text (.txt)"))
        export_menu.Append(ID_EXPORT_WORD, menu_label("Accessible Word (.docx)") + "\tCtrl+E")
        export_menu.Append(ID_EXPORT_HTML, menu_label("HTML"))
        export_menu.Append(ID_EXPORT_MARKDOWN, menu_label("Markdown"))
        export_menu.Append(ID_EXPORT_PDF, menu_label("Searchable PDF"))
        export_menu.AppendSeparator()
        export_menu.Append(ID_EXPORT_EPUB, menu_label("Accessible _EPUB (.epub)..."))
        export_menu.Append(ID_EXPORT_SEMANTIC_DOCX, menu_label("Semantic Word (.docx)..."))
        export_menu.Append(ID_EXPORT_TABLE_CSV, menu_label("Table CSV (.csv)..."))
        export_menu.Append(ID_EXPORT_TABLE_XLSX, menu_label("Table Excel (.xlsx)..."))
        file_menu.AppendSubMenu(export_menu, menu_label("_Export..."))
        file_menu.AppendSeparator()
        file_menu.Append(wx.ID_EXIT, menu_label("E_xit"))

        edit_menu = wx.Menu()
        edit_menu.Append(wx.ID_UNDO, menu_label("_Undo") + "\tCtrl+Z")
        edit_menu.Append(wx.ID_REDO, menu_label("R_edo") + "\tCtrl+Y")
        edit_menu.AppendSeparator()
        edit_menu.Append(wx.ID_CUT, menu_label("Cu_t") + "\tCtrl+X")
        edit_menu.Append(wx.ID_COPY, menu_label("_Copy") + "\tCtrl+C")
        edit_menu.Append(wx.ID_PASTE, menu_label("_Paste") + "\tCtrl+V")
        edit_menu.Append(wx.ID_SELECTALL, menu_label("Select _All") + "\tCtrl+A")
        edit_menu.AppendSeparator()
        edit_menu.Append(ID_FIND, menu_label("_Find...") + "\tCtrl+F")
        edit_menu.Append(ID_REPLACE, menu_label("_Replace...") + "\tCtrl+H")
        edit_menu.AppendSeparator()
        edit_menu.Append(ID_LINEARIZE, menu_label("Read selected table row by row"))

        view_menu = wx.Menu()
        self.show_status_item = view_menu.AppendCheckItem(ID_SHOW_STATUS, menu_label("Show status bar"))
        view_menu.Append(ID_READING_APPEARANCE, menu_label("Reading appearance..."))
        view_menu.Append(ID_STATISTICS, menu_label("Document st_atistics") + "\tCtrl+I")
        view_menu.AppendSeparator()
        view_menu.Append(ID_FOCUS_DOCUMENT, menu_label("Focus _Document Text") + "\tF6")
        view_menu.Append(ID_FOCUS_STATUS, menu_label("Focus _Status Message") + "\tShift+F6")

        recognize_menu = wx.Menu()
        recognize_menu.Append(ID_RECOGNIZE, menu_label("_Read text from document") + "\tCtrl+R")
        recognize_menu.Append(ID_LATEST_PAGE, menu_label("Go to latest completed _page") + "\tF7")
        recognize_menu.Append(ID_CORRECT_API, menu_label("Improve text with online _service..."))
        recognize_menu.Append(ID_CANCEL_API, menu_label("_Cancel online request"))
        recognize_menu.AppendSeparator()
        self.language_menu = wx.Menu()
        for code, label in DOCUMENT_LANGUAGES:
            item_id = wx.NewIdRef()
            self.language_menu.AppendRadioItem(item_id, menu_label(label))
            self._language_items[code] = (item_id, label)
            self.Bind(wx.EVT_MENU, lambda _e, value=code: self.on_language(value), id=item_id)
        current = str(self.settings.get("OcrLanguages"))
        if current in self._language_items:
            self.language_menu.Check(self._language_items[current][0], True)
        recognize_menu.AppendSubMenu(self.language_menu, menu_label("Document language"))
        recognize_menu.AppendSeparator()
        recognize_menu.Append(ID_BATCH, menu_label("Batch OCR and Export..."))
        recognize_menu.Append(ID_AI_DESCRIPTIONS, menu_label("Describe Images With AI..."))
        recognize_menu.AppendSeparator()
        recognize_menu.Append(ID_PRO_STRUCTURE, menu_label("Document _structure and outline..."))
        recognize_menu.Append(ID_PRO_TABLES, menu_label("_Advanced table extraction..."))
        recognize_menu.Append(ID_PRO_PROOFREAD, menu_label("_Professional proofreading..."))
        recognize_menu.Append(ID_PRO_TRANSLATE, menu_label("_Translate document..."))
        recognize_menu.Append(ID_PRO_LANGUAGES, menu_label("Recognition _language profile..."))
        recognize_menu.Append(ID_PRO_LARGE, menu_label("_Large document workspace..."))
        recognize_menu.AppendSeparator()
        recognize_menu.Append(ID_PRO_ADVANCED_BATCH, menu_label("Advanced batch _queue..."))
        recognize_menu.Append(ID_PRO_MONITOR, menu_label("Watch _folders..."))
        recognize_menu.Append(ID_PRO_VERIFY_PDF, menu_label("_Verify searchable PDF..."))

        review_menu = wx.Menu()
        review_menu.Append(ID_REVIEW, menu_label("Review text to check..."))
        review_menu.Append(ID_NEXT_CHECK, menu_label("Next text to check") + "\tF4")
        review_menu.Append(ID_PREV_CHECK, menu_label("Previous text to check") + "\tShift+F4")
        review_menu.AppendSeparator()
        review_menu.Append(ID_PREV_PAGE, menu_label("Previous page") + "\tAlt+Left")
        review_menu.Append(ID_NEXT_PAGE, menu_label("Next page") + "\tAlt+Right")
        review_menu.Append(ID_GO_TO_PAGE, menu_label("_Go to page...") + "\tCtrl+G")

        settings_menu = wx.Menu()
        settings_menu.Append(ID_A11Y_SETTINGS, menu_label("_Accessibility settings..."))
        settings_menu.AppendSeparator()
        settings_menu.Append(ID_API_SETTINGS, menu_label("Online correction and privacy..."))
        settings_menu.Append(ID_APP_SETTINGS, menu_label("App settings...") + "\tCtrl+,")

        help_menu = wx.Menu()
        help_menu.Append(ID_HELP_INDEX, menu_label("Help _Contents") + "\tF1")
        help_menu.Append(ID_SHORTCUTS, menu_label("_Keyboard Shortcuts"))
        help_menu.Append(ID_ACCESSIBILITY_GUIDE, menu_label("_Accessibility Guide"))
        help_menu.Append(ID_OFFLINE_HELP, menu_label("_Offline OCR and Privacy"))
        help_menu.Append(ID_TROUBLESHOOTING, menu_label("_Troubleshooting"))
        help_menu.AppendSeparator()
        help_menu.Append(ID_DIAGNOSTICS, menu_label("Runtime _Diagnostics"))
        help_menu.Append(ID_REPORT_PROBLEM, menu_label("Report a _Problem..."))
        # The same shortcut as BrailleBuddy and Accessible Media Transcriber: the author's contact page.
        help_menu.Append(ID_CONTACT, menu_label("Co_ntact Us") + "\tCtrl+Alt+C")
        help_menu.AppendSeparator()
        help_menu.Append(ID_UPDATES, menu_label("Check for _Updates"))
        help_menu.Append(ID_LICENSE, menu_label("_License and Activation...") + "\tCtrl+L")
        # The same shortcut as BrailleBuddy and Accessible Media Transcriber: straight to the key box.
        help_menu.Append(ID_ENTER_KEY, menu_label("_Enter License Key...") + "\tCtrl+F12")
        help_menu.Append(wx.ID_ABOUT, menu_label("About Text_Bridge"))

        for menu, title in ((file_menu, "_File"), (edit_menu, "_Edit"), (view_menu, "_View"),
                            (recognize_menu, "Rec_ognize"), (review_menu, "_Review"),
                            (settings_menu, "_Settings"), (help_menu, "_Help")):
            bar.Append(menu, menu_label(title))
        # Every item gets its own letter, Arabic letters in the Arabic interface.
        from .access_keys import fill_menu_bar
        fill_menu_bar(bar, i18n.is_arabic())
        self.SetMenuBar(bar)

    def _build_body(self) -> None:
        panel = wx.Panel(self)
        label = make_label(panel, tr("Recognized document text"))
        self.document = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.TE_WORDWRAP | wx.TE_NOHIDESEL)
        set_accessible_name(self.document, tr("Recognized document text"))
        self.document.SetHelpText(tr(
            "Recognized document text. Use arrow keys to read. F7 goes to the latest completed page."))

        self.previous_page = wx.Button(panel, label=tr("Previous page"))
        set_accessible_name(self.previous_page, tr("Previous page"))
        self.next_page = wx.Button(panel, label=tr("Next page"))
        set_accessible_name(self.next_page, tr("Next page"))
        page_row = wx.BoxSizer(wx.HORIZONTAL)
        page_row.Add(self.previous_page, 0, wx.RIGHT, 8)
        page_row.Add(self.next_page, 0)

        self.page_status = wx.StaticText(panel, label=tr("No completed page is available yet."))
        self.page_status.Wrap(900)

        self.progress = wx.Gauge(panel, range=100)
        set_accessible_name(self.progress, tr("Recognition progress"))
        self.pause_button = wx.Button(panel, label=tr("Pause"))
        self.cancel_button = wx.Button(panel, label=tr("Cancel recognition"))
        for button in (self.pause_button, self.cancel_button):
            set_accessible_name(button, button.GetLabel())
        self.pause_button.Enable(False)
        self.cancel_button.Enable(False)
        progress_row = wx.BoxSizer(wx.HORIZONTAL)
        progress_row.Add(self.progress, 1, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        progress_row.Add(self.pause_button, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        progress_row.Add(self.cancel_button, 0, wx.ALIGN_CENTER_VERTICAL)

        self.status_panel = wx.Panel(panel)
        self.status = StatusBox(self.status_panel, self.announcer)
        status_sizer = wx.BoxSizer(wx.VERTICAL)
        status_sizer.Add(self.status.control, 1, wx.EXPAND)
        self.status_panel.SetSizer(status_sizer)

        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(label, 0, wx.ALL, 8)
        sizer.Add(self.document, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        sizer.Add(page_row, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.page_status, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(progress_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(self.status_panel, 0, wx.EXPAND | wx.ALL, 8)
        panel.SetSizer(sizer)

    def _bind_events(self) -> None:
        self.Bind(wx.EVT_MENU, self.on_open, id=wx.ID_OPEN)
        self.Bind(wx.EVT_MENU, self.on_open_multiple, id=ID_OPEN_MULTIPLE)
        self.Bind(wx.EVT_MENU, self.on_save, id=wx.ID_SAVE)
        self.Bind(wx.EVT_MENU, self.on_save_as, id=wx.ID_SAVEAS)
        self.Bind(wx.EVT_MENU, lambda _e: self.on_export("txt"), id=ID_EXPORT_TXT)
        self.Bind(wx.EVT_MENU, lambda _e: self.on_export("docx"), id=ID_EXPORT_WORD)
        self.Bind(wx.EVT_MENU, lambda _e: self.on_export("html"), id=ID_EXPORT_HTML)
        self.Bind(wx.EVT_MENU, lambda _e: self.on_export("markdown"), id=ID_EXPORT_MARKDOWN)
        self.Bind(wx.EVT_MENU, lambda _e: self.on_export("pdf"), id=ID_EXPORT_PDF)
        self.Bind(wx.EVT_MENU, self.on_export_epub, id=ID_EXPORT_EPUB)
        self.Bind(wx.EVT_MENU, self.on_export_semantic_docx, id=ID_EXPORT_SEMANTIC_DOCX)
        self.Bind(wx.EVT_MENU, self.on_export_table_csv, id=ID_EXPORT_TABLE_CSV)
        self.Bind(wx.EVT_MENU, self.on_export_table_xlsx, id=ID_EXPORT_TABLE_XLSX)
        self.Bind(wx.EVT_MENU, lambda _e: self.Close(), id=wx.ID_EXIT)

        self.Bind(wx.EVT_MENU, self.on_undo, id=wx.ID_UNDO)
        self.Bind(wx.EVT_MENU, self.on_redo, id=wx.ID_REDO)
        self.Bind(wx.EVT_MENU, self.on_cut, id=wx.ID_CUT)
        self.Bind(wx.EVT_MENU, self.on_copy, id=wx.ID_COPY)
        self.Bind(wx.EVT_MENU, self.on_paste, id=wx.ID_PASTE)
        self.Bind(wx.EVT_MENU, self.on_select_all, id=wx.ID_SELECTALL)
        self.Bind(wx.EVT_MENU, self.on_find, id=ID_FIND)
        self.Bind(wx.EVT_MENU, self.on_replace, id=ID_REPLACE)
        self.Bind(wx.EVT_MENU, self.on_linearize, id=ID_LINEARIZE)

        self.Bind(wx.EVT_MENU, self.on_toggle_status, id=ID_SHOW_STATUS)
        self.Bind(wx.EVT_MENU, self.on_reading_appearance, id=ID_READING_APPEARANCE)
        self.Bind(wx.EVT_MENU, lambda _e: self.document.SetFocus(), id=ID_FOCUS_DOCUMENT)
        self.Bind(wx.EVT_MENU, self.on_focus_status, id=ID_FOCUS_STATUS)

        self.Bind(wx.EVT_MENU, self.on_recognize, id=ID_RECOGNIZE)
        self.Bind(wx.EVT_MENU, self.on_latest_page, id=ID_LATEST_PAGE)
        self.Bind(wx.EVT_MENU, self.on_previous_page, id=ID_PREV_PAGE)
        self.Bind(wx.EVT_MENU, self.on_next_page, id=ID_NEXT_PAGE)
        self.Bind(wx.EVT_MENU, self.on_go_to_page, id=ID_GO_TO_PAGE)
        self.Bind(wx.EVT_MENU, self.on_statistics, id=ID_STATISTICS)
        self.Bind(wx.EVT_MENU, self.on_clear_recent, id=ID_CLEAR_RECENT)
        for number, item_id in enumerate(self._recent_ids):
            self.Bind(wx.EVT_MENU, lambda _e, index=number: self.on_open_recent(index), id=item_id)
        self.previous_page.Bind(wx.EVT_BUTTON, self.on_previous_page)
        self.next_page.Bind(wx.EVT_BUTTON, self.on_next_page)
        self.Bind(wx.EVT_MENU, self.on_online_correction, id=ID_CORRECT_API)
        self.Bind(wx.EVT_MENU, self.on_cancel_api, id=ID_CANCEL_API)
        self.Bind(wx.EVT_MENU, self.on_batch, id=ID_BATCH)
        self.Bind(wx.EVT_MENU, self.on_ai_descriptions, id=ID_AI_DESCRIPTIONS)
        self.Bind(wx.EVT_MENU, self.on_structure, id=ID_PRO_STRUCTURE)
        self.Bind(wx.EVT_MENU, self.on_tables, id=ID_PRO_TABLES)
        self.Bind(wx.EVT_MENU, self.on_proofreading, id=ID_PRO_PROOFREAD)
        self.Bind(wx.EVT_MENU, self.on_translation, id=ID_PRO_TRANSLATE)
        self.Bind(wx.EVT_MENU, self.on_language_profile, id=ID_PRO_LANGUAGES)
        self.Bind(wx.EVT_MENU, self.on_large_documents, id=ID_PRO_LARGE)
        self.Bind(wx.EVT_MENU, self.on_advanced_batch, id=ID_PRO_ADVANCED_BATCH)
        self.Bind(wx.EVT_MENU, self.on_folder_monitor, id=ID_PRO_MONITOR)
        self.Bind(wx.EVT_MENU, self.on_verify_pdf, id=ID_PRO_VERIFY_PDF)
        self.Bind(wx.EVT_MENU, self.on_pause_recognition, id=ID_PAUSE_RECOGNITION)
        self.Bind(wx.EVT_MENU, self.on_cancel_recognition, id=ID_CANCEL_RECOGNITION)
        self.pause_button.Bind(wx.EVT_BUTTON, self.on_pause_recognition)
        self.cancel_button.Bind(wx.EVT_BUTTON, self.on_cancel_recognition)

        self.Bind(wx.EVT_MENU, self.on_review, id=ID_REVIEW)
        self.Bind(wx.EVT_MENU, self.on_next_check, id=ID_NEXT_CHECK)
        self.Bind(wx.EVT_MENU, self.on_previous_check, id=ID_PREV_CHECK)

        self.Bind(wx.EVT_MENU, self.on_accessibility_settings, id=ID_A11Y_SETTINGS)
        self.Bind(wx.EVT_MENU, self.on_api_settings, id=ID_API_SETTINGS)
        self.Bind(wx.EVT_MENU, self.on_app_settings, id=ID_APP_SETTINGS)

        self.Bind(wx.EVT_MENU, lambda _e: self.open_help("index.html"), id=ID_HELP_INDEX)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_help("shortcuts.html"), id=ID_SHORTCUTS)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_help("accessibility.html"), id=ID_ACCESSIBILITY_GUIDE)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_help("offline-and-api.html"), id=ID_OFFLINE_HELP)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_help("troubleshooting.html"), id=ID_TROUBLESHOOTING)
        self.Bind(wx.EVT_MENU, self.on_diagnostics, id=ID_DIAGNOSTICS)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_help("report-problem.html"), id=ID_REPORT_PROBLEM)
        self.Bind(wx.EVT_MENU, self.on_updates, id=ID_UPDATES)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_help("contact.html"), id=ID_CONTACT)
        self.Bind(wx.EVT_MENU, self.on_license, id=ID_LICENSE)
        self.Bind(wx.EVT_MENU, self.on_enter_key, id=ID_ENTER_KEY)
        self.Bind(wx.EVT_MENU, self.on_about, id=wx.ID_ABOUT)

        self.document.Bind(wx.EVT_TEXT, self._on_text)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_SHOW, self._on_show)
        self.Bind(wx.EVT_CLOSE, self._on_close)

    # ---------------------------------------------------------------- settings

    def _apply_settings(self) -> None:
        apply_document_appearance(
            self.document,
            str(self.settings.get("DocumentFontFamily")),
            float(self.settings.get("DocumentFontSize")),
            bool(self.settings.get("DocumentBold")),
            str(self.settings.get("ReadingColors")),
        )
        self._apply_interface_font_size()
        self.set_status_bar_visible(bool(self.settings.get("ShowStatusBar")), save=False, announce=False)
        self.show_status_item.Check(bool(self.settings.get("ShowStatusBar")))

    def _apply_interface_font_size(self) -> None:
        try:
            size = int(float(self.settings.get("InterfaceFontSize")))
        except (TypeError, ValueError):
            size = 14
        for control in self._interface_controls(self):
            font = control.GetFont()
            if font.IsOk():
                font.SetPointSize(size)
                control.SetFont(font)

    def _interface_controls(self, window: wx.Window):
        for child in window.GetChildren():
            if child is self.document:
                continue
            if isinstance(child, (wx.StaticText, wx.Button, wx.CheckBox, wx.Choice, wx.TextCtrl, wx.SpinCtrl)):
                yield child
            yield from self._interface_controls(child)

    def set_status_bar_visible(self, visible: bool, save: bool = True, announce: bool = True) -> None:
        self.status_panel.Show(visible)
        if hasattr(self, "show_status_item"):
            self.show_status_item.Check(visible)
        self.Layout()
        if save:
            self.settings.set("ShowStatusBar", visible)
            self.settings.save()
        if announce:
            self.status.say(tr("Status bar shown.") if visible
                            else tr("Status bar hidden. Press Shift+F6 to show the current status."))

    # ---------------------------------------------------------------- title

    def _update_title(self) -> None:
        name = self.path.name if self.path else tr("Untitled")
        self.SetTitle((name + (" *" if self._dirty else "")) + " - TextBridge")

    def _on_text(self, _event: wx.CommandEvent) -> None:
        if self._loading:
            return
        if not self._dirty:
            self._dirty = True
            self._update_title()

    # ---------------------------------------------------------------- files

    def _confirm_discard(self) -> bool:
        if not self._dirty:
            return True
        box = wx.MessageDialog(
            self,
            tr("Save the recognized text before continuing? Choose No to discard unsaved text, or Cancel to keep working."),
            tr("TextBridge — Unsaved text"),
            wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION,
        )
        box.SetYesNoCancelLabels(tr("Save"), tr("No"), tr("Cancel"))
        try:
            result = box.ShowModal()
        finally:
            box.Destroy()
        if result == wx.ID_CANCEL:
            return False
        if result == wx.ID_YES:
            return self.save()
        return True

    def _wildcard(self) -> str:
        return (f"{tr('Text files')} (*.txt;*.md;*.csv;*.json;*.log)|*.txt;*.md;*.csv;*.json;*.log|"
                f"{tr('All files')} (*.*)|*.*")

    def _busy(self) -> bool:
        """True while recognition or a PDF export is running. Says so, so the reason is heard."""
        if self._recognition_token is None and self._export_token is None:
            return False
        self.status.say(tr("Recognition or an export is running. Wait for it to finish, or press "
                           "Escape to stop it, before opening another document."))
        return True

    # ---------------------------------------------------------------- recent documents

    def _recent_paths(self) -> list[str]:
        saved = self.settings.get("RecentFiles")
        if not isinstance(saved, list):
            return []
        return [str(item) for item in saved if isinstance(item, str) and item.strip()][:MAX_RECENT]

    def _remember_recent(self, path: Path) -> None:
        try:
            text = str(Path(path).resolve())
        except OSError:
            text = str(path)
        recent = [item for item in self._recent_paths() if item.lower() != text.lower()]
        recent.insert(0, text)
        self.settings.set("RecentFiles", recent[:MAX_RECENT])
        self.settings.save()
        self._rebuild_recent_menu()

    def _rebuild_recent_menu(self) -> None:
        for item in list(self.recent_menu.GetMenuItems()):
            self.recent_menu.Delete(item)
        recent = self._recent_paths()
        if not recent:
            empty = self.recent_menu.Append(wx.ID_ANY, menu_label("No recent documents"))
            empty.Enable(False)
            return
        for number, text in enumerate(recent, 1):
            # The number is the access key, so "Alt, F, R, 2" opens the second document.
            self.recent_menu.Append(self._recent_ids[number - 1],
                                    f"&{number} " + text.replace("&", "&&"))
        self.recent_menu.AppendSeparator()
        self.recent_menu.Append(ID_CLEAR_RECENT, menu_label("_Clear recent documents"))

    def on_open_recent(self, index: int) -> None:
        recent = self._recent_paths()
        if index < 0 or index >= len(recent) or self._busy():
            return
        path = Path(recent[index])
        if not path.is_file():
            self.settings.set("RecentFiles", [item for item in recent if item != recent[index]])
            self.settings.save()
            self._rebuild_recent_menu()
            message = tr("The file could not be found: {0}", path)
            self.status.say(message, speak=False)
            notify(self, message)
            self.document.SetFocus()
            return
        if not self._confirm_discard():
            return
        self.open_path(path)

    def on_clear_recent(self, _event: Optional[wx.CommandEvent] = None) -> None:
        self.settings.set("RecentFiles", [])
        self.settings.save()
        self._rebuild_recent_menu()
        self.status.say(tr("The list of recent documents was cleared. No file was deleted."))

    def on_open(self, _event: wx.CommandEvent) -> None:
        if self._busy():
            return
        if not self._confirm_discard():
            return
        with wx.FileDialog(self, tr("Open Document"), wildcard=supported_wildcard(),
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self.open_path(Path(dialog.GetPath()))

    def open_path(self, path: Path, announce: bool = True) -> bool:
        path = Path(path)
        if self._busy():
            return False
        kind = document_kind(path)
        if kind in ("pdf", "image"):
            if not path.is_file():
                message = tr("The file could not be found: {0}", path)
                self.status.say(message, speak=False)
                notify(self, message)
                return False
            self._loading = True
            try:
                self.document.ChangeValue("")
            finally:
                self._loading = False
            self.path = path
            self._text_path = None
            self._dirty = False
            self._recognition = None
            self._update_title()
            self._remember_recent(path)
            if announce:
                self.status.say(tr("Opened {0}. Press Ctrl+R to read its text.", path))
            self.document.SetFocus()
            return True
        if path.suffix.lower() not in TEXT_SUFFIXES:
            message = tr("This file type is not supported. Open a PDF, an image, or a text file.")
            self.status.say(message, speak=False)
            notify(self, message)
            return False
        try:
            data = path.read_bytes()
            if b"\x00" in data[:4096]:
                raise ValueError(tr("This is not a plain text file."))
            text = self._decode(data)
        except (OSError, ValueError) as error:
            message = tr("Could not open {0}. {1}", path, error)
            self.status.say(message, speak=False)
            notify(self, message)
            return False
        self._loading = True
        try:
            self.document.ChangeValue(text)
        finally:
            self._loading = False
        self.path = path
        self._text_path = None
        self._recognition = None
        self._dirty = False
        self._update_title()
        self._remember_recent(path)
        if announce:
            self.status.say(tr("Opened {0}.", path))
        self.document.SetInsertionPoint(0)
        self.document.SetFocus()
        return True

    @staticmethod
    def _decode(data: bytes) -> str:
        for encoding in ("utf-8-sig", "utf-8", "cp1256", "cp1252"):
            try:
                return data.decode(encoding)
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", errors="replace")

    def on_open_multiple(self, _event: wx.CommandEvent) -> None:
        if self._busy():
            return
        if not self._confirm_discard():
            return
        with wx.FileDialog(self, tr("Open Multiple Documents"), wildcard=self._wildcard(),
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST | wx.FD_MULTIPLE) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            selected = [Path(name) for name in dialog.GetPaths()]
        parts = []
        skipped = 0
        for path in selected:
            if path.suffix.lower() not in TEXT_SUFFIXES:
                skipped += 1
                continue
            try:
                data = path.read_bytes()
                if b"\x00" in data[:4096]:
                    raise ValueError(tr("This is not a plain text file."))
                parts.append(f"===== {path.name} =====\n{self._decode(data)}")
            except (OSError, ValueError):
                skipped += 1
        if not parts:
            message = tr("No text files could be opened.")
            self.status.say(message, speak=False)
            notify(self, message)
            return
        self._loading = True
        try:
            self.document.ChangeValue("\n\n".join(parts))
        finally:
            self._loading = False
        self.path = None
        self._text_path = None
        self._recognition = None
        self._dirty = True
        self._update_title()
        if skipped:
            self.status.say(tr("Opened {0} files. {1} could not be opened.", len(parts), skipped))
        else:
            self.status.say(tr("Opened {0} files.", len(parts)))
        self.document.SetInsertionPoint(0)
        self.document.SetFocus()

    def _source_is_scan(self) -> bool:
        return self.path is not None and is_ocr_source(self.path)

    def save(self) -> bool:
        if self._text_path is not None:
            return self.save_to(self._text_path)
        if self.path is None or self._source_is_scan():
            # The text of a PDF or image needs its own file. Saving over the scan would destroy it.
            return self.save_as()
        return self.save_to(self.path)

    def save_to(self, path: Path) -> bool:
        path = Path(path)
        if not path.suffix:
            path = path.with_suffix(".txt")
        try:
            ensure_not_source(path, self.path if self._source_is_scan() else None)
            if is_ocr_source(path):
                raise ExportError("a PDF or image file cannot hold the recognized text")
        except ExportError:
            message = tr("The recognized text cannot be saved over a PDF or image file. Choose "
                         "another name, for example one ending in .txt. Nothing was changed.")
            self.status.say(message, speak=False)
            notify(self, message)
            return False
        try:
            path.write_text(self.document.GetValue(), encoding="utf-8", newline="\n")
        except OSError as error:
            message = tr("Could not save {0}. Choose a writable location and try again.", path)
            self.status.say(message, speak=False)
            notify(self, message)
            return False
        if self._source_is_scan():
            # Keep the scan as the open document, so recognition, page navigation and the
            # searchable PDF export still know their source.
            self._text_path = path
        else:
            self.path = path
        self._dirty = False
        self._update_title()
        self.status.say(tr("Saved {0}.", path))
        return True

    def save_as(self) -> bool:
        if self._text_path is not None:
            default = self._text_path.name
        elif self._source_is_scan():
            default = self.path.stem + ".txt"
        else:
            default = self.path.name if self.path else "recognized-text.txt"
        with wx.FileDialog(self, tr("Save Recognized Text"), defaultFile=default,
                           wildcard=f"{tr('Text files')} (*.txt)|*.txt|{tr('All files')} (*.*)|*.*",
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return False
            return self.save_to(Path(dialog.GetPath()))

    def on_save(self, _event: wx.CommandEvent) -> None:
        self.save()

    def on_save_as(self, _event: wx.CommandEvent) -> None:
        self.save_as()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE and (
                self._recognition_token is not None or self._export_token is not None):
            self.on_cancel_recognition(None)
            return
        event.Skip()

    def _on_close(self, event: wx.CloseEvent) -> None:
        if getattr(self, "_updating", False):
            self._closing = True
            event.Skip()
            return
        if self._recognition_token is not None or self._export_token is not None:
            if not confirm(self, tr("A recognition or export is running. Stop it and close TextBridge? "
                                    "Finished pages and files are kept.")):
                event.Veto()
                return
            if self._recognition_token is not None:
                self._recognition_token.cancel()
            if self._export_token is not None:
                self._export_token.cancel()
        if self._dirty:
            if not self._confirm_discard():
                event.Veto()
                return
        self._closing = True
        event.Skip()

    # ---------------------------------------------------------------- editing

    def on_undo(self, _event: wx.CommandEvent) -> None:
        if self.document.CanUndo():
            self.document.Undo()
        else:
            self.status.say(tr("Nothing to undo."))

    def on_redo(self, _event: wx.CommandEvent) -> None:
        if self.document.CanRedo():
            self.document.Redo()
        else:
            self.status.say(tr("Nothing to redo."))

    def on_cut(self, _event: wx.CommandEvent) -> None:
        if not self.document.GetStringSelection():
            self.status.say(tr("Select text before using Cut or Copy."))
            return
        self.document.Cut()
        self.status.say(tr("Selected text cut."))

    def on_copy(self, _event: wx.CommandEvent) -> None:
        if not self.document.GetStringSelection():
            self.status.say(tr("Select text before using Cut or Copy."))
            return
        self.document.Copy()
        self.status.say(tr("Selected text copied."))

    def on_paste(self, _event: wx.CommandEvent) -> None:
        self.document.Paste()

    def on_select_all(self, _event: wx.CommandEvent) -> None:
        self.document.SelectAll()

    def on_find(self, _event: wx.CommandEvent) -> None:
        show_find_replace(self, self.document, self.announcer, replace=False)
        self.document.SetFocus()

    def on_replace(self, _event: wx.CommandEvent) -> None:
        show_find_replace(self, self.document, self.announcer, replace=True)
        self.document.SetFocus()

    def on_linearize(self, _event: wx.CommandEvent) -> None:
        start, end = self.document.GetSelection()
        selected = self.document.GetStringSelection()
        if not selected.strip():
            self.status.say(tr("Select the table text first. Tab-separated, pipe-separated, or aligned columns are supported."))
            self.document.SetFocus()
            return
        rows = []
        for number, line in enumerate((line for line in selected.splitlines() if line.strip()), 1):
            if "\t" in line:
                cells = [cell.strip() for cell in line.split("\t")]
            elif "|" in line:
                cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            else:
                cells = [cell.strip() for cell in re.split(r"\s{2,}", line.strip())]
            columns = "; ".join(tr("Column {0}: {1}", index, cell)
                                for index, cell in enumerate(cells, 1))
            rows.append(tr("Row {0}: {1}", number, columns))
        linear = "\n".join(rows)
        self.document.Replace(start, end, linear)
        self.status.say(tr("Selected table text was converted to an accessible linear representation."))
        self.document.SetFocus()

    # ---------------------------------------------------------------- view

    def on_toggle_status(self, _event: wx.CommandEvent) -> None:
        self.set_status_bar_visible(not self.status_panel.IsShown())

    def on_focus_status(self, _event: wx.CommandEvent) -> None:
        if not self.status_panel.IsShown():
            self.set_status_bar_visible(True)
        self.status.control.SetFocus()

    def on_reading_appearance(self, _event: wx.CommandEvent) -> None:
        if show_modal(ReadingAppearanceDialog(self, self.announcer, self.settings)) == wx.ID_OK:
            self._apply_settings()
            self.status.say(tr("Reading appearance updated."))
        self.document.SetFocus()

    # ---------------------------------------------------------------- recognition and review

    def on_language(self, code: str) -> None:
        if code not in self._language_items:
            return
        self.settings.set("OcrLanguages", code)
        self.settings.save()
        for item_id, _label in self._language_items.values():
            self.language_menu.Check(item_id, False)
        self.language_menu.Check(self._language_items[code][0], True)
        self.status.say(tr("OCR language profile set to {0}.", tr(self._language_items[code][1])))

    # ---------------------------------------------------------------- recognition

    def on_recognize(self, _event: Optional[wx.CommandEvent] = None) -> None:
        if self._recognition_thread is not None:
            self.status.say(tr("Text recognition is already running."))
            return
        if not self._confirm_discard():
            return
        path: Optional[Path] = None
        if self.path is not None and self.path.is_file() and is_ocr_source(self.path):
            path = self.path
            self._loading = True
            try:
                self.document.ChangeValue("")
            finally:
                self._loading = False
        else:
            path = self._choose_ocr_source()
            if path is None:
                return
        self._start_recognition(path)

    def _choose_ocr_source(self) -> Optional[Path]:
        with wx.FileDialog(self, tr("Open Document for Recognition"), wildcard=supported_wildcard(),
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return None
            path = Path(dialog.GetPath())
        if not self.open_path(path, announce=False):
            return None
        return path

    def _start_recognition(self, path: Path) -> None:
        options = RecognitionOptions.from_settings(self.settings)
        self._recognition = None
        self._total_pages = 0
        self._progress_started = time.monotonic()
        self._cadence = OcrAnnouncementCadence()
        self._pause_event.clear()
        self._recognition_token = CancellationToken()
        self.progress.SetValue(0)
        self.page_status.SetLabel(tr("Recognition started."))
        self._set_recognition_running(True)
        self.status.say(tr("Recognition started. Text is added as each page finishes."))
        token = self._recognition_token
        thread = threading.Thread(target=self._recognize_work, args=(Path(path), options, token),
                                  name="TextBridgeRecognition", daemon=True)
        self._recognition_thread = thread
        thread.start()

    def _recognize_work(self, path: Path, options: RecognitionOptions, token: CancellationToken) -> None:
        engine: Optional[PaddleEngine] = None
        try:
            engine = PaddleEngine()
            self._recognition_engine = engine
            job = RecognitionJob(engine, options, message_language=self._message_language,
                                 pause_event=self._pause_event)
            document = job.run(
                [path], token,
                progress=lambda value: self._post(self._on_progress, value),
                page_done=lambda page: self._post(self._on_page_done, page),
            )
            self._post(self._recognition_finished, document, None)
        except OperationCancelled:
            self._post(self._recognition_finished, None, "cancelled")
        except Exception as error:  # noqa: BLE001 - a broken page must never end the program
            self._post(self._recognition_finished, None, str(error))
        finally:
            if engine is not None:
                engine.close()
            self._recognition_engine = None

    def _post(self, function, *args) -> None:
        """Queues work for the window thread, and does nothing when the window is closing."""
        if self._closing:
            return
        try:
            wx.CallAfter(function, *args)
        except Exception:
            pass

    def _set_recognition_running(self, running: bool) -> None:
        self.pause_button.Enable(running)
        self.cancel_button.Enable(running)
        self.pause_button.SetLabel(tr("Pause"))
        self.document.SetEditable(not running)
        bar = self.GetMenuBar()
        if bar is not None:
            for item_id in (ID_RECOGNIZE, ID_BATCH, ID_AI_DESCRIPTIONS, ID_EXPORT_TXT, ID_EXPORT_WORD,
                            ID_EXPORT_HTML, ID_EXPORT_MARKDOWN, ID_EXPORT_PDF, ID_EXPORT_EPUB,
                            ID_EXPORT_SEMANTIC_DOCX, ID_EXPORT_TABLE_CSV, ID_EXPORT_TABLE_XLSX,
                            ID_PRO_STRUCTURE, ID_PRO_TABLES, ID_PRO_PROOFREAD, ID_PRO_TRANSLATE,
                            ID_PRO_LANGUAGES, ID_PRO_LARGE, ID_PRO_ADVANCED_BATCH, ID_PRO_MONITOR,
                            ID_PRO_VERIFY_PDF):
                bar.Enable(item_id, not running)

    def _on_progress(self, progress: OcrProgress) -> None:
        if self._closing:
            return
        self.progress.SetValue(int(progress.percent))
        if progress.total_pages > 0:
            self._total_pages = progress.total_pages
            self.page_status.SetLabel(tr("Page {0} of {1}", progress.page, progress.total_pages))
        announce = bool(self.settings.get("AnnounceOcrProgress"))
        elapsed = time.monotonic() - self._progress_started
        interval = int(self.settings.get("ProgressAnnouncementSeconds"))
        page_completed = progress.stage is OcrStage.PAGE_COMPLETED
        if self._cadence.due(elapsed, interval, page_completed):
            self.status.say(progress.message(self._message_language), speak=announce)

    def _on_page_done(self, page: RecognizedPage) -> None:
        if self._closing or self._recognition_thread is None:
            return
        total = self._total_pages or page.number
        chunk = page_chunk(page.text, page.number, total, True, self._message_language)
        self._loading = True
        try:
            self.document.SetInsertionPointEnd()
            self.document.WriteText(chunk)
        finally:
            self._loading = False
        if bool(self.settings.get("FollowRecognizedPages")):
            self.document.ShowPosition(self.document.GetLastPosition())

    def _recognition_finished(self, document: Optional[RecognitionDocument],
                              error: Optional[str]) -> None:
        if self._closing:
            return
        self._recognition_thread = None
        self._recognition_token = None
        self._pause_event.clear()
        self._set_recognition_running(False)
        if error == "cancelled":
            self.progress.SetValue(0)
            self._dirty = bool(self.document.GetValue().strip())
            self._update_title()
            self.page_status.SetLabel(tr("Recognition stopped. Finished pages are kept."))
            self.status.say(tr("Recognition was stopped. Pages already finished are kept, and the next "
                               "run continues from them."))
            self.document.SetFocus()
            return
        if error:
            self.progress.SetValue(0)
            self._dirty = bool(self.document.GetValue().strip())
            self._update_title()
            self.page_status.SetLabel(tr("Recognition failed."))
            message = tr("Recognition failed: {0}", error)
            self.status.say(message, speak=False)
            notify(self, message)
            self.document.SetFocus()
            return
        assert document is not None
        self._loading = True
        try:
            self.document.ChangeValue(document.plain_text)
        finally:
            self._loading = False
        self._recognition = document
        self._dirty = True
        self._update_title()
        self.progress.SetValue(100)
        self.page_status.SetLabel(tr("{0} pages recognized.", document.page_count))
        self.status.say(tr("Recognition finished. {0} pages were added. Press F4 to review "
                           "low-confidence words.", document.page_count))
        if document.pages and bool(self.settings.get("FollowRecognizedPages")):
            self._go_to_page(len(document.pages) - 1, announce=False)

    def on_pause_recognition(self, _event: Optional[wx.CommandEvent] = None) -> None:
        if self._recognition_thread is None:
            return
        if self._pause_event.is_set():
            self._pause_event.clear()
            self.pause_button.SetLabel(tr("Pause"))
            self.status.say(tr("Recognition will continue."))
        else:
            self._pause_event.set()
            self.pause_button.SetLabel(tr("Resume"))
            self.status.say(tr("Recognition will pause after the current page."))

    def on_cancel_recognition(self, _event: Optional[wx.CommandEvent] = None) -> None:
        if self._recognition_token is not None:
            self._recognition_token.cancel()
            self.pause_button.Enable(False)
            self.cancel_button.Enable(False)
            self.status.say(tr("Stopping recognition. Finished pages are kept."))
            return
        if self._export_token is not None:
            self._export_token.cancel()
            self.status.say(tr("Stopping the export..."))
            return
        self.status.say(tr("There is nothing to cancel."))

    # ---------------------------------------------------------------- pages

    def _pages(self) -> list[RecognizedPage]:
        if self._recognition is None:
            return []
        if self._text_matches_recognition():
            return list(self._recognition.pages)
        # The text was edited, so the saved page positions are out of date. Find the pages again.
        return realign_pages(self._recognition, self.document.GetValue())

    def _go_to_page(self, index: int, announce: bool = True) -> None:
        pages = self._pages()
        if not pages:
            self.status.say(tr("No completed page is available yet."))
            return
        index = max(0, min(len(pages) - 1, index))
        page = pages[index]
        position = max(0, min(len(self.document.GetValue()), page.start))
        self.document.SetInsertionPoint(position)
        self.document.SetSelection(position, position)
        self.document.ShowPosition(position)
        if announce:
            self.status.say(tr("Page {0} of {1}.", page.number, len(pages)))
        if announce:
            self.document.SetFocus()

    def _page_index_at(self, position: int) -> int:
        pages = self._pages()
        for index, page in enumerate(pages):
            if position < page.end:
                return index
        return max(0, len(pages) - 1)

    def on_latest_page(self, _event: Optional[wx.CommandEvent] = None) -> None:
        pages = self._pages()
        if not pages:
            self.status.say(tr("No completed page is available yet."))
            return
        self._go_to_page(len(pages) - 1)

    def on_previous_page(self, _event: Optional[wx.CommandEvent] = None) -> None:
        pages = self._pages()
        if not pages:
            self.status.say(tr("No completed page is available yet."))
            return
        index = self._page_index_at(self.document.GetInsertionPoint())
        if index <= 0:
            self.status.say(tr("There is no other completed page in that direction."))
            return
        self._go_to_page(index - 1)

    def on_go_to_page(self, _event: Optional[wx.CommandEvent] = None) -> None:
        pages = self._pages()
        if not pages:
            self.status.say(tr("No completed page is available yet."))
            return
        current = self._page_index_at(self.document.GetInsertionPoint()) + 1
        with wx.TextEntryDialog(self, tr("Page number, from 1 to {0}:", len(pages)),
                                tr("Go to Page"), str(current)) as dialog:
            translate_buttons(dialog)
            if dialog.ShowModal() != wx.ID_OK:
                self.document.SetFocus()
                return
            typed = dialog.GetValue().strip()
        try:
            number = int(typed)  # int() also reads Arabic-Indic digits
        except ValueError:
            number = 0
        if number < 1 or number > len(pages):
            message = tr("Type a page number from 1 to {0}.", len(pages))
            self.status.say(message, speak=False)
            notify(self, message)
            self.document.SetFocus()
            return
        self._go_to_page(number - 1)

    def on_statistics(self, _event: Optional[wx.CommandEvent] = None) -> None:
        text = self.document.GetValue()
        selected = self.document.GetStringSelection()
        lines = [
            tr("Words: {0}", len(text.split())),
            tr("Characters: {0}", len(text)),
            tr("Characters without spaces: {0}", sum(1 for letter in text if not letter.isspace())),
            tr("Lines: {0}", len(text.splitlines())),
            tr("Paragraphs: {0}", len([part for part in re.split(r"\n\s*\n", text) if part.strip()])),
        ]
        if self._recognition is not None and self._recognition.pages:
            lines.append(tr("Recognized pages: {0}", self._recognition.page_count))
            uncertain = sum(1 for _word in self._recognition.low_confidence_words(self._review_threshold()))
            lines.append(tr("Words to check (low confidence): {0}", uncertain))
        if selected:
            lines.extend(["", tr("Selected text"), tr("Words: {0}", len(selected.split())),
                          tr("Characters: {0}", len(selected))])
        self.status.say(tr("Document statistics: {0} words, {1} characters.", len(text.split()), len(text)),
                        speak=False)
        show_report(self, self.announcer, tr("Document Statistics"), "\n".join(lines))
        self.document.SetFocus()

    def on_next_page(self, _event: Optional[wx.CommandEvent] = None) -> None:
        pages = self._pages()
        if not pages:
            self.status.say(tr("No completed page is available yet."))
            return
        index = self._page_index_at(self.document.GetInsertionPoint())
        if index >= len(pages) - 1:
            self.status.say(tr("There is no other completed page in that direction."))
            return
        self._go_to_page(index + 1)

    # ---------------------------------------------------------------- review

    def _review_threshold(self) -> float:
        try:
            return float(self.settings.get("LowConfidenceThreshold"))
        except (TypeError, ValueError):
            return 70.0

    def _review_locations(self) -> list[tuple]:
        if self._recognition is None:
            return []
        return self._recognition.review_locations(self.document.GetValue(), self._review_threshold())

    def on_review(self, _event: Optional[wx.CommandEvent] = None) -> None:
        locations = self._review_locations()
        if not locations:
            self.on_no_review_text(None)
            return
        show_review(self, self.announcer, self.document.GetValue(), locations,
                    self._review_threshold(), self._select_review_word)
        self.document.SetFocus()

    def _select_review_word(self, word, offset: int, speak: bool = True) -> None:
        self.document.SetInsertionPoint(offset)
        self.document.SetSelection(offset, offset + len(word.text))
        self.document.ShowPosition(offset)
        self.document.SetFocus()
        if speak:
            self.status.say(tr("Word {0}, page {1}, {2} percent confidence.",
                               word.text, word.page, max(0, int(round(word.confidence)))))

    def _move_check(self, direction: int) -> None:
        locations = self._review_locations()
        if not locations:
            self.on_no_review_text(None)
            return
        cursor = self.document.GetInsertionPoint()
        if direction > 0:
            later = [(word, offset) for word, offset in locations if offset > cursor]
            word, offset = later[0] if later else locations[0]
        else:
            earlier = [(word, offset) for word, offset in locations if offset < cursor]
            word, offset = earlier[-1] if earlier else locations[-1]
        self._select_review_word(word, offset, speak=False)
        index = next((number for number, item in enumerate(locations, 1) if item == (word, offset)), 1)
        self.status.say(tr("Text to check {0} of {1}. {2}, page {3}, {4} percent confidence.",
                           index, len(locations), word.text, word.page,
                           max(0, int(round(word.confidence)))))

    def on_next_check(self, _event: Optional[wx.CommandEvent] = None) -> None:
        self._move_check(1)

    def on_previous_check(self, _event: Optional[wx.CommandEvent] = None) -> None:
        self._move_check(-1)

    def on_online_correction(self, _event: Optional[wx.CommandEvent] = None) -> None:
        """Sends only the selected text, with permission and confirmation, and applies a reviewed answer."""
        start, end = self.document.GetSelection()
        if start == end:
            self._online_correction_problem(tr("Select the text you want to correct first."))
            return
        selected = self.document.GetRange(start, end)
        if not selected.strip():
            self._online_correction_problem(tr("The selection contains no text to correct."))
            return
        if bool(self.settings.get("OfflineOnlyMode")):
            self._online_correction_problem(tr(
                "Offline only mode is on. Turn it off in Settings, Online correction and privacy, "
                "before using an online service."))
            return
        if not bool(self.settings.get("AllowApiOcrCorrection")):
            self._online_correction_problem(tr(
                "Online correction is not allowed yet. Turn on correction permission in Settings, "
                "Online correction and privacy."))
            return
        if not bool(self.settings.get("AllowApiDocumentContent")):
            self._online_correction_problem(tr(
                "Sending document text is not allowed yet. Turn on document text permission in "
                "Settings, Online correction and privacy."))
            return
        provider = str(self.settings.get("ApiProvider"))
        if provider not in text_correction.PROVIDERS:
            self._online_correction_problem(tr(
                "Choose OpenAI, Gemini or Groq in Settings, Online correction and privacy."))
            return
        try:
            key = get_secret(provider)
        except CredentialError as error:
            self._online_correction_problem(str(error))
            return
        if not key:
            self._online_correction_problem(tr(
                "No API key is saved for {0}. Add your own key in Settings, Online correction and "
                "privacy.", provider))
            return
        try:
            text_correction.check_length(selected)
        except text_correction.AiError as error:
            self._online_correction_problem(str(error))
            return
        if not confirm(self, tr(
                "Send {0} characters of the selected text to {1} for correction? Your own provider "
                "account may have quotas or charges. Only this selection is sent.", len(selected), provider),
                tr("Online correction")):
            self.status.say(tr("No text was sent. Your local text is unchanged."))
            self.document.SetFocus()
            return
        model = str(self.settings.get(PROVIDER_MODEL_SETTING[provider]) or "")
        options = text_correction.CorrectionOptions(provider=provider, model=model, language="auto")
        token = CancellationToken()
        self._api_token = token
        try:
            corrected = show_correction(self, self.announcer, selected, options, key, token,
                                        consent=True)
        finally:
            self._api_token = None
        if corrected is None:
            self.status.say(tr("The correction was not applied. Your local text is unchanged."))
            self.document.SetFocus()
            return
        if self.document.GetRange(start, end) != selected:
            self._online_correction_problem(tr(
                "The document changed while the correction was being reviewed, so nothing was replaced."))
            return
        # Selecting first and using WriteText makes the whole replacement a single undo step, so
        # one Ctrl+Z restores the exact original text.
        self.document.SetSelection(start, end)
        self.document.WriteText(corrected)
        self.document.SetSelection(start, start + len(corrected))
        self._dirty = True
        self._update_title()
        self.status.say(tr("The correction was applied to the selected text. Press Ctrl+Z to undo it."))
        self.document.SetFocus()

    def _online_correction_problem(self, message: str) -> None:
        """Shows a reason in text and in a standard message box, and keeps the document untouched."""
        self.status.say(message, speak=False)
        notify(self, message, tr("Online correction"))
        self.document.SetFocus()

    def on_cancel_api(self, _event: wx.CommandEvent) -> None:
        token = self._api_token
        if token is not None:
            token.cancel()
            self.status.say(tr("The online request was cancelled. Your local text is unchanged."))
        else:
            self.status.say(tr("There is no online request to cancel."))

    def on_no_review_text(self, _event: Optional[wx.CommandEvent] = None) -> None:
        self.status.say(tr("No text to check was found. If you edited the text, recognize the document again to refresh review locations."))

    # ---------------------------------------------------------------- export

    def _export_spec(self, kind: str) -> tuple[str, str, str]:
        """(dialog title, file dialog pattern, suffix) for one export format."""
        if kind == "docx":
            return (tr("Export Accessible Word"), f"{tr('Word documents')} (*.docx)|*.docx|{tr('All files')} (*.*)|*.*", ".docx")
        if kind == "html":
            return (tr("Export HTML"), f"{tr('HTML files')} (*.html)|*.html|{tr('All files')} (*.*)|*.*", ".html")
        if kind == "markdown":
            return (tr("Export Markdown"), f"{tr('Markdown files')} (*.md)|*.md|{tr('All files')} (*.*)|*.*", ".md")
        if kind == "pdf":
            return (tr("Export Searchable PDF"), f"{tr('PDF documents')} (*.pdf)|*.pdf|{tr('All files')} (*.*)|*.*", ".pdf")
        return (tr("Export Plain Text"), f"{tr('Text files')} (*.txt)|*.txt|{tr('All files')} (*.*)|*.*", ".txt")

    def on_export(self, kind: str) -> None:
        text = self.document.GetValue()
        if not text.strip():
            self.status.say(tr("There is no recognized text to export yet."))
            return
        has_pages = bool(self._recognition is not None and self._recognition.pages)
        if kind == "pdf" and not (has_pages and self.path is not None and is_ocr_source(self.path)):
            self.status.say(tr("Searchable PDF export needs recognized pages from a PDF or image. "
                               "Read text from the document first."))
            return
        title, wildcard, suffix = self._export_spec(kind)
        stem = self.path.stem if self.path is not None else tr("Recognized text")
        with wx.FileDialog(self, title, defaultFile=stem + suffix, wildcard=wildcard,
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            target = Path(dialog.GetPath())
        if not target.suffix:
            target = target.with_suffix(suffix)
        ranges = (self._recognition.page_ranges if has_pages and self._text_matches_recognition() else ())
        try:
            ensure_not_source(target, self.path)
            if kind == "pdf":
                self._start_pdf_export(target)
                return
            if kind == "docx":
                export_docx(target, text, title=stem, page_ranges=ranges, source=self.path)
            elif kind == "html":
                export_html(target, text, title=stem, page_ranges=ranges)
            elif kind == "markdown":
                export_markdown(target, text, title=stem, page_ranges=ranges)
            else:
                export_txt(target, text, source=self.path)
        except (ExportError, OSError) as error:
            message = tr("The export could not be saved: {0}", error)
            self.status.say(message, speak=False)
            notify(self, message)
            self.document.SetFocus()
            return
        self.status.say(tr("Saved {0}.", target))
        self.document.SetFocus()

    def _text_matches_recognition(self) -> bool:
        if self._recognition is None:
            return False
        current = self.document.GetValue().replace("\r\n", "\n")
        return current == self._recognition.plain_text.replace("\r\n", "\n")

    def _pages_for_pdf_export(self) -> list[RecognizedPage]:
        assert self._recognition is not None
        if self._text_matches_recognition():
            return list(self._recognition.pages)
        # The person corrected the text. Export the corrected text, even though the invisible
        # text layer then sits at the top of each page instead of exactly over the words.
        pages = []
        for page in realign_pages(self._recognition, self.document.GetValue()):
            if page.result is not None:
                pages.append(page)  # an unchanged page keeps its exact word positions
            else:
                pages.append(RecognizedPage(number=page.number, source=page.source, text=page.text))
        return pages

    def _start_pdf_export(self, target: Path) -> None:
        assert self._recognition is not None and self.path is not None
        pages = self._pages_for_pdf_export()
        token = CancellationToken()
        self._export_token = token
        self._export_thread = None
        self._set_export_running(True)
        self.progress.SetValue(5)
        self.status.say(tr("Creating the searchable PDF..."))
        source = self.path
        title = source.stem
        stem = target.stem

        def work() -> None:
            try:
                export_searchable_pdf(target, pages, source=source, title=title, token=token)
                self._post(self._export_finished, target, None)
            except OperationCancelled:
                self._post(self._export_finished, None, "cancelled")
            except Exception as error:  # noqa: BLE001 - report an export problem without crashing
                self._post(self._export_finished, None, str(error))

        thread = threading.Thread(target=work, name="TextBridgePdfExport", daemon=True)
        self._export_thread = thread
        thread.start()

    def _set_export_running(self, running: bool) -> None:
        self.cancel_button.Enable(running)
        bar = self.GetMenuBar()
        if bar is not None:
            for item_id in (ID_EXPORT_TXT, ID_EXPORT_WORD, ID_EXPORT_HTML, ID_EXPORT_MARKDOWN,
                            ID_EXPORT_PDF, ID_EXPORT_EPUB, ID_EXPORT_SEMANTIC_DOCX,
                            ID_EXPORT_TABLE_CSV, ID_EXPORT_TABLE_XLSX, ID_RECOGNIZE, ID_BATCH,
                            ID_AI_DESCRIPTIONS, ID_PRO_STRUCTURE, ID_PRO_TABLES, ID_PRO_PROOFREAD,
                            ID_PRO_TRANSLATE, ID_PRO_LANGUAGES, ID_PRO_LARGE, ID_PRO_ADVANCED_BATCH,
                            ID_PRO_MONITOR, ID_PRO_VERIFY_PDF):
                bar.Enable(item_id, not running)

    def _export_finished(self, target: Optional[Path], error: Optional[str]) -> None:
        if self._closing:
            return
        self._export_thread = None
        self._export_token = None
        self._set_export_running(False)
        self.progress.SetValue(0)
        if error == "cancelled":
            self.status.say(tr("The export was stopped. No incomplete file was kept."))
            self.document.SetFocus()
            return
        if error:
            message = tr("The export could not be saved: {0}", error)
            self.status.say(message, speak=False)
            notify(self, message)
            self.document.SetFocus()
            return
        assert target is not None
        self.status.say(tr("Saved {0}.", target))
        self.document.SetFocus()

    # ---------------------------------------------------------------- batch, AI and updates

    def on_batch(self, _event: Optional[wx.CommandEvent] = None) -> None:
        # Batch OCR and batch export are Free, exactly as in the published 1.1.0.1 edition.
        initial = [self.path] if self.path is not None and is_ocr_source(self.path) else None
        dialog = BatchDialog(self, self.announcer, RecognitionOptions.from_settings(self.settings),
                             self._message_language, initial)
        show_modal(dialog)
        self.document.SetFocus()

    def on_ai_descriptions(self, _event: Optional[wx.CommandEvent] = None) -> None:
        if not require_pro("ai_image_descriptions"):
            return
        source = self.path if self.path is not None and is_ocr_source(self.path) else self._choose_ocr_source()
        if source is None:
            return
        result = show_ai_description(self, self.announcer, source, self._message_language)
        if result is None:
            self.document.SetFocus()
            return
        page, description = result
        block = "\n\n" + tr("Image description for page {0}:", page) + "\n" + description.strip() + "\n"
        position = self.document.GetInsertionPoint()
        self.document.Replace(position, position, block)
        self._dirty = True
        self._update_title()
        self.status.say(tr("The description was inserted. Press Ctrl+Z to undo it."))
        self.document.SetFocus()

    # ---------------------------------------------------------------- Pro tools

    def _document_for_tools(self) -> RecognitionDocument:
        """The recognition document when one exists, otherwise a one-page document from the text."""
        text = self.document.GetValue()
        if self._recognition is not None and self._recognition.pages:
            if text == self._recognition.plain_text.replace("\r\n", "\n"):
                return self._recognition
            # The person edited the text. Their corrections must reach every tool and export:
            # edited pages use the corrected text, unchanged pages keep their layout information.
            return RecognitionDocument(plain_text=text, content_start=self._recognition.content_start,
                                       words=list(self._recognition.words),
                                       blocks=list(self._recognition.blocks),
                                       pages=realign_pages(self._recognition, text))
        source = str(self.path) if self.path is not None else ""
        return RecognitionDocument(plain_text=text,
                                   pages=[RecognizedPage(1, source, text, start=0, end=len(text))])

    def _replace_tool_text(self, text: str, at_cursor: bool = False) -> None:
        if not text:
            return
        if at_cursor:
            position = self.document.GetInsertionPoint()
            self.document.Replace(position, position, text)
        else:
            self.document.Replace(0, self.document.GetLastPosition(), text)
        self._dirty = True
        self._update_title()
        self.status.say(tr("The document text was updated. Press Ctrl+Z to undo it."))
        self.document.SetFocus()

    def _require_text(self) -> Optional[str]:
        text = self.document.GetValue()
        if not text.strip():
            self.status.say(tr("There is no recognized text yet. Read a document first."))
            self.document.SetFocus()
            return None
        return text

    def on_structure(self, _event: Optional[wx.CommandEvent] = None) -> None:
        if not require_pro("document_structure"):
            return
        if self._require_text() is None:
            return
        result = show_structure(self, self.announcer, self._document_for_tools())
        if result is not None:
            self._replace_tool_text(result)
        self.document.SetFocus()

    def on_tables(self, _event: Optional[wx.CommandEvent] = None) -> None:
        if not require_pro("advanced_tables"):
            return
        if self._require_text() is None:
            return
        title = self.path.stem if self.path is not None else tr("Recognized text")
        result = show_tables(self, self.announcer, self._document_for_tools(), title)
        if result is not None:
            self._replace_tool_text("\n" + result + "\n", at_cursor=True)
        self.document.SetFocus()

    def on_proofreading(self, _event: Optional[wx.CommandEvent] = None) -> None:
        if not require_pro("professional_proofreading"):
            return
        text = self._require_text()
        if text is None:
            return
        result = show_proofreading(self, self.announcer, text, self._document_for_tools())
        if result is not None and result != text:
            self._replace_tool_text(result)
        self.document.SetFocus()

    def on_translation(self, _event: Optional[wx.CommandEvent] = None) -> None:
        if not require_pro("translation"):
            return
        text = self._require_text()
        if text is None:
            return
        if bool(self.settings.get("OfflineOnlyMode")):
            message = tr("Offline only mode is on, so no document text can be sent for translation. "
                         "Turn it off in Settings, Online correction and privacy, to translate.")
            self.status.say(message, speak=False)
            notify(self, message, tr("Translate Document"))
            self.document.SetFocus()
            return
        result = show_translation(self, self.announcer, text)
        if result is not None:
            self._replace_tool_text("\n" + result + "\n", at_cursor=True)
        self.document.SetFocus()

    def on_language_profile(self, _event: Optional[wx.CommandEvent] = None) -> None:
        if not require_pro("intelligent_multilingual_ocr"):
            return
        text = self._require_text()
        if text is None:
            return
        current = str(self.settings.get("OcrLanguages"))
        chosen = show_language_profile(self, self.announcer, text, current)
        if chosen:
            self.settings.set("OcrLanguages", chosen)
            for code, (item_id, _label) in self._language_items.items():
                self.language_menu.Check(item_id, code == chosen)
            if self.settings.save():
                self.status.say(tr("Recognition languages saved: {0}. They apply to the next "
                                   "document you read.", chosen))
            else:
                self.status.say(tr("The recognition languages could not be saved. Check that the "
                                   "settings folder is writable."), speak=False)
        self.document.SetFocus()

    def on_large_documents(self, _event: Optional[wx.CommandEvent] = None) -> None:
        if not require_pro("large_documents"):
            return
        pages = self._recognition.page_count if self._recognition is not None else 1
        show_large_documents(self, self.announcer, max(1, pages))
        self.document.SetFocus()

    def on_advanced_batch(self, _event: Optional[wx.CommandEvent] = None) -> None:
        if not require_pro("advanced_batch"):
            return
        initial = [self.path] if self.path is not None and is_ocr_source(self.path) else None
        show_advanced_batch(self, self.announcer, initial, self._message_language)
        self.document.SetFocus()

    def on_folder_monitor(self, _event: Optional[wx.CommandEvent] = None) -> None:
        if not require_pro("folder_monitoring"):
            return
        show_folder_monitor(self, self.announcer, self._message_language)
        self.document.SetFocus()

    def on_verify_pdf(self, _event: Optional[wx.CommandEvent] = None) -> None:
        if not require_pro("pdf_verification"):
            return
        with wx.FileDialog(self, tr("Verify a Searchable PDF"),
                           wildcard=tr("PDF documents") + " (*.pdf)|*.pdf",
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                self.document.SetFocus()
                return
            target = Path(dialog.GetPath())
        verification = verify_searchable_pdf(target)
        # The report is about the chosen PDF only, not about the text open in the window.
        report = build_pdf_report(target.stem, target, verification)
        show_report(self, self.announcer, tr("Searchable PDF Verification"), report.to_text())
        self.status.say(tr("PDF verification finished. {0}", verification.notes or
                           tr("Read the report for the details.")))
        self.document.SetFocus()

    def _accessible_structure(self):
        document = self._document_for_tools()
        structure = analyze_document(document)
        tables = detect_tables(document)
        if any(block.right_to_left for block in structure.blocks):
            language = "ar"
        else:
            language = "fr" if detect_language(document.plain_text[:4000]) == "fr" else "en"
        return document, structure, tables, language

    def _save_accessible_export(self, kind: str) -> None:
        if not require_pro("accessible_exports"):
            return
        if self._require_text() is None:
            return
        specs = {
            "epub": (tr("Export Accessible EPUB"), tr("EPUB books") + " (*.epub)|*.epub", ".epub"),
            "semantic": (tr("Export Semantic Word Document"),
                         tr("Word documents") + " (*.docx)|*.docx", ".docx"),
        }
        title, wildcard, suffix = specs[kind]
        stem = self.path.stem if self.path is not None else tr("Recognized text")
        with wx.FileDialog(self, title, defaultFile=stem + suffix, wildcard=wildcard,
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                self.document.SetFocus()
                return
            target = Path(dialog.GetPath())
        if not target.suffix:
            target = target.with_suffix(suffix)
        try:
            ensure_not_source(target, self.path)
            _document, structure, tables, language = self._accessible_structure()
            if kind == "epub":
                export_epub(target, stem, structure.blocks, tables, language, source=self.path)
                report = build_report(stem, "EPUB", structure.blocks, tables,
                                      columns_detected=structure.columns_detected, target=target)
            else:
                export_semantic_docx(target, stem, structure.blocks, tables,
                                     language=language, source=self.path)
                report = build_report(stem, "Semantic Word", structure.blocks, tables,
                                      columns_detected=structure.columns_detected, target=target)
            report_path = export_report(report_path_for(target), report)
        except (ExportError, OSError, ValueError) as error:
            message = tr("The accessible export could not be saved: {0}", error)
            self.status.say(message, speak=False)
            notify(self, message)
            self.document.SetFocus()
            return
        self.status.say(tr("Saved {0}. Accessibility report: {1}", target, report_path))
        self.document.SetFocus()

    def on_export_epub(self, _event: Optional[wx.CommandEvent] = None) -> None:
        self._save_accessible_export("epub")

    def on_export_semantic_docx(self, _event: Optional[wx.CommandEvent] = None) -> None:
        self._save_accessible_export("semantic")

    def _save_table_export(self, kind: str) -> None:
        if not require_pro("advanced_tables"):
            return
        if self._require_text() is None:
            return
        document = self._document_for_tools()
        tables = detect_tables(document)
        if not tables:
            message = tr("No tables were detected, so no table file was written. Export the text "
                         "instead, or check the source layout.")
            self.status.say(message, speak=False)
            notify(self, message)
            self.document.SetFocus()
            return
        stem = self.path.stem if self.path is not None else tr("Recognized text")
        if kind == "csv":
            title = tr("Export Tables as CSV")
            wildcard = tr("CSV files") + " (*.csv)|*.csv"
            suffix = ".csv"
        else:
            title = tr("Export Tables as Excel")
            wildcard = tr("Excel files") + " (*.xlsx)|*.xlsx"
            suffix = ".xlsx"
        with wx.FileDialog(self, title, defaultFile=stem + "-tables" + suffix, wildcard=wildcard,
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                self.document.SetFocus()
                return
            target = Path(dialog.GetPath())
        if not target.suffix:
            target = target.with_suffix(suffix)
        try:
            ensure_not_source(target, self.path)
            if kind == "csv":
                export_csv(target, tables, source=self.path)
            else:
                export_xlsx(target, tables, source=self.path)
        except (ExportError, OSError) as error:
            message = tr("The table file could not be saved: {0}", error)
            self.status.say(message, speak=False)
            notify(self, message)
            self.document.SetFocus()
            return
        self.status.say(tr("Saved {0} with {1} table(s).", target, len(tables)))
        self.document.SetFocus()

    def on_export_table_csv(self, _event: Optional[wx.CommandEvent] = None) -> None:
        self._save_table_export("csv")

    def on_export_table_xlsx(self, _event: Optional[wx.CommandEvent] = None) -> None:
        self._save_table_export("xlsx")

    def on_updates(self, _event: Optional[wx.CommandEvent] = None) -> None:
        result = show_update_dialog(self, self.announcer, str(self.settings.get("UpdateFeedUrl")))
        if result == wx.ID_OK:
            self._updating = True
            self.Close()
            return
        self.document.SetFocus()

    def check_updates_on_startup(self) -> None:
        """A read-only HTTPS version check, only when the setting allows it. Nothing is downloaded."""
        if not bool(self.settings.get("CheckUpdatesOnStartup")):
            return
        wx.CallLater(5000, self._start_startup_update_check)

    def _start_startup_update_check(self) -> None:
        if self._closing:
            return
        feed = str(self.settings.get("UpdateFeedUrl"))

        def work() -> None:
            try:
                info = check_for_update(feed)
            except Exception:
                return  # offline or an unavailable feed must never disturb the user
            if info is not None:
                self._post(self._announce_update, info)

        threading.Thread(target=work, name="TextBridgeStartupUpdate", daemon=True).start()

    def _announce_update(self, info) -> None:
        if self._closing:
            return
        if info.can_verify:
            question = tr(
                "TextBridge {0} is available. Update now? TextBridge will download it, check its "
                "SHA-256 fingerprint, install it automatically, and restart. Your settings, files "
                "and license are kept.",
                info.version,
            )
            if not confirm(self, question, tr("Update Available")):
                self.status.say(tr("TextBridge {0} is available. Open Help, Check for Updates to review it.",
                                   info.version))
                return
            if self._dirty and not self._confirm_discard():
                return
            result = show_update_dialog(
                self, self.announcer, str(self.settings.get("UpdateFeedUrl")),
                prefetched_info=info, auto_download=True,
            )
            if result == wx.ID_OK:
                self._updating = True
                self.Close()
        else:
            self.status.say(tr("TextBridge {0} is available. Open Help, Check for Updates to review it.",
                               info.version))

    # ---------------------------------------------------------------- settings windows

    def on_accessibility_settings(self, _event: wx.CommandEvent) -> None:
        if show_modal(AccessibilitySettingsDialog(self, self.announcer, self.settings)) == wx.ID_OK:
            self._apply_settings()
            self.status.say(tr("Settings saved."))
        self.document.SetFocus()

    def on_api_settings(self, _event: wx.CommandEvent) -> None:
        if show_modal(ApiPrivacyDialog(self, self.announcer, self.settings)) == wx.ID_OK:
            self.status.say(tr("Settings saved."))
        self.document.SetFocus()

    def on_app_settings(self, _event: wx.CommandEvent) -> None:
        dialog = AppSettingsDialog(self, self.announcer, self.settings)
        accepted = False
        changed_language = False
        try:
            accepted = dialog.ShowModal() == wx.ID_OK
            changed_language = accepted and dialog.language_changed
        finally:
            dialog.Destroy()
        if accepted:
            self._apply_settings()
            if changed_language:
                self.status.say(tr("Settings saved. Restart TextBridge to apply the interface language."))
            else:
                self.status.say(tr("Settings saved."))
        self.document.SetFocus()

    # ---------------------------------------------------------------- help

    def open_help(self, filename: str) -> None:
        folder = help_dir()
        if i18n.is_arabic():
            translated = folder / "ar" / filename
            if translated.exists():
                folder = translated.parent
        path = folder / filename
        if not path.exists():
            message = tr("Help file is not installed yet.")
            self.status.say(message, speak=False)
            notify(self, message)
            return
        try:
            os.startfile(str(path))
        except OSError:
            message = tr("The help page could not be opened. Open the help folder beside TextBridge.exe and choose index.html.")
            self.status.say(message, speak=False)
            notify(self, message)

    def on_diagnostics(self, _event: wx.CommandEvent) -> None:
        show_modal(DiagnosticsDialog(self, self.announcer, self.settings))
        self.document.SetFocus()

    def on_license(self, _event: wx.CommandEvent) -> None:
        dialog = LicenseCenterDialog(self, self.announcer)
        show_modal(dialog)
        if dialog.changed:
            self.status.say(license_text.edition_text(default_service().snapshot))
        self.document.SetFocus()

    def on_enter_key(self, _event: wx.CommandEvent) -> None:
        """Ctrl+F12: opens the activation window with the focus in the license key box."""
        dialog = ActivationDialog(self, self.announcer)
        dialog.set_first_control(dialog.key_box)
        if show_modal(dialog) == wx.ID_OK:
            self.status.say(license_text.edition_text(default_service().snapshot))
        self.document.SetFocus()

    def on_about(self, _event: wx.CommandEvent) -> None:
        show_modal(AboutDialog(self, self.announcer))
        self.document.SetFocus()

    # ---------------------------------------------------------------- startup

    def _on_show(self, event: wx.ShowEvent) -> None:
        event.Skip()
        if event.IsShown() and not self._announced_license:
            self._announced_license = True
            self.document.SetFocus()
            # Let the screen reader finish reading the window before the license message.
            wx.CallLater(800, self.announce_license)

    def announce_license(self) -> None:
        """Says how many trial days remain, or explains once that the trial has ended.

        Licensing problems must never stop the free edition from opening.
        """
        try:
            snapshot = default_service().refresh()
            shown = bool(self.settings.get("TrialEndNoticeShown"))
            if snapshot.edition is Edition.FREE and snapshot.trial.status is TrialStatus.EXPIRED and not shown:
                self.settings.set("TrialEndNoticeShown", True)
                self.settings.save()
                self.status.say(tr("The Pro trial has ended. Free features still work."), speak=False)
                show_trial_ended(self, self.announcer)
                self.document.SetFocus()
                return
            message = license_text.startup_text(snapshot, shown)
            if message:
                self.status.say(message)
        except Exception:
            pass
