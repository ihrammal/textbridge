# TextBridge Python port plan

Reference release: **TextBridge 1.1.0, corrected build 1.1.0.1** (`v1.1.0.1`, published 2026-10-27).
The C# development tree has been removed. This document is the ordered plan for bringing the
published Free behaviour to the wxPython application under `python/textbridge`.

The port is deliberately staged. Each stage must keep the application runnable and accessible,
add tests, and leave the previous stages working. OCR and export are not declared complete until
their stages pass the acceptance checks below.

## Non-negotiable contract

Every stage keeps these properties:

- Python and wxPython only. No C#, XAML, PowerShell build scripts, or other application source.
- `python -m textbridge` and `TextBridge.pyw` start the same application.
- NVDA, JAWS and Narrator can read every menu, control, dialog, message and change of state.
- Keyboard-only operation, visible focus, predictable Tab order, Escape handling and documented
  shortcuts continue to work.
- Status messages are spoken and also kept in a focusable status area. Long work never traps focus
  or blocks reading.
- English and Arabic UI. Arabic is right-to-left and every translatable literal has an Arabic
  entry. French remains a document and message language, not a UI language.
- Windows high contrast, system colours, document font, interface size and 10–72 point document
  sizes are honoured.
- Free capabilities are never moved behind the Pro gate. Licensing remains optional and separate
  from recognition and export. No paid migration is forced and existing Free behaviour does not
  expire.
- Diagnostics and reports never include document text, file paths, API keys, private keys, license
  issuance logs, customer data or secrets.
- No stage publishes or packages secrets. The `NOT-SET` public-key placeholder must be replaced
  only by the owner, using a private key that never enters the repository.

## Current state after the shell stage

Working now:

- Seven top-level menus matching the published order: File, Edit, View, Recognize, Review,
  Settings, Help.
- Open one or several UTF-8/legacy text files; Save and Save As with a dirty-state prompt.
- Undo/redo, cut/copy/paste/select all, find, replace, replace all and basic table linearization.
- Show/hide status bar, F6/Shift+F6 focus routes, document appearance, previous/next-page buttons,
  F7 placeholder and accessible status messages.
- Reading Appearance, Accessibility, App Settings, API/Privacy, Find and Replace, Diagnostics,
  About, License and Activation windows.
- English/Arabic settings and dialogs, RTL layout, accessible names, focus return and status
  announcement helpers.
- Licensing and trial code with the existing Python tests. The public key is still the development
  placeholder, so real license keys are not accepted yet.
- 54 Python tests pass: 32 licensing, 3 translation, 2 MSAA and 17 UI.

Not implemented yet: PDF and image intake, PDF page rendering, PaddleOCR/Windows OCR, live page
progress, recognition review, real export, API correction, update installation, welcome sounds,
report-problem workflow, and the installer.

Existing useful building blocks:

- `python/textbridge/services/ocr_types.py`: word/line/page results, review words, progress
  messages, page chunks, announcement cadence and recognition documents.
- `python/textbridge/services/cancellation.py`: background-work cancellation.
- `runtime/paddle/python/python.exe`, `runtime/paddle/worker.py`, `runtime/paddle/models/`.
- `runtime/pdf/`: bundled Poppler tools.
- `runtime/image/`: bundled ImageMagick.
- `scripts/paddle_worker.py`: reference Paddle worker protocol.
- `help/` and `help/ar/`: the published English and Arabic help pages.

## Stage order

Stages are ordered by dependency. Do not start a later stage while an earlier acceptance check is
failing. A stage may be split into smaller commits, but the stage gate is all-or-nothing.

### Stage 0 — Lock the shell baseline

Goal: make the current Python shell the only program and stop regressions before OCR work begins.

Work:

1. Keep `TextBridge.pyw`, `pyproject.toml` and `python/README.md` as the canonical entry points.
2. Add a smoke test that starts `MainFrame`, walks every top-level menu and asserts the published
   shortcut strings.
3. Add a test that no file outside `runtime/`, `help/`, `docs/`, `marketing/`, `artifacts/` and
   `resources/` contains non-Python application source.
4. Record the Python test command and the manual screen-reader checklist in the repository.

Gate: all tests pass; no application source outside Python; the shell opens with `python -m
textbridge`.

### Stage 1 — Document intake, PDF rendering and native text

Goal: open PDFs and images safely and turn every source page into a normalised page image or a
native text block.

Work:

1. Add a document service that identifies PDF, PNG, JPG/JPEG, TIF/TIFF and BMP by content and
   extension.
2. For PDFs, call bundled `pdfinfo.exe` for the page count and `pdftoppm.exe` at 300 DPI, one page
   at a time. Never render the whole document up front.
3. Use `PreferDigitalPdfText` and the hybrid rules from the published version: keep existing
   native text when it is usable; OCR only image pages; preserve page order and page boundaries.
4. Preprocess images only when the configured options require it. Prefer the existing bundled
   ImageMagick path; record every temporary file and delete it on success, failure and cancel.
5. Make `Open Multiple Files` open documents in a deterministic order and report skipped files
   without hiding the ones that succeeded.
6. Replace the text-only `_wildcard()` with the published file filters, while keeping text files
   editable.
7. Add tests for page count parsing, 300 DPI arguments, temporary cleanup, unsupported files,
   password-protected/empty PDFs, and cancellation between pages.

Gate: a real multi-page PDF produces the right number of page images, native text is preserved or
OCR-marked correctly, no temporary directory survives, and cancellation stops within one page.

### Stage 2 — Offline recognition engines

Goal: recognise Arabic, English and French locally with PaddleOCR or Windows OCR.

Work:

1. Wrap `runtime/paddle/python/python.exe runtime/paddle/worker.py` as a JSON-lines subprocess.
   Keep stdout for protocol only and stderr for diagnostics. Enforce the worker's no-network
   policy.
2. Send absolute image paths, language profile, rotation and layout options. Parse `OcrPageResult`
   from `ocr_types.py`, including boxes, word boxes, confidence and angle.
3. Port Windows OCR through the Windows Runtime APIs. Report the published limitation that Windows
   OCR has no confidence scores and no Paddle orientation classifier.
4. Implement engine selection: explicit Paddle/Windows, or Automatic with a visible, actionable
   failure when the chosen runtime/language pack is missing. Do not silently change engines.
5. Validate language profiles (`ara`, `eng`, `fra`, combinations) against installed models and
   installed Windows language packs. Keep the selected profile in settings.
6. Add preprocessing hooks (orientation, deskew, grayscale) behind the existing settings, with a
   no-op or clear unavailability message when the preprocessing runtime is absent.
7. Ensure the Paddle process is stopped and its temporary files removed on cancel, error and
   application exit.

Gate: one Arabic, one English and one French page recognise correctly with each available engine;
missing models/packs produce a clear accessible error; no network access; cancellation kills the
child process.

### Stage 3 — Recognition orchestration and accessible progress

Goal: make recognition feel like the published version: pages appear as they finish, speech is
controlled, and editing stays available.

Work:

1. Run recognition on a worker thread with a `CancellationToken`. Marshal all UI changes to the wx
   main thread.
2. Insert each completed page immediately, with the published page heading format and spacing.
   Keep the editor editable during recognition except where the published version blocks editing.
3. Add the progress panel: stage text, page number, percent, and a progress bar named for screen
   readers. Keep live announcements polite and rate-limited by `ProgressAnnouncementSeconds`.
4. Wire “follow recognized pages”, F7, Previous page and Next page to real page positions. Preserve
   reading position when following is off or the user has a selection/recent edit.
5. Add Escape-to-stop with the published prompt, retaining completed pages. Closing the window
   during recognition asks the same question before saving.
6. Disable or guard conflicting actions, and make “Cancel online request” independent of local OCR.
7. Add tests for chunk insertion, announcement cadence, page navigation, stop/continue, close
   during work, and progress messages in all three message languages.

Gate: a long PDF remains responsive, each page is readable as soon as it completes, progress is
spoken at the chosen interval, Escape stops within one page, and completed text survives.

### Stage 4 — Recognition review

Goal: restore F4/Shift+F4 and the review window.

Work:

1. Keep the review word/line locations from `ocr_types.py` and match them against the current
   editor text. If the text was edited, ask the user to recognize again.
2. Port the review window with the list of uncertain words or Arabic lines, confidence, selected
   text, and Go to text. Restore focus correctly after the window closes.
3. Make F4/Shift+F4 move to the next/previous review location, wrap predictably, and announce the
   item, position and confidence. Windows OCR has no scores, so explain that review is manual.
4. Add tests for repeated words, edited text, empty review sets, both directions, and Arabic line
   review.

Gate: every published review path works keyboard-only and is announced once, without duplicate
speech.

### Stage 5 — Export

Goal: restore all published export formats without breaking accessibility.

Work:

1. Keep Save as UTF-8 text. Add atomic writes so a failed export never truncates an existing file.
2. DOCX: write accessible WordprocessingML (headings, paragraphs, RTL runs, language tags, list
   handling). Keep the same structure rules as the published exporter.
3. HTML: encode text, set `lang`/`dir`, use headings, paragraphs and lists, preserve whitespace when
   the layout setting is on.
4. Markdown: safe title, heading plus body, no accidental heading injection.
5. Searchable PDF: render the original page image and place invisible, correctly positioned text
   using the engine word boxes. Support Paddle and Windows OCR. Verify Arabic RTL placement.
6. Add the “preserve line breaks and spacing” setting and apply it consistently to editor text and
   exports.
7. Export from the current editor text, not from a stale recognition result, and report the exact
   output path. Handle overwrite prompts, locked files, long paths and missing folders.
8. Add golden-file tests for DOCX/HTML/Markdown and a PDF text-extraction test for searchable PDF.

Gate: all five save/export paths work on Arabic, English and French samples; a searchable PDF's
text can be selected and read; failures keep the original document unchanged.

### Stage 6 — Online correction and privacy

Goal: optional API correction with explicit consent, no hidden key storage and no Free-tier loss.

Work:

1. Port provider configuration for OpenAI, Gemini and Groq, including model IDs and provider
   terms. Keys are stored per Windows user with DPAPI/Credential Manager, never in
   `settings.json`, diagnostics or logs.
2. Keep Offline only mode, document-sharing permission and correction permission as separate
   switches. Require confirmation before each request.
3. Enforce the 12,000-character request limit, send only text, preserve the original if the request
   fails, and allow cancel while the request is in flight.
4. Show the original and proposed text side by side, with Apply and Cancel. Applying must be
   undoable.
5. Add tests with a fake HTTP layer: consent combinations, size limit, cancellation, provider
   errors, malformed responses and undo.

Gate: no request is possible without both permissions and confirmation; no key or document text
appears in diagnostics; failure leaves local text untouched.

### Stage 7 — Updates, diagnostics and report problem

Goal: finish the Help menu.

Work:

1. Check the HTTPS release feed, compare stable versions, require an installer and SHA-256 digest,
   verify before running, and save or explicitly discard unsaved text first.
2. Never send document content. Keep update checks independent of API correction permissions.
3. Make startup checks respect the setting and avoid duplicate prompts. Report no-update and
   network failures without modal noise.
4. Extend the diagnostics dialog with Python/wx/Windows versions, engine and language-pack
   availability, PDF/image tool availability, settings/help/temp folders, and license state —
   never document text, keys or logs.
5. Port the report-problem window with a preview, Copy, Save, Email and GitHub routes. The user
   decides what is sent; no automatic upload.

Gate: a simulated update verifies and installs from a local feed; a corrupt digest is refused;
diagnostics contain no secrets; the report workflow works without email.

### Stage 8 — Welcome, sounds and startup polish

Goal: match the published startup experience without surprising screen-reader users.

Work:

1. Add the welcome message with the published on/off setting and message language.
2. Add startup/exit sounds only when enabled and never over a screen reader by default.
3. Migrate legacy settings names only where the published version already does, and keep unknown
   keys.
4. Add single-instance/startup-file handling and registered file associations only if the release
   target requires them.

Gate: first run is understandable keyboard-only, sounds can be disabled, and no existing setting
is lost.

### Stage 9 — Packaging and release

Goal: ship a Python-only Windows build.

Work:

1. Build with PyInstaller or an equivalent supported freezer. Keep `runtime/pdf`,
   `runtime/image`, `runtime/paddle` and `help` together, and keep the package relocatable.
2. Include `textbridge/resources/*.json` and the Arabic help folder. Exclude tests, caches,
   marketing sources, keys and logs.
3. Create an installer with Express and Custom choices matching the published model: Paddle or
   Windows OCR, language models, install folder, shortcuts. Do not reduce the download silently.
4. Keep an unsigned-build warning until code signing is available. Publish SHA-256 checksums.
5. Add a clean-machine test: install, first run, OCR, export, update check, uninstall, settings
   retention and accessibility.
6. Replace the public-key placeholder only through the owner's release process. Never include the
   private key or issuance logs.

Gate: a clean Windows machine installs, runs, recognises and exports with NVDA; the uninstaller
leaves user settings unless removal is requested; checksums match.

### Stage 10 — Manual accessibility acceptance and retirement

Goal: prove the Python build is at least as usable as `v1.1.0.1`.

Run this script with NVDA, JAWS and Narrator on Windows 10 and 11, at 100%, 150% and 200% scaling,
in light, dark and high-contrast themes, in English and Arabic:

1. Start with `python -m textbridge`. Confirm the window title, document area and status are
   announced, and that the trial/license message does not interrupt the first announcement.
2. Walk the menu bar with Alt/F10 and the arrow keys. Confirm every top-level menu and item is
   read, access letters work, and Escape closes one menu level.
3. Open a PDF, check progress announcements at each interval, read a page while the next one is
   processing, use F7 and Previous/Next page, then stop with Escape and keep completed text.
4. Use F6/Shift+F6 in both directions. Hide the status bar and confirm Shift+F6 still exposes the
   current message.
5. Use Find, Find and Replace, Replace All, select-all, cut/copy/paste/undo/redo, and table
   linearization with only the keyboard.
6. Run review with F4/Shift+F4, confirm the item and confidence are announced, and verify the
   “edited text” message.
7. Export to Word, HTML, Markdown and searchable PDF. Open each result with a screen reader and
   confirm reading order, language and RTL behaviour.
8. Toggle high contrast and scaling. Confirm focus rectangles, colours, dialog sizes and text
   remain usable; confirm the document font and interface size settings persist.
9. Open every Settings page and every Help page. Confirm focus starts on the first control and
   returns to the document when the dialog closes.
10. Test API consent with Offline only on and off, cancel a request, apply and undo a correction,
    and confirm diagnostics/report output contains no document text or keys.
11. Check for updates from a test feed, refuse a bad digest, then accept a good one.
12. Uninstall and reinstall; confirm user settings, trial state and saved license survive as
    documented.

Gate: no accessibility regression against the published build; every failure is fixed or recorded
as an accepted, documented limitation. Only then retire the C# build from the release page.

## Cross-cutting work

### Localization

- Every `tr()`/`menu_label()` literal must have an Arabic entry; the translation test enforces it.
- Dynamic labels in `appearance.py`, settings choices and provider lists must also be translated.
- Arabic RTL layout must apply to dialogs, menus and the document.
- French remains available for messages and documents; do not add a French UI.

### Error handling

- Convert service exceptions into short, actionable messages in the status area and a message box
  only when the user must decide something.
- Keep completed text when a page fails; identify the page and offer to continue or stop.
- Never leave temporary files, child processes or locked files behind.

### Testing

- Unit tests for parsers, exporters, API payloads, settings and progress cadence.
- Integration tests with real bundled PDF/image tools and a small fixture set.
- MSAA tests for every new control and dialog.
- A fake HTTP server for updates and API tests; no live keys in tests.
- Manual screen-reader runs at every stage gate, not only at the end.

### Risk register

| Risk | Mitigation |
| --- | --- |
| Paddle runtime is large and slow to start | Reuse one worker, show a “preparing engine” state, keep the UI responsive, and test cold start. |
| Windows OCR language packs vary | Detect packs, name the missing language, and never switch engines silently. |
| PDF layout is complex | Keep native text, OCR image pages only, and test mixed pages and RTL. |
| Searchable PDF text placement is wrong | Verify with extracted text and a screen reader; compare word boxes at 300 DPI. |
| API keys leak into logs | Store with DPAPI, redact diagnostics, and test reports for key patterns. |
| Update feed is compromised | HTTPS, SHA-256 verification, stable-only policy and no silent install. |
| Licensing placeholder blocks real keys | Replace only in the owner's release process; keep Free features independent and tested. |
| Accessibility regressions | MSAA tests plus manual NVDA/JAWS/Narrator gates at every stage. |

## Definition of done

The port is done when all stages pass, the manual acceptance script passes with NVDA, JAWS and
Narrator, the installer and portable build are reproducible, no non-Python application source
remains, and the published Free `v1.1.0.1` feature set works without a license, trial or network
connection.

## Immediate next step

Start **Stage 1**: add the document intake service and PDF/image open path, with 300 DPI page
rendering, native-text preservation, temporary-file cleanup and cancellation. Keep the five
unavailable commands showing their current explicit message until their stage lands.
