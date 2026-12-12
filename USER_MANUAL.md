# TextBridge User Manual

**Version:** 2.0.0 alpha 1 (Python rewrite)
**Interface languages:** English and Arabic
**Recognition languages:** Arabic, English and French
**Platform:** 64-bit Windows 10 or later
**Publication status:** test build. Not yet published.

This manual is written in plain linear text so it can be read with NVDA, JAWS or Narrator. Every section starts with a heading; lists are short and do not depend on visual layout.

---

## 1. What TextBridge does

TextBridge reads text from images and PDF files and puts it in an editable document. It can read scanned pages, photographs, screenshots and PDFs that already contain selectable text. It works without internet and without an account.

Recognition is local. The optional AI image description feature is the only part that sends anything to another company, and it runs only when you choose it and confirm.

TextBridge has two editions:

- **Free.** Opening, reading, OCR, batch OCR and export, editing, export, settings, help and manual updates keep working without a licence, without a trial clock and without expiry.
- **Pro.** Adds AI image descriptions. You can start a 14-day trial, or enter a licence key. Batch OCR and batch export stay Free, exactly as in TextBridge 1.1.0.1.

The Free edition always opens and keeps working. When a Pro trial ends, only Pro features lock.

---

## 2. Install and start

### 2.1 Install

1. Run the TextBridge setup program.
2. Choose **Express** to install the recommended complete setup, or **Custom** to choose components.
3. Custom lets you include or leave out the Paddle OCR engine, the Arabic, English and French recognition models, and the optional ImageMagick image cleanup tools. Recognition needs the engine and at least one model.
4. Choose whether to create a desktop shortcut.
5. Finish setup. You may start TextBridge immediately.

Setup does not need internet, does not register file associations, does not install services or drivers, and does not restart Windows. It installs for the current user by default.

### 2.2 Start

Open TextBridge from the Start menu or desktop shortcut. You can also open a PDF or image with **Open with** and choose TextBridge, or pass a file path to TextBridge.exe. If several paths are passed, the first document opens and the others are not merged silently.

Settings, history and the saved licence live in your user application data folders, not in the program folder. Updating or uninstalling the program does not remove them.

### 2.3 First run

The status area reports the edition. In the Free edition it says that free features work without a licence and that Ctrl+L opens licence options. Nothing is written for a trial until you explicitly start one.

---

## 3. Open a document

1. Press **Ctrl+O**, or choose **File**, **Open**.
2. Choose a PDF or image. Supported images include PNG, JPEG, BMP, TIFF, WebP and GIF. Multi-page TIFF is supported.
3. To open several files at once, choose **File**, **Open Multiple Files**.
4. To read a text file directly, open it; TextBridge shows it without recognition.

The source file is never changed. TextBridge renders temporary page images for recognition and deletes them when the job ends.

If a PDF is password protected, open it in a PDF program, remove the protection, and save a copy first.

---

### 3.1 Recent documents

**File**, **Recent documents** lists the last nine documents you opened, newest first. Each one has a number as its access key. **Clear recent documents** empties the list; it never deletes a file. If a listed file was moved or deleted, TextBridge says so and removes it from the list.

While recognition or an export is running, TextBridge does not open another document. Wait for it to finish, or press **Escape** to stop it first.

## 4. Recognize text

1. Press **Ctrl+R**, or choose **Recognize**, **Read text from document**.
2. Recognition runs in the background. You can keep editing text that is already there.
3. Each completed page is added to the document. Press **F7** to go to the latest completed page.
4. Use **Review**, **Previous page** (**Alt+Left**) and **Next page** (**Alt+Right**) to move between pages.
5. To pause, choose the Pause button or the Pause recognition command. Pause takes effect after the current page.
6. To stop, press **Escape** outside a menu, or use the Cancel button. You are asked to confirm. Completed pages are kept.
7. If a long document is interrupted, TextBridge saves a checkpoint after each page. Starting the same document again resumes after the last finished page instead of starting over.

### 4.1 Choose the document language

Open **Recognize**, **Document language** and choose one of:

- Arabic
- English
- French
- Arabic and English
- Arabic and French
- English and French
- Arabic, English and French

The combined profile is the default and is best for mixed documents. Choosing a single language can be faster and more accurate when the document is clearly in one language.

### 4.2 Digital PDFs

A PDF that already contains selectable text is read as text first, which is faster and exact. A page that is a scan, or that mixes scanned images with text, is recognized from its image. You can turn this preference off in App settings.

### 4.3 Image cleanup

App settings can enable automatic rotation, deskew, grayscale and text-layout preservation. These are optional. Turning deskew on requires the optional ImageMagick component.

---

## 5. Review and correct text

Recognition is not perfect. Check names, numbers and Arabic text.

- **F4** moves to the next low-confidence word or Arabic line and selects it.
- **Shift+F4** moves to the previous one.
- **Review**, **Review text to check** opens a list of all low-confidence items. Choose one and press Go to text.
- Edit the document directly. **Ctrl+Z** undoes your correction. **Ctrl+Y** redoes it.
- **Ctrl+F** finds text; **Ctrl+H** opens find and replace.
- **Select the whole document** with Ctrl+A, then use **Edit**, **Read selected table row by row** when a table needs a linear reading.

If you edit recognized text, later recognition still appends new pages at the end. Your edits are not discarded.

Windows OCR may return no confidence scores. In that case F4 has nothing to rank, so review the text directly.

**Go to page** (**Ctrl+G**, in the **Review** menu) asks for a page number and moves the cursor to the start of that page. It keeps working after you correct the text.

**Document statistics** (**Ctrl+I**, in the **View** menu) opens a readable window with the number of words, characters, lines, paragraphs and recognized pages, the number of low-confidence words to check, and the same counts for the selected text.

### 5.1 Optional online correction (Free, optional)

Online correction is an optional extra for recognized text. It never replaces offline OCR and never stops Arabic, English or French OCR from working.

1. Select the text you want to check. Only that selection is ever sent.
2. Choose **Settings**, **Online correction and privacy**. Turn off offline-only mode, turn on the document-text and online-correction permissions, choose OpenAI, Gemini or Groq, and save your own API key.
3. Select the text, then choose **Recognize**, **Improve text with online service...**. TextBridge shows how many characters will be sent and to which provider, and asks for confirmation. If you decline, nothing is sent. **Recognize**, **Cancel online request** cancels a running request.
4. The request runs in the background. **Stop Request** cancels it.
5. The answer appears next to your original text for review. **Apply Correction** replaces only the selection; **Cancel** keeps your text unchanged.
6. Applying is one undoable edit. Press **Ctrl+Z** to restore the exact original.

Limits and safety:

- The selection is limited to 12,000 characters. Longer selections are refused, never silently shortened.
- A request needs both permissions, a provider, a saved key and your confirmation every time.
- The key is stored in Windows Credential Manager, never in settings, logs, exports or the request URL.
- If the provider refuses the key, reaches a quota, is unavailable or returns unreadable text, the message is shown and your local text stays as it was.
- The document is checked again before the answer is applied. If it changed while you were reviewing, nothing is replaced.

Online correction belongs to the Free edition and remains available after a trial ends.

---

## 6. Save and export

Use **File**, **Export** for the format you need:

- **Plain Text (.txt)**: UTF-8 text. **Ctrl+S** saves the editor text; **Ctrl+Shift+S** saves under a new name. When the open document is a PDF or an image, the first **Ctrl+S** asks for a text file name, and later saves go to that text file. TextBridge refuses to save the text over a PDF or image file.
- **Accessible Word (.docx)**: a real Word document with right-to-left paragraph markup for Arabic. **Ctrl+E** opens this export directly.
- **HTML**: a simple readable page. A mostly Arabic document is marked right-to-left.
- **Markdown**: plain Markdown with headings.
- **Searchable PDF**: a PDF whose pages show the original page images with an invisible text layer, so the file can be searched and selected.

Text exports are written atomically: a partial file is not left behind. The source document is never overwritten. Searchable PDF export runs in the background and can be cancelled.

If you corrected the text after recognition, the searchable PDF uses your corrected text as an invisible layer at the top of each page, because the original word positions no longer match your edits.

Pure Arabic searchable PDF text extracts in logical order, and so do mixed lines that begin with Arabic. A line that begins in English and then contains Arabic, and the position of some Arabic punctuation and numbers, can still extract in visual order; the visible page is still correct.

---

## 7. Batch recognition and export (Free)

Choose **Recognize**, **Batch OCR and Export**. Add files, a folder, or both.

- Choose the output folder.
- Choose one or more formats: TXT, DOCX, searchable PDF.
- Start the batch. Progress is reported for each file.
- Pause stops between pages; Resume continues.
- Cancel keeps every finished file and stops the rest.
- If one file fails, the batch records the error and continues with the next file.
- Output names never overwrite each other and never overwrite a source file.

Batch works in the Free edition with no licence and no trial. It keeps working before, during and after a Pro trial. It does not alter or delete any file.

---

## 8. Pro tools

These tools are new in 2.0 and need an active Pro licence or the opt-in 14-day trial. When the
trial or licence ends they lock; your documents, recognized text and Free features keep working.
Nothing in this section changes recognized text until you confirm, and nothing deletes a source
file.

### 8.1 AI image descriptions

Choose **Recognize**, **Describe Images With AI**. This feature is optional. Offline OCR never needs it.

1. Choose a provider: Gemini, Groq or OpenAI. These are examples; the provider list is in the window.
2. Enter your own API key and save it. The key is stored in Windows Credential Manager under TextBridge, not in settings, logs or exports.
3. Choose the model and the description language: English, Arabic or French.
4. Choose the length: short, standard or detailed.
5. Select the consent check box. The text explains that the selected page images will be sent to the provider, that provider quotas or charges may apply, and that you should not send confidential documents without permission.
6. Confirm the send.
7. Review the description in an editable box. Check that it matches the page and does not invent positions or details.
8. Insert it, or cancel. Insertion is one undoable edit at the cursor.

Only pages that actually contain an image are offered, so a description cannot claim an image on a page that has none. You can cancel or retry. A provider error is shown as a message without the key.

Nothing is sent when the check box is clear. The key is never written to logs, settings or exported documents.

### 8.2 Document structure and outline

Choose **Recognize**, **Document structure and outline**. TextBridge suggests blocks such as
titles, headings, paragraphs, list items, table captions, headers, footers, page numbers and
footnotes, and shows them in reading order. It also shows an outline and warns when a layout is
uncertain.

- Move a block up or down, or change its kind, then read the result.
- Nothing is applied until you confirm. The recognized words themselves are not rewritten.
- Multi-column pages and repeated headers are reported, not silently reordered.

### 8.3 Advanced table extraction

Choose **Recognize**, **Advanced table extraction**. TextBridge groups words into rows and columns,
handles right-to-left tables, and suggests column headings.

- The cell list announces row, column and heading. You can edit a cell copy.
- Warnings explain when the structure is approximate or a merged cell may be wrong.
- Export the detected tables as CSV or Excel, or insert an accessible table description into the document as one undoable edit.

### 8.4 Professional proofreading

Choose **Recognize**, **Professional proofreading**. The checks are offline and cover low-confidence
words, numbers, punctuation, Arabic and Latin punctuation, repeated words, brackets and your own
dictionary.

- Each problem explains what was found and, when safe, suggests a replacement.
- Suggestions change a review copy only. Use **Use Corrected Text** to copy it back as one undoable edit.
- Save a read-only report without changing the document. **Add Word to Dictionary** keeps a word from being flagged again.

### 8.5 Translate document

Choose **Recognize**, **Translate document**. Translation uses your own Gemini, OpenAI or Groq
account. Offline OCR never needs it.

1. Choose the source language or automatic detection, and the target language.
2. Choose the provider and model, and save your API key in Windows Credential Manager.
3. Choose translation only, or the original followed by the translation.
4. Read the consent check box and confirm. Only the recognized text is sent; provider charges may apply.
5. Review the result, then insert it or cancel.

TextBridge refuses to send empty text, text over the length limit, or anything without consent and a key. A provider error is shown without exposing the key.

Translation sends text online, so it is refused while **Offline only mode** is on. Turn that option off in **Settings**, **Online correction and privacy**, when you want to translate.

### 8.6 Language profile and multilingual recognition

Choose **Recognize**, **Recognition language profile**. The window counts Arabic and Latin scripts,
shows line direction and suggests a recognition profile. Choose one or more languages and apply
them for the next recognition.

### 8.7 Searchable PDF verification

Choose **Recognize**, **Verify searchable PDF** after writing a searchable PDF. TextBridge reopens
the file, reads its text layer and reports pages checked, pages with no text, direction and any
mismatch. It reports what it found rather than promising a perfect file.

### 8.8 Accessible exports

In **File**, **Export**:

- **Accessible EPUB (.epub)...** writes a reflowable book with headings, paragraphs, lists and tables, plus an accessibility report.
- **Semantic Word (.docx)...** writes headings, lists and real table markup instead of flat paragraphs.
- **Table CSV (.csv)...** and **Table Excel (.xlsx)...** write the detected tables.

Every accessible export writes a separate read-only report next to the file. Warnings are kept in the report, not hidden.

### 8.9 Advanced batch queue

Choose **Recognize**, **Advanced batch queue**. This extends the Free batch workflow.

- The queue survives a restart. Add files or folders and remove unfinished jobs.
- Save and load profiles for formats, naming, retries and combined output.
- Naming templates such as `{index}-{name}` prevent collisions. A combined text file is optional.
- Pause stops between pages; cancel keeps finished files, checkpoints and the report.

The Free **Batch OCR and Export** command is unchanged and remains available without a licence.

All nine export formats in this window are written, including Accessible EPUB, Semantic Word, Table CSV and Table Excel. A document without a table simply gets no table file. After a run, **Read Last Report** opens the report in a readable window and **Open Output Folder** opens the folder in File Explorer. Press **Escape** or **Close** while the queue is running and TextBridge asks before it stops the queue.

### 8.10 Watched folders

Choose **Recognize**, **Watch folders**. Choose one or more folders and an output folder.

- Only files that have stopped changing are processed, so a half-copied PDF is not read.
- Seen files are remembered, and the output folder is excluded.
- An activity log records what was processed. Source files are never deleted or moved.
- **Reset Seen Files** asks first and only clears the memory, not any document.

The watched folders, the output folder and the options are remembered for the next time you open this window, and the latest lines of the activity log are shown. Monitoring never starts by itself: choose **Start Monitoring** each time. **Open Output Folder** opens the output folder in File Explorer.

### 8.11 Large document workspace

Choose **Recognize**, **Large document workspace**. It shows the page count, resolution, estimated
peak memory, free disk space, checkpoint folder and temporary space used. **Clean Old
Temporary Files** asks first and never touches source documents or finished exports.

### 8.12 Command line

An installed copy includes `textbridge-cli.exe` and a `textbridge.cmd` wrapper in its program
folder (for example `C:\Program Files\TextBridge`, or the per-user
`%LOCALAPPDATA%\Programs\TextBridge` when installed without administrator rights). Open Command
Prompt or PowerShell in that folder, or add the folder to PATH yourself, then run:

    textbridge info
    textbridge recognize files... -o OUTPUT --formats txt,docx,pdf
    textbridge export files... -o OUTPUT --formats epub,semantic-docx
    textbridge structure files... --markdown
    textbridge tables files... -o OUTPUT --formats csv,xlsx
    textbridge proofread files... -o OUTPUT
    textbridge translate files... -o OUTPUT --target ar --consent
    textbridge batch files... -o OUTPUT --retry 2 --naming "{index}-{name}"
    textbridge monitor FOLDER... -o OUTPUT --once

`textbridge-cli.exe info` is equivalent if you prefer the executable name. The installer does not
change your PATH automatically. Add `--json` for machine-readable output. `info` works without a
licence; every command that reads or writes a document is a Pro feature and uses the same licence
and trial state as the window. Recognition, batch OCR and basic exports remain Free in the window.
Exit codes distinguish success, a refusal and a failed document.

---

## 9. Licence, trial and activation

To enter a licence key straight away, press **Ctrl+F12** (**Help**, **Enter License Key**). The focus goes to the License key box.

Press **Ctrl+L**, or choose **Help**, **License and Activation**.

The licence centre offers:

- **Start Pro Trial**: starts the one-time 14-day trial after you confirm. Nothing is written before this choice.
- **Activate License**: copy the key from your email (the whole email is fine) and choose **Paste key and activate**; the key is pasted and checked in one step. You can also paste it into the License key box and press Enter. Spaces, line breaks, hyphens and the other text of the email do not matter.
- **License Information**: shows the edition, machine ID, licensed name, email if present, expiry if present, and the offline limits. You can copy it.
- **Buy or Contact Developer**: shows the developer's email. No price or payment terms are invented in the program.
- **Remove License From This Computer**: asks for confirmation, removes the saved key, and leaves the Free edition working.

### 9.1 Offline limits

Licences and the trial are checked on this computer without internet. The trial is 14 days from the day you start it. Setting the clock back can pause the trial until the correct date is restored; it never blocks Free features. A key can be tied to one computer. Send your machine ID to the developer if you need a key for another computer.

The trial record is kept in two signed places so a single deleted file does not reset it. A record that cannot be verified is reported as unavailable rather than granting a new trial.

### 9.2 If a key is refused

The message explains whether the key is incomplete, not genuine, for another product or edition, expired, or for another computer. Check for typing mistakes first. Contact the developer with the exact message and your machine ID if you need help.

---

## 10. Updates

Choose **Help**, **Check for Updates**.

- A check is a read-only HTTPS request. Nothing is downloaded or installed without your choice.
- The window shows the version and release notes.
- A download must match the published SHA-256 fingerprint. A mismatch deletes the partial file and installs nothing.
- Installing is a separate action. Settings, recognized files and the licence live outside the program folder and are preserved.
- If the network is unavailable, the error is reported and TextBridge keeps working offline.
- Startup checks can be turned off in App settings. A startup failure is silent and never interrupts your work.

This test build is unsigned. Windows SmartScreen may warn about an unknown publisher.

---

## 11. Settings

### 11.1 App settings (Ctrl+,)

General, OCR and update preferences, including interface language, message language, startup sounds, welcome message, status bar, progress announcements, update checks, OCR language profile, digital-text preference, image cleanup, low-confidence threshold and whether the view follows recognized pages.

### 11.2 Accessibility settings

Screen-reader announcements, progress cadence, message language, low-vision options and sound options, grouped in labelled sections.

### 11.3 Reading appearance

Document font family, document size, interface size, bold text and five colour treatments. Windows high contrast is followed when that setting is on.

### 11.4 Online correction and privacy

Offline-only mode and the separate permissions for document content, online correction, image descriptions and table reconstruction. These permissions are off unless you turn them on.

---

## 12. Keyboard shortcuts

- Ctrl+O open; Ctrl+R recognize; Ctrl+S save; Ctrl+Shift+S save as; Ctrl+E export Word.
- Ctrl+Z undo; Ctrl+Y redo; Ctrl+X cut; Ctrl+C copy; Ctrl+V paste; Ctrl+A select all.
- Ctrl+F find; Ctrl+H replace.
- F4 next text to check; Shift+F4 previous.
- Alt+Left previous page; Alt+Right next page; F7 latest completed page; Ctrl+G go to page.
- Ctrl+I document statistics.
- F6 document text; Shift+F6 status message.
- Ctrl+, app settings; Ctrl+L licence centre; Ctrl+F12 enter licence key; F1 help.
- Alt or F10 menu bar; Escape closes one menu level or asks to stop recognition; Alt+F4 closes the window.
- Tab and Shift+Tab move through controls. Ctrl+Tab switches settings tabs.

If your screen reader takes Alt+Left or Alt+Right first, use the Review menu instead.

---

## 13. Privacy

- OCR and file handling are local. Source files are never modified.
- Temporary page images are deleted after the job.
- The licence check is offline and reads a salted machine identifier. It does not collect documents.
- The AI feature sends only the page images you select, only after explicit consent, using your own key.
- Keys are stored in Windows Credential Manager and are never exported.
- Update checks send no document content. They are ordinary HTTPS requests to the configured feed.

Diagnostics and copied reports use licence state without the customer name or email.

---

## 14. Troubleshooting

**The OCR engine is missing.** Reinstall TextBridge with the Paddle OCR component and at least one language model.

**A model is missing.** Reinstall and include the Arabic, English or French model you need.

**Recognition is slow on the first page.** The engine loads its models once. Later pages in the same job are faster.

**Recognition finds nothing.** Check that the page has visible text, that the correct language is chosen, and that the scan is not blank or extremely low resolution.

**A PDF will not open.** It may be damaged or password protected. Try opening it in a PDF program first.

**A dialog does not speak.** Tab to its status area; every important message is also text. Check that a screen reader is running and that announcements are enabled in Accessibility settings.

**The trial says the clock was changed.** Set the correct date and time. Free features keep working.

**An update will not download.** The feed may be unreachable or the fingerprint may be missing or wrong. Nothing is installed on a failed check.

**Text copied from a mixed Arabic/English searchable PDF is out of order.** Arabic-first lines are corrected in this build. A line that starts in English and then contains Arabic, and some Arabic punctuation or number positions, may still extract in visual order. Use the original text export if order matters.

---

## 15. Files, uninstall and support

- Settings: %APPDATA%\TextBridge Alpha\settings.json
- Licence: %APPDATA%\TextBridge Alpha\
- Temporary files: your user temporary folder under TextBridge.
- Program files: the folder chosen during setup.

This alpha installs beside the published TextBridge and keeps its settings, licence and trial records in its own `TextBridge Alpha` folders. The published application's `%APPDATA%\TextBridge` data is read once for settings migration, never changed. A later in-place release will migrate to the normal `TextBridge` folder.

Uninstalling removes the program folder and shortcuts. It does not remove your settings, recognized documents, history or licence.

Support and author contact:

- Email: iman.rammal@gmail.com
- YouTube: https://www.youtube.com/@ihrammal
- Telegram: https://t.me/ihrammal
- Facebook: https://www.facebook.com/sawaaccess
- X: https://x.com/ihrammal
- TikTok: https://www.tiktok.com/@ihrammal

When reporting a problem, include the TextBridge version, Windows version, what you did, what happened, and the exact message. Do not send API keys or confidential documents.
