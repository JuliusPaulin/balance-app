"""Content-addressed storage for receipt originals.

Every successful photo/PDF/CSV ingest writes the bytes once under
``RECEIPTS_DIR/<sha256><ext>``. Several receipt rows may share the same file;
deleting a receipt unlinks the blob only when nothing else points at it.

Older timestamp-named copies and leftovers in the iCloud ``processed/`` folder
can be backfilled onto rows that still remember their bytes via
``receipt_inbox_seen.content_hash`` or an intact ``source_path``.
"""

from __future__ import annotations

import hashlib
import os
from typing import Iterable

import config
from data.schema import db_conn


_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".gif"}
_PDF_EXT = {".pdf"}
_CSV_EXT = {".csv", ".txt"}
_ALLOWED = _IMAGE_EXT | _PDF_EXT | _CSV_EXT


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash_path(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def receipts_dir() -> str:
    path = config.RECEIPTS_DIR
    os.makedirs(path, exist_ok=True)
    return path


def safe_ext(filename: str) -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    return ext if ext in _ALLOWED else ""


def source_type_for_ext(ext: str) -> str:
    if ext in _IMAGE_EXT:
        return "image"
    if ext in _PDF_EXT:
        return "pdf"
    return "csv"


def blob_name(digest: str, ext: str) -> str:
    ext = (ext or ".bin").lower()
    if not ext.startswith("."):
        ext = "." + ext
    return f"{digest}{ext}"


def absolute_path(rel_name: str | None) -> str | None:
    if not rel_name:
        return None
    # Refuse path escape — names are always basename-style.
    name = os.path.basename(rel_name)
    return os.path.join(receipts_dir(), name)


def file_exists(rel_name: str | None) -> bool:
    full = absolute_path(rel_name)
    return bool(full and os.path.isfile(full))


def store_bytes(data: bytes, filename: str) -> dict:
    """Write ``data`` once under a content-addressed name.

    Returns ``{rel_name, source_type, content_hash, byte_size}``.
    """
    if not data:
        raise ValueError("Empty file")
    ext = safe_ext(filename) or ".bin"
    digest = content_hash(data)
    rel = blob_name(digest, ext)
    full = absolute_path(rel)
    assert full is not None
    if not os.path.isfile(full):
        # Write via a temp sibling so a crash mid-write never leaves a
        # half-hash that later uploads would treat as the real blob.
        tmp = full + ".part"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, full)
    return {
        "rel_name": rel,
        "source_type": source_type_for_ext(ext),
        "content_hash": digest,
        "byte_size": len(data),
    }


def refcount(conn, rel_name: str | None, *, exclude_receipt_id: int | None = None) -> int:
    if not rel_name:
        return 0
    if exclude_receipt_id is None:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM receipts WHERE source_path = %s",
            (rel_name,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM receipts "
            "WHERE source_path = %s AND id != %s",
            (rel_name, exclude_receipt_id),
        ).fetchone()
    return int(row["n"] or 0)


def unlink_if_unreferenced(conn, rel_name: str | None,
                           *, exclude_receipt_id: int | None = None) -> bool:
    """Delete the blob when no remaining receipt row points at it."""
    if not rel_name:
        return False
    if refcount(conn, rel_name, exclude_receipt_id=exclude_receipt_id) > 0:
        return False
    full = absolute_path(rel_name)
    if full and os.path.isfile(full):
        try:
            os.unlink(full)
            return True
        except OSError:
            return False
    return False


def storage_stats() -> dict:
    """Path + total size of stored originals (for Settings)."""
    root = receipts_dir()
    total = 0
    files = 0
    try:
        for name in os.listdir(root):
            if name.startswith(".") or name.endswith(".part"):
                continue
            path = os.path.join(root, name)
            if os.path.isfile(path):
                files += 1
                total += os.path.getsize(path)
    except OSError:
        pass
    return {
        "path": root,
        "file_count": files,
        "bytes": total,
    }


def _is_content_addressed(rel_name: str | None) -> bool:
    if not rel_name:
        return False
    stem, ext = os.path.splitext(os.path.basename(rel_name))
    return len(stem) == 64 and all(c in "0123456789abcdef" for c in stem) and bool(ext)


def _adopt_existing_file(conn, receipt_id: int, path: str, filename: str | None) -> bool:
    """Copy/rename ``path`` into the content-addressed store and update the row."""
    if not os.path.isfile(path):
        return False
    with open(path, "rb") as fh:
        data = fh.read()
    if not data:
        return False
    # Prefer the receipt's remembered filename for the extension, else the path.
    stored = store_bytes(data, filename or os.path.basename(path))
    conn.execute(
        "UPDATE receipts SET source_path = %s, content_hash = %s, "
        "byte_size = %s, updated_at = datetime('now') WHERE id = %s",
        (stored["rel_name"], stored["content_hash"], stored["byte_size"],
         receipt_id),
    )
    return True


def backfill_originals(*, inbox_processed: str | None = None) -> dict:
    """Re-link or import originals for receipt rows that can still find them.

    1. Rows whose ``source_path`` file still exists but is not yet hashed →
       rehash into the content-addressed name (and drop the old file if unused).
    2. Rows linked from ``receipt_inbox_seen`` whose blob is missing → scan
       ``processed/`` for a matching content hash and copy it in.
    """
    migrated = 0
    from_inbox = 0
    missing = 0

    # Index processed/ by hash once.
    processed_by_hash: dict[str, str] = {}
    if inbox_processed and os.path.isdir(inbox_processed):
        for name in os.listdir(inbox_processed):
            path = os.path.join(inbox_processed, name)
            if not os.path.isfile(path) or name.startswith("."):
                continue
            try:
                processed_by_hash[content_hash_path(path)] = path
            except OSError:
                continue

    with db_conn() as conn:
        rows = conn.execute(
            "SELECT id, source_path, source_filename, content_hash "
            "FROM receipts WHERE source_type != 'text'"
        ).fetchall()
        seen = {
            r["receipt_id"]: r["content_hash"]
            for r in conn.execute(
                "SELECT receipt_id, content_hash FROM receipt_inbox_seen "
                "WHERE receipt_id IS NOT NULL AND status = 'imported'"
            ).fetchall()
            if r["receipt_id"] is not None
        }

        for row in rows:
            rid = row["id"]
            rel = row["source_path"]
            full = absolute_path(rel) if rel else None

            if full and os.path.isfile(full):
                if row["content_hash"] and _is_content_addressed(rel):
                    continue
                # Intact file — migrate to content-addressed name.
                old_rel = rel
                if _adopt_existing_file(
                    conn, rid, full, row["source_filename"]
                ):
                    migrated += 1
                    new_rel = conn.execute(
                        "SELECT source_path FROM receipts WHERE id = %s",
                        (rid,),
                    ).fetchone()["source_path"]
                    if old_rel and old_rel != new_rel:
                        unlink_if_unreferenced(conn, old_rel)
                continue

            # Missing blob — try inbox processed/ via inbox_seen hash.
            digest = row["content_hash"] or seen.get(rid)
            if digest and digest in processed_by_hash:
                if _adopt_existing_file(
                    conn, rid, processed_by_hash[digest],
                    row["source_filename"],
                ):
                    from_inbox += 1
                    continue
            missing += 1

    return {
        "migrated": migrated,
        "from_inbox": from_inbox,
        "missing": missing,
    }


def iter_receipt_files() -> Iterable[str]:
    root = receipts_dir()
    try:
        names = os.listdir(root)
    except OSError:
        return
    for name in names:
        if name.startswith(".") or name.endswith(".part"):
            continue
        path = os.path.join(root, name)
        if os.path.isfile(path):
            yield path
