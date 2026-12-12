# TextBridge — Python edition

TextBridge is a Windows application by Iman Rammal that turns Arabic, English and French images and
scanned PDFs into editable text. This repository now contains the **Python and wxPython** edition.
The former C#/XAML application source, installer scripts and PowerShell build scripts have been
removed.

Published reference: [TextBridge 1.1.0, corrected build 1.1.0.1](https://github.com/ihrammal/textbridge/releases/tag/v1.1.0.1).
That release is the behavioural and accessibility baseline. The Python edition is being brought to
parity in ordered stages; see [`python/PORT-PLAN.md`](python/PORT-PLAN.md).

## Current status

This is the **unpublished 2.0.0 Alpha 1** candidate. It is a full Python/wxPython rewrite of the
published Free `v1.1.0.1` application, prepared for the owner's screen-reader test. It is not
published, tagged, signed or uploaded.

Working now:

- Seven-menu layout in the published order: File, Edit, View, Recognize, Review, Settings, Help.
- Recent documents, Go to page (Ctrl+G) and Document statistics (Ctrl+I).
- Opening PDFs and images, digital-PDF text preference, and offline Arabic/English/French OCR with
  the bundled PaddleOCR runtime or Windows OCR.
- Page navigation, live progress, pause/resume/cancel, low-confidence review, table linear reading,
  editing, undo/redo, find and replace.
- TXT, Markdown, HTML, DOCX and searchable-PDF export, plus folder batch OCR and export.
- AI image descriptions and optional online correction (both opt-in and consent-gated).
- Reading appearance, accessibility, app settings, API/privacy, diagnostics, About and licence
  windows, and a manual update check.
- English and Arabic interface, right-to-left Arabic layout, Windows high contrast and text scaling.
- PyInstaller one-folder build and an Inno Setup installer with Express and Custom components.

The Alpha also contains the new **Pro** tools: document structure and outline, advanced table
extraction with CSV/XLSX export, professional proofreading, document translation, accessible EPUB
and semantic Word export, searchable-PDF verification, the persistent advanced batch queue,
watched-folder automation, language profiles, large-document checks, and a headless command line.
`region_ocr` is registered but not implemented and is not exposed in any menu.

Batch OCR and batch export are **Free**, exactly as in `v1.1.0.1`, as are all previously Free
recognition, review and export workflows. The 14-day Pro trial is opt-in; after it ends only the
new Pro tools lock, and existing documents are never deleted.

The Alpha installs beside the published application and keeps its settings, licence, trial records
and OCR cache in its own `TextBridge Alpha` folders. The published application's data is read once
for migration and is never changed. See [`RELEASE_READINESS.md`](RELEASE_READINESS.md) for the
remaining owner steps: the NVDA test, the production public key, update feed, signing and the final
in-place upgrade decision.

### If Windows shows a warning

The installer is not yet digitally signed, so Windows SmartScreen may say
"Windows protected your PC". Check that you downloaded `TextBridge-Setup-<version>.exe` from this
GitHub page, then choose **More info** and **Run anyway**. Setup needs
Windows 10 or 11 (64-bit) and does not need an administrator account.
If the file is blocked, right-click it, choose **Properties**, tick **Unblock**
and choose **OK**.

### إذا ظهر تحذير من Windows

المثبّت غير موقّع رقميًا بعد، لذلك قد يعرض Windows SmartScreen رسالة
«Windows protected your PC». تأكد من أنك نزّلت الملف `TextBridge-Setup-<version>.exe` من صفحة GitHub
هذه، ثم اختر **More info** (مزيد من المعلومات) ثم **Run anyway** (تشغيل على أي حال).
يحتاج TextBridge إلى Windows 10 أو 11 بنظام 64 بت، ولا يحتاج إلى حساب مسؤول.
إذا كان الملف محظورًا فانقر عليه بزر الفأرة الأيمن واختر **خصائص**، وحدد
**إلغاء الحظر** ثم اختر **موافق**.

## Run from the repository

Requirements: Windows 10/11 (64-bit), Python 3.10 or newer, and the packages in
[`python/requirements.txt`](python/requirements.txt).

```powershell
cd python
.venv\Scripts\python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m textbridge
```

You can also double-click [`TextBridge.pyw`](TextBridge.pyw) or run `pythonw TextBridge.pyw`.

To run the command line from the repository, without installing anything:

```powershell
python TextBridgeCLI.py info
python TextBridgeCLI.py recognize "C:\Scans\file.pdf" -o "C:\Output" --formats txt,docx
```

`info` is Free. `recognize` and every command that reads or writes a document are Pro (trial or
licence), exactly like the matching window commands. An installed copy includes
`textbridge-cli.exe` and a `textbridge.cmd` wrapper in its program
folder (for example `C:\Program Files\TextBridge`). Run `textbridge` from that folder, or add the
folder to your PATH first. The command line provides headless `info`, `recognize`, `export`,
`structure`, `tables`, `proofread`, `translate`, `batch` and `monitor` commands. Pro commands
honour the same Alpha licence and trial state as the window; `--json` gives machine-readable
output.

## Test

```powershell
cd python
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m unittest discover -s tests -p "test_*.py" -v
```

The current run is **399 application tests, OK**, plus 24 developer licence-tool tests. A dialog that opens unexpectedly makes the suite wait for ever, so run a single module with a time limit when you change window code. The tests
never speak through the screen reader on your computer. The MSAA tests read the real accessible
names and roles that NVDA, JAWS and Narrator see. Real screen-reader sessions are **not executed**
in this pass and remain the owner's release gate.

## What is in the repository

| Path | Purpose |
| --- | --- |
| `python/textbridge/` | The wxPython application and services. |
| `python/tests/` | Unit, translation, UI and MSAA tests. |
| `python/PORT-PLAN.md` | Ordered plan for OCR, progress, review, export, API, updates and packaging. |
| `python/LICENSING.md` | The licence model and the registered Pro feature IDs. |
| `PRO_DEVELOPMENT_PROGRESS.md` | Current Pro implementation state, tests, limitations and next steps. |
| `runtime/` | Bundled Poppler, ImageMagick and the private PaddleOCR runtime and models. |
| `build/` | PyInstaller and Inno Setup build scripts, plus the installer definition. |
| `help/` | Published English and Arabic help pages. |
| `resources/` | Shared notices, model metadata and icons. |
| `docs/` | Historical release, OCR and update documentation. |
| `artifacts/` | Existing release evidence and checksums. |
| `FREE_BASELINE.md` | Audit of the published Free feature set and accessibility contract. |

## Accessibility

- wxPython uses native Windows controls, so screen readers treat menus, text boxes, buttons and
  dialogs as normal Windows controls.
- Every message is written into a focusable status area and announced through the screen reader
  when one is running.
- Dialogs move focus to their first control, keep a predictable Tab order, close with Escape and
  return focus to the document.
- Keyboard routes: Ctrl+O/S/Shift+S/E, Ctrl+F/H, F6/Shift+F6, F7, F4/Shift+F4, Ctrl+, Ctrl+L, F1
  and Escape to stop work.
- The manual NVDA/JAWS/Narrator acceptance script is in [`NVDA-TEST-CHECKLIST.md`](NVDA-TEST-CHECKLIST.md) and the port plan.

## Licensing

TextBridge is free for noncommercial use. Commercial use requires prior written permission from
iman.rammal@gmail.com. See [`LICENSE`](LICENSE). Third-party components retain their own licenses.

The Python edition keeps the published Free capabilities free, including batch OCR and batch export.
The opt-in Pro trial and licence system unlock the new Pro tools listed above; Free commands never
pass through a Pro gate. The current public key is a development placeholder, so real license keys
are not accepted until the owner replaces it during release; the private key and license-issuance
logs must never be committed.

## Author

Iman Rammal

- Braille Training Specialist
- NVDA Certified Expert
- Microsoft Word with NVDA Certified Expert
- JAWS Certified
- Assistive technology trainer
- Translator / interpreter

Email: iman.rammal@gmail.com

- YouTube: https://www.youtube.com/@ihrammal
- Telegram: https://t.me/ihrammal
- Facebook: https://www.facebook.com/sawaaccess
- X: https://x.com/ihrammal
- TikTok: https://www.tiktok.com/@ihrammal
