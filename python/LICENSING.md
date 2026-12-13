# TextBridge licensing design (Python edition)

Status: **implemented in TextBridge 2.0.0.** The License menu, trial-start button and
license windows are built. This document is the design of record for the runtime entitlement
model, license format, trial handling, migration, key management and recovery.

## One application, three runtime states

TextBridge is one application and one installer. There are no Free, Trial or Pro forks.

| State | How it is reached | What changes |
| --- | --- | --- |
| Free | No valid license and no active trial. | Every capability in the published Free `v1.1.0.1` baseline keeps working. |
| Trial | The user explicitly starts the 14-day Pro trial. | New Pro-only capabilities run until the trial expires. |
| Pro | A valid signed license is stored for this Windows user. | New Pro-only capabilities run for the license term. |

Free is the safe fallback. A missing, corrupt, expired or wrong-device license never blocks the
application and never removes a Free capability. A trial that ends quietly returns the application
to Free.

### Free baseline is not gated

The published Free release includes single-document PDF/image recognition, the recognition review
window, batch OCR and batch export, text/DOCX/HTML/Markdown/searchable-PDF export, find/replace,
reading appearance, help, diagnostics and settings. Those remain Free in this edition. Only
genuinely new work is Pro; in this alpha that is AI image descriptions. The port plan records the
exact stages; no existing command may be moved behind `require_pro()`.

### One entitlement service

`textbridge.licensing` is the only place that decides entitlement:

- `LicenseService.snapshot` reports `Edition.FREE`, `Edition.TRIAL` or `Edition.PRO`.
- `LicenseService.check_feature(feature_id)` refreshes the license and trial and returns whether a
  privileged action may run.
- `require_pro(feature_id)` is the guarded entry point for new Pro actions.
- `pro_feature(feature_id)` wraps a callable with the same check.
- `PRO_FEATURES` maps stable IDs to developer-facing labels. An unknown ID raises `ValueError`; a
  menu item, CLI command or batch worker cannot invent a feature name. `batch_ocr` and
  `batch_export` are deliberately not registered: they are Free.

  The registered IDs are `ai_image_descriptions`, `intelligent_multilingual_ocr`, `region_ocr`,
  `document_structure`, `advanced_tables`, `accessible_exports`, `pdf_verification`,
  `professional_proofreading`, `translation`, `advanced_batch`, `folder_monitoring`,
  `command_line_automation` and `large_documents`. `region_ocr` is registered but has no service or
  UI and is not exposed in any menu; it must stay hidden until implemented and tested.

Every privileged action re-reads and re-verifies the saved license. `is_pro()` is a cached UI
convenience only and must not be used as the guard for new work.

## License format

### Current schema (v2)

The license is an Ed25519-signed, versioned, canonical JSON payload:

| Field | Meaning |
| --- | --- |
| `v` | Payload schema version, currently `2`. |
| `p` | Product identifier, always `TEXT_BRIDGE`. |
| `d` | Edition, always `pro`. |
| `n` | Customer display name or customer identifier. Required; kept short. |
| `e` | Customer contact email. Optional, so PII is minimized. |
| `i` | Issue date, ISO `YYYY-MM-DD`. |
| `x` | Optional last valid date, ISO `YYYY-MM-DD`. Omit for no expiry. |
| `m` | Optional normalized machine ID. Omit for a portable license. |

The payload is serialized with sorted keys, no insignificant whitespace and UTF-8, and signed with
Ed25519 over `b"TextBridgeLicense2\0" + payload`. The signature is checked before any field is
parsed. Version 2 also requires the signed bytes to equal the canonical serialization, so two tools
cannot produce different signed forms of the same claims.

The key text is Crockford Base32 without `I`, `L`, `O` or `U`, grouped in fives. Spaces, hyphens,
line breaks, case and the look-alike letters `O`, `I` and `L` are normalized before decoding.

### Legacy schema (v1)

Existing keys issued by the published C# build use format byte `1`, product `TextBridge`, the
`b"TextBridgeLicense1\0"` prefix and non-canonical JSON. The Python service still accepts those
keys, including machine-bound and expiring keys. New keys are always issued as v2. This is the
migration path for customers who already hold a license.

### Verification order and errors

1. Missing public key: `NoPublicKey`.
2. Text cannot be decoded, length is wrong, or the format byte is unsupported:
   `BadFormat` or `UnsupportedVersion`.
3. Signature is invalid: `BadSignature`.
4. Payload is not an object, has duplicate keys, has unknown/missing fields, or is not canonical:
   `BadFormat`.
5. Product is not `TEXT_BRIDGE` (v2) or `TextBridge` (v1): `WrongProduct`.
6. Edition is not `pro`: `WrongEdition`.
7. Today is after `x`: `Expired`.
8. `m` is present and does not match this computer: `WrongMachine`.

Payloads are capped at 4 KiB. Field lengths are bounded. Dates must parse and `i` cannot be after
`x`. The verifier never executes or trusts a payload field before the signature passes.

### Storage

- The public key is the only key in the application:
  `python/textbridge/resources/license-public-key.txt`. It contains `NOT-SET` until the owner
  installs the production public key.
- The activated key is stored at `%APPDATA%\TextBridge\license.dat` (the Alpha used
  `%APPDATA%\TextBridge Alpha`; its key is copied once),
  protected with Windows DPAPI for the current user. The file never contains a `pro=true` flag;
  the key is verified again on every refresh and every privileged action. The final 2.0 release
  uses `%APPDATA%\TextBridge` and migrates the Alpha data once; see "Alpha isolation" below.
- No document text, API key, private key or issuance log is stored with the license.

## Trial

### Opt-in

A trial does **not** start when the application is opened, when an existing Free install is
upgraded, or when the user first uses a Free feature. `TrialService.evaluate()` returns
`TrialStatus.NOT_STARTED` and writes nothing. `TrialService.start()` is called only by the explicit
"Start Pro trial" action (TB-03) or by a clearly marked Pro action with the user's confirmation.
Existing trial records written by earlier builds are honored and continue to count down.

Default length: **14 days**, defined once as `TRIAL_DAYS`.

### Two signed records

The start time and last-seen time are stored in two user-local places:

1. `%APPDATA%\TextBridge\cache\state.cache` (hidden file).
2. `HKCU\Software\TextBridge\Runtime`, value `Cache` (registry).

Each record is Base64 text containing `1|start|last_seen|HMAC-SHA256`. The HMAC key is derived from
a domain separator and the machine ID. The copies are independent enough that deleting one does
not restart the trial: the other copy restores it. If the two differ, the earlier start and later
last-seen date win. If both are edited so neither verifies, the state is `Tampered` and the trial is
not active; Free still works.

This is **tamper-evidence, not a security boundary**. The application is open source; a determined
person can rebuild it, delete both records and reinstall, or forge a local HMAC. The design stops
casual clock and file edits, not a skilled attacker. There is no online activation or server check.

### Clock rollback

Times are stored and compared in UTC, so time-zone changes and daylight-saving transitions do not
matter. A backwards jump of more than **24 hours** is treated as a clock rollback; smaller
corrections (NTP, manual time fixes) are tolerated. A rollback stops the trial until the clock is
correct again, but never blocks Free features. The status is recoverable: once the clock catches up
to the last seen UTC time, the trial continues with only its real remaining days. Users who see a
rollback message are told to set the correct date and time or contact the developer.

## Key management and issuance

### Private key

- The private Ed25519 key lives **outside the repository**, in a folder the keygen refuses to place
  inside the project.
- The key file is an encrypted PKCS#8 PEM when a passphrase is supplied. The passphrase is entered
  at the keyboard or supplied through `TEXTBRIDGE_KEY_PASSPHRASE` for an automated run; it is never
  written to disk, logs or the repository.
- Back up the private key offline in at least two secure locations. If it is lost, new licenses
  cannot be issued. If it is exposed, publish a new build with a new public key and reissue.
- The application source, build and installer contain only the public key. The developer tool
  `licensing.py` is kept in a separate key generator folder outside this repository (see its
  guide, HOW TO MAKE LICENSE KEYS.txt). It is not part of the application package and must
  never be shipped.

### Issuance register

The key generator's `issue` command appends a row to a private CSV register beside the private key (or the
path given with `--register`). The row records the issue time, customer display name, optional
email, product, edition, issue/expiry dates, machine binding and a short SHA-256 fingerprint of the
key. It does **not** store the full license key. The register must remain outside the repository.
The keygen refuses a register inside the project.

### Transfer and recovery policy

Proposed technical policy, pending the owner's commercial approval:

- A license without `m` is portable between computers.
- A license with `m` is bound to that machine ID. A replacement is issued when the customer changes
  hardware or reinstalls Windows, using the issuance register and the customer's contact details.
- A lost key can be reissued from the register. The old key is not revoked offline; expiry still
  applies.
- No automatic migration to a paid plan and no expiry of Free capabilities. Commercial terms,
  pricing, refunds, support scope and purchase URL are configuration owned by the developer and are
  not invented here.

## Alpha isolation

The Alpha is installed beside the published 1.1.0.1 application and must not share mutable data:

- Alpha settings, `license.dat` and trial cache: `%APPDATA%\TextBridge Alpha`.
- Alpha OCR cache and checkpoints: `%LOCALAPPDATA%\TextBridge Alpha`.
- Alpha trial registry value: `HKCU\Software\TextBridge Alpha\Runtime`.
- The published `%APPDATA%\TextBridge` profile and `HKCU\Software\TextBridge` are read once for
  settings and credential migration, never written or deleted.

Planned in-place upgrade: after the owner retires the side-by-side test, the final 2.0 release
sets `PROFILE_FOLDER_NAME` to `TextBridge`, keeps the same JSON key names, and imports missing
settings and legacy credentials from the published folder once. Trial and licence records are not
copied from the published app; a fresh 2.0 profile starts Free, and the owner can activate a key.
The published application remains installed until the owner explicitly runs the 2.0 installer.

## User data backup and recovery

TextBridge Alpha user data lives in `%APPDATA%\TextBridge Alpha`:

- `settings.json` — preferences. Unknown keys from older versions are preserved.
- `license.dat` — DPAPI-protected signed key for the current Windows user.
- `cache\state.cache` — hidden trial record (also mirrored in `HKCU\Software\TextBridge Alpha\Runtime`).

Back up the whole folder while TextBridge is closed. Restore it to the same Windows user profile;
DPAPI-protected `license.dat` will not decrypt under a different Windows account, so keep the
original key text or reissue the license. Deleting `cache\state.cache` and the registry value can
reset or end a trial; this is a documented offline limitation, not a Free-feature loss.

## Migration and regression guarantees

- Existing v1 license keys remain valid.
- Existing signed trial records remain valid and keep their original start date.
- Existing `settings.json`, `license.dat` and registry values are read without rewrite where
  possible; unknown settings keys are kept.
- Fresh installs and upgraded Free installs do not consume a trial automatically.
- A user never loses Free access when a license or trial fails.

## Test coverage for this stage

Automated tests cover:

- valid v2 key, canonical payload, optional email;
- valid legacy v1 key and pinned cross-component key;
- wrong product, wrong edition, expired, corrupted, unsupported version, oversized payload,
  duplicate JSON keys, non-canonical v2 payload;
- wrong device and portable keys;
- explicit trial start, no start on open, existing-record migration, trial expiry, tamper,
  two-location restore, save failure;
- clock rollback beyond 24 hours, small corrections, time-zone/DST equivalence, recovery;
- feature IDs, unknown feature rejection, re-verification on every privileged action;
- keygen refusal inside the project, issuance register location rules, and no full key in the
  register (the interactive passphrase prompt of `keygen` is not covered by an automated test).

Not covered at this stage: the License menu and dialog tab order (TB-03), screen-reader manual
runs, installer packaging, and a production public key. Those are tracked as open items.

Until TB-03, no window calls `LicenseService.start_trial()`: a fresh install reports the free
edition and stays Free until the "Start Pro trial" control exists. Trial records written by earlier
builds are still read and continue counting down.
