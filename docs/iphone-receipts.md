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

## Shortcut setup (happy path)

On the Mac where Balance runs:

1. Settings → enable **Receive receipts from iPhone** → **Set up the Shortcut**.
2. Balance runs `shortcuts sign --mode anyone` on the bundled recipe and opens
   the signed file; click **Add Shortcut** in Shortcuts.
3. On the iPhone, share a receipt and pick **Send to Balance**.

Needs the same Apple ID on both devices with iCloud Drive on. The shortcut
syncs through Shortcuts iCloud sync. Signing uses your Mac’s iCloud login —
still no Developer Program. If iOS blocks a signed-from-elsewhere import,
enable **Allow Untrusted Shortcuts** under Settings → Shortcuts.

If signing fails (no iCloud sign-in, missing `shortcuts` CLI, non-Mac), the
guide expands **Set up manually** (build in Shortcuts, or download +
`scripts/sign_shortcut.sh`).

What we ship:

- `shortcuts/Send to Balance.shortcut` — unsigned recipe
- `scripts/sign_shortcut.sh` — CLI signing for the manual path
- In-app one-click sign-and-open (`POST /api/receipts/inbox/setup-shortcut`)

What we cannot ship from Linux CI: a pre-signed file or a live iCloud share URL.

## Limits

- iCloud Drive must be on for the same Apple ID on both devices.
- Balance only sees new files while it is open (plus a scan at launch).
- Half-synced placeholders (`.icloud`) are skipped until the download finishes.
