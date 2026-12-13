# TextBridge 2.0.0 — 13 December 2026

The Python/wxPython rewrite is released and replaces TextBridge 1.1.

- Version 2.0.0 (was 2.0.0 Alpha 1). TextBridge 1.1 offers it as an update.
- In-place upgrade: settings, licence, trial records and OCR cache use the normal `TextBridge`
  folders, so 1.1 settings are kept. The Alpha's saved licence is copied once and its settings fill
  in missing values. The trial registry record is `HKCU\Software\TextBridge`.
- The installer offers to remove TextBridge 1.1 at the end of setup (English and Arabic).

# TextBridge 2.0.0a1 — Python/wxPython rewrite (unpublished alpha)

This alpha is a full rewrite of the published Free `v1.1.0.1` application in Python with wxPython. It is not published, tagged or uploaded. It is prepared for the owner's NVDA test.

## Bilingual and contact audit, 17 November 2026

Unpublished; nothing was committed, tagged or uploaded. Full suite: **407 tests, OK** (399 earlier
tests plus 8 new tests in `python/tests/test_bilingual_help.py`).

- **Contact details.** The TikTok address is now `https://www.tiktok.com/@ihrammal` in About, the
  English and Arabic contact help pages and the README. Both user manuals list the full current
  contact set. A test fails if a retired address or phone number comes back.
- **Arabic everywhere.** About 240 messages that were English-only in the Arabic interface are now
  translated: every error from opening, recognizing, exporting, updating, AI descriptions,
  translation and Windows Credential Manager; the Professional proofreading messages, problem
  types and summary (problem types were shown as raw codes such as `low_confidence`); structure
  block kinds; batch and advanced batch statuses (the Free batch list showed English statuses);
  table and structure warnings; the watched-folder and disk-space messages; and the advanced
  batch, accessibility and proofreading reports.
- **Help.** New English and Arabic page "Pro tools and license", linked from every help page and
  from Help contents. Both keyboard shortcut pages now list Alt+Left and Alt+Right (Previous and
  Next page) and name the Pro menu commands that have no shortcut. Page headers now say
  2.0.0 Alpha 1. The manuals now use the real button names "Add Word to Dictionary" and
  "Clean Old Temporary Files".
- **Installer.** Component descriptions, the 64-bit message and the Help shortcut are now English
  and Arabic; the Arabic Help shortcut opens the Arabic help. The script is saved as UTF-8 with a
  BOM so Inno Setup reads the Arabic text.

## Review pass, 16 November 2026

Unpublished. A full review of the application code found and fixed the defects below and added a small set of new commands. Full suite: **399 tests, OK** (354 earlier tests plus 45 new tests in `python/tests/test_review_fixes.py`). The installer in `artifacts/build` was built on 14 November and does **not** contain these changes; run from the repository, or rebuild the installer, before the NVDA test.

### Defects fixed

- **Save could destroy the source document.** After opening a PDF or image, **Ctrl+S** (and the Save answer in the unsaved-text question) wrote the recognized text over that PDF or image. Save now asks for a text file name the first time, remembers it, and refuses to write the text over any PDF or image.
- **Professional proofreading failed to open** for any text that contained an Arabic word followed by an exclamation mark.
- **Proofreading suggestions damaged correct text.** A missing space was reported after punctuation that was followed by a closing bracket, a quotation mark or the slashes of a web address, and "Apply All Safe Suggestions" changed them. Correct French spacing before `; : ! ?` was reported as an error. A chemical formula such as O2 was reported as a number. All three are fixed. Low-confidence words after a corrected word are no longer dropped from the list.
- **File, Export, Semantic Word never produced a file**: the export stopped with an internal error every time.
- **Corrections were ignored by the Pro tools and exports.** After the recognized text was edited, document structure, tables, accessible EPUB and Semantic Word still used the original, uncorrected recognition. Edited pages now use the corrected text; unchanged pages keep their layout information. Page navigation and the searchable PDF export also follow the edited text.
- **Every paragraph of a page was joined into one.** Structure analysis, EPUB and Semantic Word now keep paragraph breaks (a blank line in text, or a clear vertical gap on a scanned page).
- **Escape or Alt+F4 left work running unseen.** In the batch, advanced batch, watched-folder and translation windows, Escape closed the window while the job kept running in the background. Escape and Alt+F4 now do exactly what the Close button does, including the question before stopping.
- **A finished background job could report to a window that was already closed.** Late results are now dropped safely in every dialog.
- **Opening another document during recognition** mixed the new document with the pages still arriving. Open, Open Multiple and Recent documents now wait, with a spoken reason.
- **Advanced batch ignored four of its nine formats.** Accessible EPUB, Semantic Word, Table CSV and Table Excel are now written. A job left "Working" by a closed program waits again instead of being stuck.
- **The command line batch and the folder monitor shared the saved window queue.** They could run jobs queued in the Advanced Batch window, and a file processed once was silently skipped the next time. Each run now has its own queue unless `--queue` names one. One failed watched file no longer marks every file in the same scan as failed.
- **Translation ignored offline only mode.** It is now refused, with a message, while "Offline only mode" is on.
- **Stray duplicate labels** were drawn over the top-left corner of six Pro windows, and the Language Profile window had labels with no position. Each label now appears once, beside its control.
- Smaller fixes: tab or pipe separated text is now recognized as a table when a page has no word positions; the PDF verification report no longer describes the unrelated document open in the window; the Document language menu follows a new language profile; "Select Suggested Profile" works in Arabic; the command line now explains an ended trial.

### New commands

- **File, Recent documents** (Free): the last nine documents, newest first, with a Clear command. Nothing is deleted.
- **Review, Go to page** (Free), **Ctrl+G**: type a page number.
- **View, Document statistics** (Free), **Ctrl+I**: words, characters, lines, paragraphs, recognized pages and words to check, in a readable window.
- **Advanced batch queue** (Pro): **Read Last Report** and **Open Output Folder** buttons.
- **Watch folders** (Pro): the folders and options are remembered for the next session, the earlier activity log is shown, and there is an **Open Output Folder** button. Monitoring never starts by itself.

## Installer verification pass, 14 November 2026

Unpublished. Verifying the rebuilt installer found that an installed copy contained only the windowed `TextBridge.exe`, so the documented command-line feature could not be run after installation.

- Added `TextBridgeCLI.py`, a one-file console build (`build/TextBridgeCLI.spec` producing `textbridge-cli.exe`, about 32 MB, built without wxPython) and a `textbridge.cmd` wrapper.
- `build/build.ps1` now builds both programs, stages both in the payload and refuses to continue if either is missing. The installer includes both in the required core component.
- The installer does not change the user PATH. The English and Arabic manuals give the program folder, the optional PATH step, and the exact executable name.
- Added a test that runs the console entry point with `--version` without reading a licence, setting or document.
- Fixed the documented "open a document passed on the command line" behaviour: `TextBridge.exe "C:\Scans\report.pdf"` (or an **Open with** invocation) now opens the file instead of an empty window. The open is deferred until the main loop is running, switch arguments such as `--no-splash` are ignored, a missing or unsupported path reports one message and returns without hanging, and tests cover both paths.
- Fixed an Alpha data-isolation defect in the bundled OCR worker: it ignored `TEXTBRIDGE_OCR_CACHE` and created `%LOCALAPPDATA%\TextBridge\OcrCache`, the published app's folder. It now uses the Alpha's own cache when the application passes it, and two subprocess tests cover both layouts. Full suite: **354 tests, OK**; developer licence tools: 24, OK.
- Installer rebuilt and both Custom core-only and Express configurations re-verified in isolated folders; exact size, hashes and results are in `TEST_RESULTS.md` section 3.13.

## Pro development pass, 13 November 2026

Unpublished. Nothing was tagged, signed, uploaded or committed. The owner's manual NVDA pass remains the release gate.

### New Pro services and tools

- **Document structure and outline** (`document_structure`): heuristic blocks, headings, lists, captions, headers/footers, page numbers, multi-column reading order, repeated header/footer detection, Markdown outline, and manual move/reclassify. Warnings are shown and nothing is auto-applied.
- **Advanced table extraction** (`advanced_tables`): table detection from word geometry, RTL-aware cell order, header detection, merged-cell warnings, editable cells, accessible table text, CSV and minimal XLSX (written without openpyxl), and Word table XML.
- **Professional proofreading** (`professional_proofreading`): offline checks for low confidence, numbers, punctuation, Arabic/Latin punctuation, repeated words, brackets and a user dictionary. Suggestions change only a review copy until the person confirms. Fixed two real defects: a missing-space suggestion no longer deletes the next character, and punctuation issue spans now match their text so suggestions apply.
- **Document translation** (`translation`): provider-backed translation through the customer's own Gemini, OpenAI or Groq key, language detection, bilingual/original-only modes, explicit consent, length limits, cancellation and localized errors. Keys stay in Windows Credential Manager.
- **Accessible exports** (`accessible_exports`): EPUB and semantic Word export from the structure model, plus table CSV/XLSX, each with a read-only accessibility report.
- **Searchable-PDF verification** (`pdf_verification`): checks the written PDF's text layer and reports pages, direction and missing text instead of claiming success.
- **Advanced batch queue** (`advanced_batch`): persistent queue across restarts, saved profiles, retries, naming templates, optional combined output, per-file reports and pause/cancel that keeps finished files.
- **Watched-folder automation** (`folder_monitoring`): stable-file detection, persistent seen signatures, output-folder exclusion, activity log, and processing that never deletes or moves source files.
- **Language profiles** (`intelligent_multilingual_ocr`): script detection, suggested profiles and a multilingual recognition choice.
- **Large-document workspace** (`large_documents`): disk-space checks, memory estimates, checkpoint-folder reporting and confirmed temp cleanup that never touches sources.
- **Command-line automation** (`command_line_automation`): `textbridge info`, `recognize`, `export`, `structure`, `tables`, `proofread`, `translate`, `batch` and `monitor`, with `--json` and explicit exit codes.

### Menu, gates and localization

- New items live inside the existing seven top-level menus (File > Export and Recognize); the menu count is unchanged.
- `PRO_FEATURES` now registers 13 IDs. `require_pro()` re-verifies the licence at every execution point. Batch OCR/export and every published Free workflow stay outside gates.
- `region_ocr` is registered but has no service or UI and is deliberately not exposed in any menu.
- Added 85 + 189 + 2 Arabic strings; `ar.json` now has 935 keys. Every new dialog has accessible names, announced status and Arabic right-to-left layout.
- Fixed a real `TypeError` in the main-window accessible export: `build_report` is now called with `columns_detected=` and `target=` keywords instead of positional integers.

### Tests

- **349 application tests, OK** on 13 November (up from 223; **354** after the 14 November console-entry, startup-path and OCR-worker isolation tests), plus **24 developer licence-tool tests, OK**; `compileall` passes.
- New coverage: `test_pro_services` (75), `test_pro_dialogs` (41), `test_cli` (9, now 10), and an updated `test_licensing` (64) that requires all 13 IDs to be locked on Free and open during a trial.

### Still not executed or not ready

- No NVDA, JAWS or Narrator session of any kind.
- No live AI or translation provider call; no owner-authorised test credentials.
- No real 1,000-page large-document run.
- Production public key, code signing, update feed and the final in-place upgrade remain owner steps.

## Correction pass, 12 November 2026

- Restored batch OCR and batch export to Free. They were mistakenly gated as Pro in the 11 November build, although they shipped Free in `v1.1.0.1`. At that time `PRO_FEATURES` contained only `ai_image_descriptions`; the 13 November pass adds the other genuinely new Pro IDs, and batch remains unregistered and Free.
- Added Alpha data isolation: `%APPDATA%\TextBridge Alpha`, `%LOCALAPPDATA%\TextBridge Alpha` and `HKCU\Software\TextBridge Alpha`. The published `TextBridge` profile is read once for migration and never changed.
- Improved searchable-PDF direction: the base direction comes from the first strong character, and RTL lines are prefixed with U+200F. Arabic-first mixed lines now extract in logical order. English-first mixed lines and some Arabic punctuation/number positions remain imperfect and are documented.
- The installer now writes `INSTALLED-COMPONENTS.txt`, `BUILD-INFO.txt` no longer claims Paddle is installed in a core-only setup, and uninstall removes the generated `PIL\__pycache__`.
- Rebuilt the installer and re-ran the full suite: 223 tests, OK.

## Free edition preserved

- Opening PDF and image files, digital-PDF text preference, local OCR with the bundled PaddleOCR PP-OCRv5 runtime or Windows OCR, Arabic/English/French language profiles, page navigation, editing, undo and redo, find and replace, low-confidence review, table linear reading, TXT/Markdown/HTML/DOCX/searchable PDF export, folder batch OCR and batch export, settings, reading appearance, accessibility settings, diagnostics, help and manual update checks all remain available without a licence.
- AI image descriptions were the first new Pro feature. Batch OCR and batch export are Free, exactly as in `v1.1.0.1`; the earlier gate was removed in the 12 November correction pass.
- Settings keep the same JSON file and key names as the C# version. The Alpha uses its own `%APPDATA%\TextBridge Alpha\settings.json` and reads the published `%APPDATA%\TextBridge\settings.json` once for migration. Unknown keys are preserved and the published file is never changed.
- The trial is opt-in and lasts 14 days. It never removes or degrades a capability that is Free in this alpha, and a removed or expired licence falls back to Free. Batch OCR and batch export keep working before, during and after the trial.
- Interface languages are English and Arabic. French remains a document language.

## Licensing

- Added the Free/Pro edition model with signed Ed25519 licence keys, optional machine binding, expiry dates and Arabic customer names.
- Added schema 2 canonical JSON licence payloads and acceptance of legacy schema 1 keys.
- Added an opt-in 14-day Pro trial stored in two signed, machine-bound records with a 24-hour clock tolerance. Clock rollback never blocks Free features.
- Added Help > License and Activation (Ctrl+L): start trial, activate, view and copy licence information, contact the developer, and remove the licence.
- Added explicit Pro gating only for AI image descriptions in that pass. Every gated call re-verifies the licence, whoever the feature belongs to. Batch OCR and batch export are not Pro features and cannot be gated.
- The Alpha keeps its settings, licence and trial records in `%APPDATA%\TextBridge Alpha`, its OCR cache and checkpoints in `%LOCALAPPDATA%\TextBridge Alpha`, and its second trial record in `HKCU\Software\TextBridge Alpha`. The published profile and registry key are never written or deleted.
- The embedded public key is still the `NOT-SET` placeholder, so real activation cannot verify genuine keys in this build.

## Optional online correction (Free)

- Added optional correction of selected recognized text using the customer's own OpenAI, Gemini or Groq account.
- The feature is selection-only, permission-gated, confirmed for every request, limited to 12,000 characters, reviewed before applying, and applied as one undoable edit.
- The answer is shown next to the original; Cancel keeps the local text unchanged. The document is re-checked before applying so a stale answer never replaces edited text.
- Provider keys are stored only in Windows Credential Manager and never appear in settings, logs, exports, diagnostics or request URLs.
- Clear, localized messages cover a refused key, quota limits, unavailable service, unreadable answers, cancellation and network failure.

## AI image descriptions (Pro)

- Added optional page-image descriptions through the customer's own provider account, with explicit consent, provider/model/language/length choices, review-before-insert and undoable insertion.
- Only pages that actually contain an image are offered. Nothing is sent without consent.

## Batch recognition and export (Free)

- Added batch OCR and export from files and folders, with TXT, DOCX and searchable PDF output.
- Added progress per file, pause and resume, cancellation that keeps finished files, and continuation after a failed file.
- Output names never overwrite each other or a source file.
- Batch is Free, matching the `v1.1.0.1` baseline; it opens without a licence and stays available after trial expiry.

## Recognition and export

- Added bundled Poppler PDF rendering at 300 DPI and the bundled PaddleOCR worker and models.
- Added Windows OCR through installed language packs.
- Added mixed-PDF handling that keeps native text and OCR text in page order.
- Added optional ImageMagick auto-rotation, deskew and grayscale preprocessing.
- Added streaming progress, pause/resume and cancellation that retains completed text.
- Added TXT, Markdown, HTML, DOCX and searchable PDF export, with atomic writes, right-to-left Arabic markup and exact pure-Arabic searchable PDF extraction.
- Searchable-PDF text layer now chooses direction from the first strong character and prefixes right-to-left lines with U+200F, so mixed Arabic-first lines extract in logical order. Known limitation: a line that begins in English and then contains Arabic, and some Arabic punctuation/number positions, can still extract in visual order. The visible page is correct.

## Settings and migration

- Added one-time migration of settings from `%APPDATA%\TextBridge`, `%APPDATA%\Clear Read` and `%APPDATA%\Accessible OCR Studio`. Existing current values always win; unknown legacy keys are preserved; legacy files are never modified or deleted.
- Added one-time migration of legacy DPAPI-protected `credentials\<provider>.bin` files into Windows Credential Manager. Existing credentials are never overwritten and original files are kept.
- A migration marker is written only when a legacy file is found, so a legacy folder that appears later is still picked up.

## Updates and installer

- Added a read-only HTTPS update check, published SHA-256 verification, and a separate user choice to download and install. A failed check or hash mismatch installs nothing and keeps the app working offline.
- Added a PyInstaller one-folder build and an Inno Setup installer with Express and Custom components, English and Arabic wizard text, desktop/Start menu choices, and uninstall that preserves user data.
- The installed folder now records the components actually chosen in `INSTALLED-COMPONENTS.txt`; `BUILD-INFO.txt` no longer claims that a Custom core-only install includes Paddle. Uninstall removes the generated `PIL\__pycache__` cache left by Paddle.
- The alpha executable and installer are unsigned.

## Accessibility

- Every covered window has accessible names and native MSAA roles for its text boxes and buttons, in English and Arabic.
- Added a focusable status area, keyboard shortcuts, first-control focus, Escape handling and focus restoration.
- Added screen-reader announcements, configurable progress cadence, low-vision fonts, sizes, bold text and colour treatments, Windows high-contrast support, and right-to-left Arabic layout.
- No NVDA, JAWS or Narrator session was performed for this alpha. That test remains the owner's gate.

## Tests

- At the 12 November correction pass there were 223 application tests and 24 developer licence-tool tests, all passing. The 13 November Pro pass raises this to 349 application tests plus 24 tools tests. Settings, credential and Alpha-isolation migration, offline operation, incorrect API credentials, correction consent and limits, Free batch before/during/after a trial, searchable-PDF direction, and MSAA names/roles are covered.
- Live AI calls, live update downloads, production activation and real screen-reader sessions were not performed.
