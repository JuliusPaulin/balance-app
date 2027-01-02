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
7. Balance also keeps a **content-addressed copy** of every original under the
   local data folder (`…/Balance/receipts/<sha256>.<ext>`, beside
   `expenses.db`). The inbox `processed/` copy is only a trail of what arrived;
   the durable original for “open this receipt later” is the one under
   Application Support. Deleting a receipt removes that blob when nothing else
   points at it. Settings → Receipt originals shows the path and how much space
   it uses.

## Shortcut setup (happy path)

The in-app guide is three visual setup cards and one primary button, plus a
**How it works** carousel (share on phone → Send to Balance → saved → matched
on the Mac):

1. Click **Set up the Shortcut** (Balance signs the bundled recipe with
   `shortcuts sign --mode anyone` and opens it).
2. Click **Add Shortcut** in Shortcuts.
3. On the iPhone, share a receipt → **Send to Balance**.

iCloud requirements, Untrusted Shortcuts, and details sit under **More info**.
If signing fails (no iCloud sign-in, missing `shortcuts` CLI, non-Mac), the
guide expands **Set up manually**.

What we ship:

- `shortcuts/Send to Balance.shortcut` — unsigned recipe
- `scripts/sign_shortcut.sh` — CLI signing for the manual path
- In-app one-click sign-and-open (`POST /api/receipts/inbox/setup-shortcut`)

What we cannot ship from Linux CI: a pre-signed file or a live iCloud share URL.

## Limits

- iCloud Drive must be on for the same Apple ID on both devices.
- Balance only sees new files while it is open (plus a scan at launch).
- Half-synced placeholders (`.icloud`) are skipped until the download finishes.
