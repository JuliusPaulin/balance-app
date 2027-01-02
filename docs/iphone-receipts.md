# Receipts from iPhone (iCloud inbox)

Local-first path from the iPhone share sheet to Balance on the Mac. No server,
no iOS app, no Apple Developer account.

## Shape

1. **Opt-in** in Settings → Receipts from iPhone (off by default). Manual import
   on the Receipts page is unchanged.
2. Balance creates **`Balance Inbox`** in iCloud Drive
   (`~/Library/Mobile Documents/com~apple~CloudDocs/Balance Inbox`) with
   `processed/` and `failed/` subfolders.
3. An iOS Shortcut **Send to Balance** accepts images, PDFs and files from the
   share sheet and saves them into that folder with unique names.
4. While Balance is running (and once at launch) it watches the inbox, runs each
   new file through the existing receipts pipeline (OCR → parse → amount/date
   match ±3 days → picker when several fit), then moves the file to
   `processed/` or `failed/`.
5. The same bytes are never imported twice (SHA-256 content hash).
6. Bonus: Balance.app registers for images and PDFs so AirDrop / Open With feed
   the same pipeline.

## Shortcut distribution

Unsigned `.shortcut` files will not import on modern iOS. Signing uses
`shortcuts sign` on a Mac with an iCloud login — still no Developer Program.

What we ship:

- `shortcuts/Send to Balance.shortcut` — unsigned recipe
- `scripts/sign_shortcut.sh` — signs it for AirDrop / iCloud share
- In-app guide with Mac build steps (the reliable default) and a field for an
  iCloud share link so Balance can show a QR once you have one

What we cannot ship from Linux CI: a pre-signed file or a live iCloud share URL.
Those require Julius’s Apple ID once.

## Limits

- iCloud Drive must be on for the same Apple ID on both devices.
- Balance only sees new files while it is open (plus a scan at launch).
- Half-synced placeholders (`.icloud`) are skipped until the download finishes.
- Untrusted Shortcuts may need enabling on the phone for a signed-from-elsewhere
  import; a Shortcut built on your own Mac and synced via iCloud usually does not.
