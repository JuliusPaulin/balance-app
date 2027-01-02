"""iCloud Drive inbox for receipts sent from an iPhone.

Opt-in. When enabled, Balance watches ``Balance Inbox`` folders that the
iPhone Shortcut (or a manual drop) can write into, ingests each new photo/PDF
through the same pipeline as the Receipts page, and moves the file to
``processed/`` or ``failed/``.

Why two folders: Shortcuts' **Save File** action with
``WFFileStorageService = iCloud Drive`` and path ``/Balance Inbox/…`` does
**not** write to the user's iCloud Drive root
(``com~apple~CloudDocs``). It writes into the Shortcuts app's own iCloud
container:

``~/Library/Mobile Documents/iCloud~is~workflow~my~workflows/Documents/Balance Inbox``

which appears in Files as **iCloud Drive → Shortcuts → Balance Inbox**.
Balance therefore watches that Shortcuts Documents path (what the bundled
recipe actually hits on iPhone and Mac) **and** the CloudDocs path (manual
drops / older assumptions). An env override (``BALANCE_INBOX_DIR``) stays a
single root — tests use that.

Idempotency is by content hash: the same bytes are never imported twice while
the receipt they created still exists. Deleting that receipt lets the same
file be imported again. A prior **failed** attempt is not terminal — the same
file can be retried after a fix, on an app update, or via Retry failed.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import threading
import time

import config
from core import current_user_id
from data.schema import db_conn
from services import receipt_ingest

log = logging.getLogger("balance.receipt_inbox")

INBOX_FOLDER_NAME = "Balance Inbox"
PROCESSED = "processed"
FAILED = "failed"

# iCloud placeholder / half-written names we must never touch.
_SKIP_PREFIXES = (".", "~$")
_SKIP_SUFFIXES = (".icloud", ".tmp", ".part", ".download", ".crdownload")

# A file is "ready" when its size stays put for this long.
_STABLE_SECONDS = 1.5
_SIZE_PROBE_GAP = 0.4


def default_inbox_path() -> str:
    """CloudDocs iCloud Drive root — manual drops and AirDrop copies land here."""
    return os.path.join(
        os.path.expanduser("~"),
        "Library",
        "Mobile Documents",
        "com~apple~CloudDocs",
        INBOX_FOLDER_NAME,
    )


def shortcuts_documents_inbox_path() -> str:
    """Where Shortcuts' Save File (iCloud Drive) actually writes Balance Inbox.

    Path relative to the Shortcuts iCloud container Documents folder — not
    ``com~apple~CloudDocs``. Existing installed shortcuts keep working because
    we watch this location rather than asking users to reinstall.
    """
    return os.path.join(
        os.path.expanduser("~"),
        "Library",
        "Mobile Documents",
        "iCloud~is~workflow~my~workflows",
        "Documents",
        INBOX_FOLDER_NAME,
    )


def inbox_path() -> str:
    """Primary inbox root (CloudDocs, or ``BALANCE_INBOX_DIR`` override)."""
    configured = getattr(config, "BALANCE_INBOX_DIR", None)
    if configured:
        return configured
    return default_inbox_path()


def inbox_roots() -> list[str]:
    """Every folder the watcher scans.

    A ``BALANCE_INBOX_DIR`` override is exclusive (tests / custom installs).
    Otherwise CloudDocs + the Shortcuts Documents container.
    """
    if os.environ.get("BALANCE_INBOX_DIR", "").strip():
        return [inbox_path()]
    roots = [default_inbox_path(), shortcuts_documents_inbox_path()]
    # Preserve order, drop duplicates (same path via symlink / expanduser).
    out: list[str] = []
    seen: set[str] = set()
    for root in roots:
        key = os.path.normpath(root)
        if key in seen:
            continue
        seen.add(key)
        out.append(root)
    return out


def processed_path(root: str | None = None) -> str:
    return os.path.join(root or inbox_path(), PROCESSED)


def failed_path(root: str | None = None) -> str:
    return os.path.join(root or inbox_path(), FAILED)


def ensure_inbox(root: str | None = None) -> str:
    """Create one inbox + processed/failed subfolders. Returns the root."""
    root = root or inbox_path()
    os.makedirs(root, exist_ok=True)
    os.makedirs(processed_path(root), exist_ok=True)
    os.makedirs(failed_path(root), exist_ok=True)
    # A tiny README so the empty folder in Files on the phone is not mysterious.
    readme = os.path.join(root, "README.txt")
    if not os.path.exists(readme):
        try:
            with open(readme, "w", encoding="utf-8") as fh:
                fh.write(
                    "Balance Inbox\n"
                    "=============\n\n"
                    "Drop receipt photos or PDFs here (or use the "
                    "\"Send to Balance\" Shortcut from the iPhone share sheet).\n"
                    "Balance moves each file into processed/ or failed/ after "
                    "it reads it. Do not put anything else in this folder.\n"
                )
        except OSError:
            pass
    return root


def ensure_inboxes() -> list[str]:
    """Create every watched inbox root that we can."""
    created = []
    for root in inbox_roots():
        try:
            ensure_inbox(root)
            created.append(root)
        except OSError as exc:
            log.warning("could not create Balance Inbox at %s: %s", root, exc)
    return created


def is_enabled(user_id: int | None = None) -> bool:
    uid = user_id if user_id is not None else current_user_id()
    with db_conn() as conn:
        row = conn.execute(
            "SELECT enabled FROM receipt_inbox_preferences WHERE user_id = %s",
            (uid,),
        ).fetchone()
    return bool(row and row["enabled"])


def set_enabled(enabled: bool, user_id: int | None = None) -> dict:
    uid = user_id if user_id is not None else current_user_id()
    flag = 1 if enabled else 0
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO receipt_inbox_preferences (user_id, enabled) "
            "VALUES (%s, %s) ON CONFLICT (user_id) DO UPDATE SET "
            "enabled = EXCLUDED.enabled",
            (uid, flag),
        )
    if enabled:
        ensure_inboxes()
    # Start/stop the watcher to match.
    if enabled:
        start_watcher()
    else:
        stop_watcher()
    return status(uid)


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash_path(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_skippable_name(name: str) -> bool:
    if name in (PROCESSED, FAILED, "README.txt"):
        return True
    if name.startswith(_SKIP_PREFIXES):
        return True
    lower = name.lower()
    return any(lower.endswith(suf) for suf in _SKIP_SUFFIXES)


def is_placeholder_or_partial(path: str) -> bool:
    """True for iCloud placeholders and files that are still being written."""
    name = os.path.basename(path)
    if _is_skippable_name(name):
        return True
    # iCloud's "not downloaded" marker is often ".<name>.icloud".
    if name.startswith(".") and name.endswith(".icloud"):
        return True
    try:
        size1 = os.path.getsize(path)
    except OSError:
        return True
    time.sleep(_SIZE_PROBE_GAP)
    try:
        size2 = os.path.getsize(path)
        mtime = os.path.getmtime(path)
    except OSError:
        return True
    if size1 != size2:
        return True
    if (time.time() - mtime) < _STABLE_SECONDS:
        return True
    return False


def _unique_dest(folder: str, filename: str) -> str:
    base, ext = os.path.splitext(filename)
    dest = os.path.join(folder, filename)
    n = 1
    while os.path.exists(dest):
        dest = os.path.join(folder, f"{base}-{n}{ext}")
        n += 1
    return dest


def _move(path: str, folder: str) -> str:
    os.makedirs(folder, exist_ok=True)
    dest = _unique_dest(folder, os.path.basename(path))
    if not os.path.exists(path):
        # Another scan (or the watcher) already moved it.
        return dest
    try:
        shutil.move(path, dest)
    except OSError:
        # Cross-device / iCloud fuss: copy then remove.
        if os.path.exists(path):
            shutil.copy2(path, dest)
            try:
                os.remove(path)
            except OSError:
                pass
    return dest


def _already_seen(conn, uid: int, digest: str):
    return conn.execute(
        "SELECT content_hash, receipt_id, status, error FROM receipt_inbox_seen "
        "WHERE user_id = %s AND content_hash = %s",
        (uid, digest),
    ).fetchone()


def _living_receipt_id(conn, uid: int, digest: str, receipt_id) -> int | None:
    """The receipt this hash still points at, if any.

    ``receipt_inbox_seen.receipt_id`` is SET NULL when the receipt is deleted,
    but the seen row stays ``imported``. A later share of the same bytes must
    not be treated as a duplicate of a receipt that is gone. A manual upload
    of the same file still counts: match on ``receipts.content_hash``.
    """
    if receipt_id is not None:
        row = conn.execute(
            "SELECT id FROM receipts WHERE id = %s AND user_id = %s",
            (receipt_id, uid),
        ).fetchone()
        if row:
            return int(row["id"])
    row = conn.execute(
        "SELECT id FROM receipts WHERE user_id = %s AND content_hash = %s "
        "ORDER BY id DESC LIMIT 1",
        (uid, digest),
    ).fetchone()
    return int(row["id"]) if row else None


def _record_seen(conn, uid: int, digest: str, filename: str,
                 status: str, receipt_id=None, error: str | None = None):
    conn.execute(
        "INSERT INTO receipt_inbox_seen "
        "(user_id, content_hash, source_filename, receipt_id, status, error, seen_at) "
        "VALUES (%s,%s,%s,%s,%s,%s, datetime('now')) "
        "ON CONFLICT (user_id, content_hash) DO UPDATE SET "
        "source_filename = EXCLUDED.source_filename, "
        "receipt_id = COALESCE(EXCLUDED.receipt_id, receipt_inbox_seen.receipt_id), "
        "status = EXCLUDED.status, "
        "error = EXCLUDED.error, "
        "seen_at = datetime('now')",
        (uid, digest, filename, receipt_id, status, error),
    )


def _failed_retry_version(conn, uid: int) -> str | None:
    row = conn.execute(
        "SELECT failed_retry_version FROM receipt_inbox_preferences "
        "WHERE user_id = %s",
        (uid,),
    ).fetchone()
    return (row["failed_retry_version"] if row else None) or None


def _set_failed_retry_version(conn, uid: int, version: str):
    # Preserve enabled if the row already exists; default off on first insert.
    conn.execute(
        "INSERT INTO receipt_inbox_preferences "
        "(user_id, enabled, failed_retry_version) VALUES (%s, 0, %s) "
        "ON CONFLICT (user_id) DO UPDATE SET "
        "failed_retry_version = EXCLUDED.failed_retry_version",
        (uid, version),
    )


def needs_failed_retry(user_id: int | None = None) -> bool:
    """True when this app version has not yet retried files left in failed/."""
    uid = user_id if user_id is not None else current_user_id()
    version = getattr(config, "APP_VERSION", "") or ""
    with db_conn() as conn:
        prior = _failed_retry_version(conn, uid)
    return bool(version) and prior != version


def mark_failed_retry_done(user_id: int | None = None):
    uid = user_id if user_id is not None else current_user_id()
    version = getattr(config, "APP_VERSION", "") or ""
    with db_conn() as conn:
        _set_failed_retry_version(conn, uid, version)


def ingest_inbox_file(path: str, *, user_id: int | None = None,
                      root: str | None = None,
                      allow_failed_retry: bool = True) -> dict:
    """Ingest one file from the inbox. Moves it to processed/ or failed/.

    Returns a result dict: ``{status, filename, receipt?, error?}``.

    A content hash previously recorded as ``failed`` is retried when
    ``allow_failed_retry`` is true (the default). A successful import still
    short-circuits while that receipt exists; after the receipt is deleted
    the same bytes are imported again.
    """
    uid = user_id if user_id is not None else current_user_id()
    root = root or inbox_path()
    filename = os.path.basename(path)
    result = {"filename": filename, "path": path}

    if is_placeholder_or_partial(path):
        result["status"] = "skipped"
        result["error"] = "placeholder_or_partial"
        return result

    if not receipt_ingest.safe_ext(filename):
        dest = _move(path, failed_path(root))
        result.update(status="failed", error="unsupported_type", moved_to=dest)
        with db_conn() as conn:
            # No hash of unsupported junk — still record a failed attempt by name.
            digest = content_hash_path(dest) if os.path.exists(dest) else content_hash(b"")
            _record_seen(conn, uid, digest, filename, "failed",
                         error="unsupported_type")
        return result

    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        result.update(status="skipped", error=f"read_error: {exc}")
        return result

    digest = content_hash(raw)
    with db_conn() as conn:
        prior = _already_seen(conn, uid, digest)
        if prior and prior["status"] in ("imported", "duplicate"):
            living_id = _living_receipt_id(
                conn, uid, digest, prior["receipt_id"]
            )
            if living_id is not None:
                dest = _move(path, processed_path(root))
                result.update(
                    status="duplicate",
                    content_hash=digest,
                    receipt_id=living_id,
                    moved_to=dest,
                )
                _record_seen(conn, uid, digest, filename, "duplicate",
                             receipt_id=living_id)
                return result
        if prior and prior["status"] == "failed" and not allow_failed_retry:
            dest = _move(path, failed_path(root))
            result.update(
                status="failed",
                content_hash=digest,
                error=prior.get("error") or "previously_failed",
                moved_to=dest,
            )
            return result

    try:
        data = receipt_ingest.ingest_receipt_bytes(
            raw, filename, prefer_ai=True, user_id=uid
        )
    except receipt_ingest.ReceiptIngestError as exc:
        dest = _move(path, failed_path(root))
        with db_conn() as conn:
            _record_seen(conn, uid, digest, filename, "failed", error=str(exc))
        result.update(
            status="failed", content_hash=digest, error=str(exc), moved_to=dest
        )
        return result
    except Exception as exc:
        dest = _move(path, failed_path(root))
        with db_conn() as conn:
            _record_seen(conn, uid, digest, filename, "failed", error=str(exc))
        result.update(
            status="failed", content_hash=digest, error=str(exc), moved_to=dest
        )
        return result

    dest = _move(path, processed_path(root))
    with db_conn() as conn:
        _record_seen(
            conn, uid, digest, filename, "imported",
            receipt_id=data.get("id"),
        )
    result.update(
        status="imported",
        content_hash=digest,
        receipt_id=data.get("id"),
        match_status=data.get("match_status"),
        receipt=data,
        moved_to=dest,
    )
    return result


def list_inbox_candidates(root: str | None = None) -> list[str]:
    root = root or inbox_path()
    if not os.path.isdir(root):
        return []
    out = []
    try:
        names = os.listdir(root)
    except OSError:
        return []
    for name in names:
        if _is_skippable_name(name):
            continue
        path = os.path.join(root, name)
        if not os.path.isfile(path):
            continue
        out.append(path)
    return sorted(out)


def list_failed_candidates(root: str | None = None) -> list[str]:
    """Receipt files currently sitting in failed/ (retry fodder)."""
    folder = failed_path(root)
    if not os.path.isdir(folder):
        return []
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    for name in names:
        if _is_skippable_name(name):
            continue
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        if not receipt_ingest.safe_ext(name):
            continue
        out.append(path)
    return sorted(out)


def scan_inbox(*, user_id: int | None = None, root: str | None = None,
               force: bool = False, retry_failed: bool | None = None) -> list[dict]:
    """Process every ready file in the watched inbox roots.

    No-op when opt-in is off (unless ``force`` — used by tests).

    ``retry_failed``: re-process files in ``failed/``. ``None`` means
    "retry when this app version has not done so yet" (so a Quartz fix in
    1.29.1 picks Julius's stuck PDFs back up without a click). Explicit
    ``True``/``False`` override that.
    """
    uid = user_id if user_id is not None else current_user_id()
    if not force and not is_enabled(uid):
        return []

    if root is not None:
        roots = [root]
    else:
        roots = inbox_roots()

    do_retry = needs_failed_retry(uid) if retry_failed is None else bool(retry_failed)

    results = []
    for one in roots:
        try:
            ensure_inbox(one)
        except OSError as exc:
            log.warning("inbox missing and could not be created: %s", exc)
            continue

        for path in list_inbox_candidates(one):
            try:
                results.append(ingest_inbox_file(path, user_id=uid, root=one))
            except Exception as exc:
                log.exception("inbox ingest crashed on %s: %s", path, exc)
                results.append({
                    "filename": os.path.basename(path),
                    "path": path,
                    "status": "failed",
                    "error": str(exc),
                })

        if do_retry:
            for path in list_failed_candidates(one):
                try:
                    results.append(
                        ingest_inbox_file(
                            path, user_id=uid, root=one, allow_failed_retry=True
                        )
                    )
                except Exception as exc:
                    log.exception("failed/ retry crashed on %s: %s", path, exc)
                    results.append({
                        "filename": os.path.basename(path),
                        "path": path,
                        "status": "failed",
                        "error": str(exc),
                    })

    if do_retry:
        mark_failed_retry_done(uid)
    return results


def retry_failed(*, user_id: int | None = None) -> list[dict]:
    """Force a pass over every watched failed/ folder."""
    return scan_inbox(user_id=user_id, force=True, retry_failed=True)


def recent_events(limit: int = 20, user_id: int | None = None) -> list[dict]:
    uid = user_id if user_id is not None else current_user_id()
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT content_hash, source_filename, receipt_id, status, error, seen_at "
            "FROM receipt_inbox_seen WHERE user_id = %s "
            "ORDER BY seen_at DESC, rowid DESC LIMIT %s",
            (uid, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def unlinked_receipt_count(user_id: int | None = None) -> int:
    """Receipts that still exist and are not linked to a transaction.

    This is what the Receipts sidebar badge shows. It is **not** scoped to
    inbox ``seen`` rows: a manual upload that needs a pick, and an inbox
    import that couldn't auto-link, both count. Deleting a receipt drops it
    immediately because the row is gone — the old query joined
    ``receipt_inbox_seen``, which left orphan ``imported`` rows whose
    ``receipt_id`` was SET NULL and made the badge look stuck when the client
    also forgot to refresh.
    """
    uid = user_id if user_id is not None else current_user_id()
    with db_conn() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS n FROM receipts
            WHERE user_id = %s
              AND match_status IN ('ambiguous', 'unmatched')
            """,
            (uid,),
        ).fetchone()
    return int(row["n"] or 0)


def attention_counts(user_id: int | None = None) -> dict:
    """Unlinked receipts (badge), recent inbox imports, and failed inbox rows."""
    uid = user_id if user_id is not None else current_user_id()
    with db_conn() as conn:
        from services.receipt_match import release_dangling_links
        release_dangling_links(conn, uid)
    needs = unlinked_receipt_count(uid)
    with db_conn() as conn:
        recent = conn.execute(
            """
            SELECT COUNT(*) AS n FROM receipt_inbox_seen
            WHERE user_id = %s AND status = 'imported'
              AND seen_at >= datetime('now', '-24 hours')
            """,
            (uid,),
        ).fetchone()["n"]
        failed = conn.execute(
            """
            SELECT COUNT(*) AS n FROM receipt_inbox_seen
            WHERE user_id = %s AND status = 'failed'
            """,
            (uid,),
        ).fetchone()["n"]
    return {
        "needs_choice": needs,
        "imported_today": int(recent or 0),
        "failed_count": int(failed or 0),
    }


def status(user_id: int | None = None) -> dict:
    uid = user_id if user_id is not None else current_user_id()
    roots = inbox_roots()
    primary = inbox_path()
    exists = any(os.path.isdir(r) for r in roots)
    pending = 0
    failed_files = 0
    for root in roots:
        if os.path.isdir(root):
            pending += len(list_inbox_candidates(root))
            failed_files += len(list_failed_candidates(root))
    counts = attention_counts(uid)
    return {
        "enabled": is_enabled(uid),
        "inbox_path": primary,
        "inbox_paths": roots,
        "shortcuts_inbox_path": (
            None if os.environ.get("BALANCE_INBOX_DIR", "").strip()
            else shortcuts_documents_inbox_path()
        ),
        "inbox_exists": exists,
        "watching": _watcher.is_running(),
        "pending_files": pending,
        "failed_files": failed_files,
        "needs_choice": counts["needs_choice"],
        "imported_today": counts["imported_today"],
        "failed_count": counts["failed_count"],
        "needs_failed_retry": needs_failed_retry(uid) or failed_files > 0,
        "events": recent_events(10, uid),
        "shortcut_filename": "Send to Balance.shortcut",
    }


# ── Watcher (polling; no FSEvents dependency) ────────────────────────

class _InboxWatcher:
    def __init__(self):
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        with self._lock:
            if self.is_running():
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop, name="receipt-inbox", daemon=True
            )
            self._thread.start()

    def stop(self):
        with self._lock:
            self._stop.set()
            thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=2.0)
        with self._lock:
            if self._thread is thread:
                self._thread = None

    def _loop(self):
        interval = float(getattr(config, "BALANCE_INBOX_POLL_SECONDS", 2.0) or 2.0)
        # First pass right away (covers "files waiting since last quit" and
        # failed/ retries after an app update).
        while not self._stop.is_set():
            try:
                if is_enabled():
                    scan_inbox()
                else:
                    break
            except Exception:
                log.exception("receipt inbox scan failed")
            self._stop.wait(interval)


_watcher = _InboxWatcher()


def start_watcher():
    if is_enabled():
        ensure_inboxes()
        _watcher.start()


def stop_watcher():
    _watcher.stop()


def ingest_open_files(paths: list[str]) -> list[dict]:
    """Copy Open-with / AirDrop files into the inbox and ingest them.

    Works even when the opt-in is off — dropping a file on Balance.app is an
    explicit action, not background watching. Files still land in the primary
    inbox folder so the audit trail stays in one place.
    """
    root = ensure_inbox()
    results = []
    for src in paths:
        if not src or not os.path.isfile(src):
            continue
        name = os.path.basename(src)
        if not receipt_ingest.safe_ext(name):
            results.append({
                "filename": name, "status": "failed",
                "error": "unsupported_type",
            })
            continue
        dest = _unique_dest(root, name)
        try:
            shutil.copy2(src, dest)
            # Explicit drops are complete files — don't wait out the iCloud
            # stability window the watcher uses for half-synced placeholders.
            past = time.time() - (_STABLE_SECONDS + 1.0)
            os.utime(dest, (past, past))
        except OSError as exc:
            results.append({
                "filename": name, "status": "failed",
                "error": f"copy_failed: {exc}",
            })
            continue
        results.append(ingest_inbox_file(dest, root=root))
    return results
