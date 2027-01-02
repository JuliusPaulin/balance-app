#!/usr/bin/env bash
# Sign the shipped "Send to Balance" Shortcut so an iPhone can import it.
#
# Needs: a Mac signed into iCloud (Apple Account). Does NOT need a paid
# Apple Developer account. iOS 15+ refuses unsigned .shortcut files.
#
# Usage: ./scripts/sign_shortcut.sh
#        ./scripts/sign_shortcut.sh path/to/unsigned.shortcut
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
INPUT="${1:-$ROOT/shortcuts/Send to Balance.shortcut}"
# Basename must be exactly "Send to Balance.shortcut" — Shortcuts names the
# import from the file. Write beside a build/ dir so we never overwrite the
# unsigned recipe in shortcuts/.
OUTPUT="${2:-$ROOT/build/Send to Balance.shortcut}"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Signing only works on macOS (the shortcuts CLI talks to iCloud)." >&2
  exit 1
fi
if ! command -v shortcuts >/dev/null 2>&1; then
  echo "The shortcuts CLI is missing. Open the Shortcuts app once, then retry." >&2
  exit 1
fi
if [[ ! -f "$INPUT" ]]; then
  echo "Missing unsigned shortcut at: $INPUT" >&2
  echo "Run: python3 scripts/build_send_to_balance_shortcut.py" >&2
  exit 1
fi

mkdir -p "$(dirname "$OUTPUT")"
echo "Signing $INPUT → $OUTPUT (mode: anyone)…"
shortcuts sign --mode anyone --input "$INPUT" --output "$OUTPUT"
echo "Done. AirDrop '$OUTPUT' to your iPhone, or Share → Copy iCloud Link"
echo "from Shortcuts and paste that link into Balance → Settings."
echo "Import name will be: Send to Balance"
