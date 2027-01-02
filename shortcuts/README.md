# Send to Balance (iOS Shortcut)

Saves shared photos, PDFs and files into **iCloud Drive → Balance Inbox**, where
Balance on the Mac picks them up. No server, no Apple Developer account.

## Files

| File | What |
|------|------|
| `Send to Balance.shortcut` | Unsigned binary plist (the recipe) |
| `Send to Balance.xml` | Same recipe as readable XML |

iOS 15+ **refuses unsigned** `.shortcut` files. Signing needs a Mac signed into
iCloud (`shortcuts sign`), not a paid developer membership.

## Install

**Recommended:** build it by hand in Shortcuts on the Mac (same Apple ID as the
phone). Balance → Settings → Receipts from iPhone → Set up the Shortcut walks
through the steps. The shortcut syncs to the iPhone when Shortcuts iCloud sync
is on.

**Or sign the shipped file on a Mac:**

```sh
./scripts/sign_shortcut.sh
```

Then AirDrop `Send to Balance.signed.shortcut` to the iPhone, or in Shortcuts
use Share → Copy iCloud Link and paste that link into Balance’s setup guide for
a QR code.

If iOS blocks the import, enable **Allow Untrusted Shortcuts** under
Settings → Shortcuts.

## Rebuild the unsigned recipe

```sh
python3 scripts/build_send_to_balance_shortcut.py
```
