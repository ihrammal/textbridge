# TextBridge, Python version

Author: Iman Rammal

This folder holds the only TextBridge application: a Python 3 / wxPython program. The C# version
has been removed. The published Free release `v1.1.0.1` remains the behavioural and accessibility
reference, and [`PORT-PLAN.md`](PORT-PLAN.md) records the ordered path to parity.

## Run

```powershell
cd python
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m textbridge
```

From the repository root you can also double-click `TextBridge.pyw`. The headless Pro command line
does not need wxPython:

```powershell
python TextBridgeCLI.py info
python TextBridgeCLI.py --help
```

There is no `pyproject.toml` or `setup.py` in this tree, so `pip install -e .` is not a supported
command. An installed copy ships `textbridge-cli.exe` and `textbridge.cmd` in its program folder.

## Test

```powershell
cd python
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m unittest discover -s tests -p "test_*.py" -v
```

Use the virtual environment's Python. The system Python does not have wxPython installed. The tests
set `TEXTBRIDGE_NO_SPEECH=1`, so they never speak through the screen reader running on the PC. The
MSAA test reads the real accessible name and role of every control, the same information NVDA, JAWS
and Narrator use.

## What works now

- The published seven-menu order: File, Edit, View, Recognize, Review, Settings, Help.
- PDF, image and text intake, 300 DPI page rendering, PaddleOCR and Windows OCR, live page progress,
  recognition review, pause/resume and checkpoint recovery.
- TXT, Markdown, HTML, DOCX and verified searchable-PDF export, plus the Free batch windows.
- Find/replace, reading appearance, status bar, F6/Shift+F6 focus routes and page navigation.
- Free and Pro editions with an opt-in 14-day trial. Free features never call a licence gate.
- Pro tools: multilingual OCR, document structure, advanced tables, accessible EPUB/semantic
  DOCX/CSV/XLSX exports, searchable-PDF verification, proofreading, translation, advanced batch,
  watched folders, large-document workspace and the headless command line. `region_ocr` is
  registered but deliberately has no service or menu entry.
- English and Arabic UI with RTL layout. French is a document/message language, not a UI language.
- Licensing: `textbridge/licensing.py` contains `is_pro()`, the `pro_feature` decorator, the 14-day
  trial in two signed places, clock-rollback detection, signed license keys, the machine ID and the
  saved license. The public key is still the development `NOT-SET` placeholder, so real activation
  cannot verify genuine keys yet.

Not implemented or not proven: production licence keys, code signing and the update feed, live
AI/translation calls with owner credentials, a real 1,000-page run, over-time watched-folder
behaviour, and any NVDA, JAWS or Narrator session. `PORT-PLAN.md` defines the remaining release
gates.

## Module map

| Module | Responsibility |
| --- | --- |
| `textbridge/__main__.py` | Starts `wx.App`, settings, announcer, `MainFrame` and any document passed on the command line. |
| `textbridge/cli.py` | Headless Pro commands, licence gates and exit codes. |
| `textbridge/services/` | Recognition, OCR engines, export, structure, tables, proofreading, translation, accessible export, batch, monitoring and automation. |
| `textbridge/ui/main_frame.py` | Menus, document area, page controls, status, file I/O and command routing. |
| `textbridge/ui/settings_dialogs.py` | Reading appearance, accessibility, app settings and API/privacy dialogs. |
| `textbridge/ui/find_replace.py` | Keyboard-first Find, Replace and Replace All. |
| `textbridge/ui/diagnostics_dialog.py` | Safe runtime report with copy support. |
| `textbridge/ui/license_dialogs.py` | Activation, Pro notice and trial-ended windows. |
| `textbridge/ui/about_dialog.py` | Version, edition, trial days and author details. |
| `textbridge/a11y.py` | Accessible names, status area, dialog focus and message boxes. |
| `textbridge/i18n.py` | English/Arabic lookup, placeholders and menu access letters. |
| `textbridge/appearance.py` | Document font and colour-contrast helpers. |
| `textbridge/settings.py` | Settings schema, defaults and JSON persistence. |
| `textbridge/licensing.py`, `license_text.py` | Trial, Pro license checks and user-facing edition text. |
| `textbridge/services/ocr_types.py` | Recognition results, review words, progress and documents. |
| `textbridge/services/cancellation.py` | Cancellation for long-running work. |
| `textbridge/resources/ar.json` | Arabic translations. |

## Design rules for new work

- Use wxPython native controls. Do not draw custom controls when a native one is usable.
- Give every control an accessible name. Add each new dialog to the MSAA test.
- Put every new user-visible message in the status area as well as speaking it.
- Restore focus to the document after a dialog closes.
- Add every `tr()`/`menu_label()` literal to `resources/ar.json`; the translation test fails
  otherwise. Translate dynamic choice labels too.
- Preserve Escape, Tab order, F6/Shift+F6, F7 and the published shortcuts.
- Keep Free features free; licensing must never gate recognition or export.
- Never write API keys, document text, private keys or license-issuance logs to diagnostics.
- Run the full test suite before and after each port stage.

## Libraries

- `wxPython`: native Windows controls, screen-reader support, RTL Arabic layout and high-contrast
  colours. It installs `numpy` as its own dependency.
- `cryptography`: Ed25519 license signature checks.
- `prismatoid`: sends status messages to the running screen reader. It is optional at run time;
  without it every message still appears in the status area.
- `comtypes`: development-only, used by the MSAA test.
- Future stages may add document/export libraries; record each one and its licence before adding
  it to `requirements.txt`.

## Help and diagnostics

`help/` and `help/ar/` contain the published help pages. Help menu items open the local file in the
default browser. Runtime diagnostics contain versions, engine/tool availability, folder locations
and license state only; they never contain document text, file paths, API keys or logs.

## Before release

`PORT-PLAN.md` ends with the manual NVDA/JAWS/Narrator acceptance script. Do not describe this
build as an OCR release, publish an installer, or replace the public-key placeholder until those
stages and checks pass.
