# Receipt originals

Balance keeps the photo, PDF or CSV behind every imported receipt so you can
open an old one later.

## Where

Files live next to the database:

```
~/Library/Application Support/Balance/receipts/<sha256>.<ext>
```

Override with `RECEIPTS_DIR`. Settings → **Receipt originals** shows the path
and the total size on disk.

## How

- Every successful upload, iPhone-inbox import, and Open With / AirDrop ingest
  stores the bytes once under a SHA-256 name (content-addressed).
- Several receipt rows may share one file when the bytes are identical.
- Deleting a receipt unlinks the file only when no other receipt still points
  at it.
- Pasted text never has a file; the detail window simply omits the Original
  block.
- Older receipts whose file still exists (including leftovers in the iCloud
  inbox `processed/` folder, matched by content hash) are re-linked on launch.
  When the bytes are gone, the detail window says **Original not saved**.

## Buttons

On a receipt detail (Receipts page or from a linked transaction → Open):

- Thumbnail / document chip — opens full size (images) or the file (PDF/CSV)
- **Save original…** — exports a copy under the original filename
- **Show in Finder** — `open -R` on the stored blob (macOS)
