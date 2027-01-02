# Send to Balance (iOS Shortcut)

Saves shared photos, PDFs and files into **iCloud Drive → Shortcuts → Balance
Inbox** (Shortcuts' own iCloud Documents folder — that is what Save File with
“iCloud Drive” actually writes). Balance on the Mac watches that folder (and
the CloudDocs Balance Inbox for manual drops). No server, no Apple Developer
account.

## Files

| File | What |
|------|------|
| `Send to Balance.shortcut` | Unsigned binary plist (the recipe) |
| `Send to Balance.xml` | Same recipe as readable XML |

iOS 15+ **refuses unsigned** `.shortcut` files. Signing needs a Mac signed into
iCloud (`shortcuts sign`), not a paid developer membership.

## Install

**Recommended:** Balance → Settings → Receipts from iPhone → **Set up the
Shortcut**. That signs the bundled recipe on this Mac and opens Shortcuts so
you can click Add Shortcut. It syncs to the iPhone when Shortcuts iCloud sync
is on.

**Manual:** build it by hand in Shortcuts (steps in the in-app guide), or:

```sh
./scripts/sign_shortcut.sh
```

Then AirDrop `build/Send to Balance.shortcut` to the iPhone, or in Shortcuts
use Share → Copy iCloud Link. The file basename is the import name — keep it
exactly `Send to Balance.shortcut`.

If iOS blocks the import, enable **Allow Untrusted Shortcuts** under
Settings → Shortcuts.

## Rebuild the unsigned recipe

```sh
python3 scripts/build_send_to_balance_shortcut.py
```
