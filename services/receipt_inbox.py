"""iCloud Drive inbox for receipts sent from an iPhone.

Opt-in. When enabled, Balance watches ``Balance Inbox`` in iCloud Drive
(default ``~/Library/Mobile Documents/com~apple~CloudDocs/Balance Inbox``),
ingests each new photo/PDF through the same pipeline as the Receipts page,
and moves the file to ``processed/`` or ``failed/``.

Idempotency is by content hash: the same bytes are never imported twice,
even if the phone sends them again under a new name.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import threading
import time
from datetime import datetime, timezone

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
    return os.path.join(
        os.path.expanduser("~"),
        "Library",
        "Mobile Documents",
        "com~apple~CloudDocs",
        INBOX_FOLDER_NAME,
    )


def inbox_path() -> str:
    # config.BALANCE_INBOX_DIR already honours BALANCE_INBOX_DIR from the env
    # (and conftest can point it at a throwaway folder before import).
    configured = getattr(config, "BALANCE_INBOX_DIR", None)
    if configured:
        return configured
    return default_inbox_path()


def processed_path(root: str | None = None) -> str:
    return os.path.join(root or inbox_path(), PROCESSED)


def failed_path(root: str | None = None) -> str:
    return os.path.join(root or inbox_path(), FAILED)


def ensure_inbox(root: str | None = None) -> str:
    """Create the inbox + processed/failed subfolders. Returns the root."""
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
        try:
            ensure_inbox()
        except OSError as exc:
            log.warning("could not create Balance Inbox: %s", exc)
    # Start/stop the watcher to match.
    if enabled:
        start_watcher()
    else:
        stop_watcher()
    return status(user_id=uid)


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash_path(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _is_skippable_name(name: str) -> bool:
    if name in ("README.txt", PROCESSED, FAILED):
        return True
    lower = name.lower()
    if any(lower.startswith(p) for p in _SKIP_PREFIXES):
        return True
    if any(lower.endswith(s) for s in _SKIP_SUFFIXES):
        return True
    # iCloud's "not downloaded" marker is often ".<name>.icloud".
    if ".icloud" in lower:
        return True
    return False


def is_placeholder_or_partial(path: str) -> bool:
    """True for iCloud placeholders and files that are still being written."""
    name = os.path.basename(path)
    if _is_skippable_name(name):
        return True
    if not os.path.isfile(path):
        return True
    try:
        size1 = os.path.getsize(path)
    except OSError:
        return True
    if size1 <= 0:
        return True
    time.sleep(_SIZE_PROBE_GAP)
    try:
        size2 = os.path.getsize(path)
        mtime = os.path.getmtime(path)
    except OSError:
        return True
    if size1 != size2:
        return True
    # Still being written if touched within the stable window.
    if (time.time() - mtime) < _STABLE_SECONDS and size1 == size2:
        # Size held across the probe — give one more beat for slow writers.
        time.sleep(_SIZE_PROBE_GAP)
        try:
            if os.path.getsize(path) != size2:
                return True
        except OSError:
            return True
    return False


def _unique_dest(folder: str, filename: str) -> str:
    base, ext = os.path.splitext(filename)
    dest = os.path.join(folder, filename)
    if not os.path.exists(dest):
        return dest
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return os.path.join(folder, f"{base}-{stamp}{ext}")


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
        "SELECT content_hash, receipt_id, status FROM receipt_inbox_seen "
        "WHERE user_id = %s AND content_hash = %s",
        (uid, digest),
    ).fetchone()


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


def ingest_inbox_file(path: str, *, user_id: int | None = None,
                      root: str | None = None) -> dict:
    """Ingest one file from the inbox. Moves it to processed/ or failed/.

    Returns a result dict: ``{status, filename, receipt?, error?}``.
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
        if prior:
            dest = _move(path, processed_path(root))
            result.update(
                status="duplicate",
                content_hash=digest,
                receipt_id=prior["receipt_id"],
                moved_to=dest,
            )
            _record_seen(conn, uid, digest, filename, "duplicate",
                         receipt_id=prior["receipt_id"])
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


def scan_inbox(*, user_id: int | None = None, root: str | None = None,
               force: bool = False) -> list[dict]:
    """Process every ready file in the inbox. No-op when opt-in is off
    (unless ``force`` — used by tests)."""
    uid = user_id if user_id is not None else current_user_id()
    if not force and not is_enabled(uid):
        return []
    root = root or inbox_path()
    try:
        ensure_inbox(root)
    except OSError as exc:
        log.warning("inbox missing and could not be created: %s", exc)
        return []

    results = []
    for path in list_inbox_candidates(root):
        try:
            results.append(ingest_inbox_file(path, user_id=uid, root=root))
        except Exception as exc:
            log.exception("inbox ingest crashed on %s: %s", path, exc)
            results.append({
                "filename": os.path.basename(path),
                "path": path,
                "status": "failed",
                "error": str(exc),
            })
    return results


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


def attention_counts(user_id: int | None = None) -> dict:
    """How many inbox-imported receipts still need a choice, plus recent imports."""
    uid = user_id if user_id is not None else current_user_id()
    with db_conn() as conn:
        needs = conn.execute(
            """
            SELECT COUNT(*) AS n FROM receipts r
            JOIN receipt_inbox_seen s ON s.receipt_id = r.id AND s.user_id = r.user_id
            WHERE r.user_id = %s AND r.match_status IN ('ambiguous', 'unmatched')
              AND s.status = 'imported'
            """,
            (uid,),
        ).fetchone()["n"]
        recent = conn.execute(
            """
            SELECT COUNT(*) AS n FROM receipt_inbox_seen
            WHERE user_id = %s AND status = 'imported'
              AND seen_at >= datetime('now', '-24 hours')
            """,
            (uid,),
        ).fetchone()["n"]
    return {
        "needs_choice": int(needs or 0),
        "imported_today": int(recent or 0),
    }


def status(user_id: int | None = None) -> dict:
    uid = user_id if user_id is not None else current_user_id()
    root = inbox_path()
    exists = os.path.isdir(root)
    counts = attention_counts(uid)
    return {
        "enabled": is_enabled(uid),
        "inbox_path": root,
        "inbox_exists": exists,
        "watching": _watcher.is_running(),
        "pending_files": len(list_inbox_candidates(root)) if exists else 0,
        "needs_choice": counts["needs_choice"],
        "imported_today": counts["imported_today"],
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
        # First pass right away (covers "files waiting since last quit").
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
        try:
            ensure_inbox()
        except OSError as exc:
            log.warning("inbox ensure failed at watcher start: %s", exc)
        _watcher.start()


def stop_watcher():
    _watcher.stop()


def ingest_open_files(paths: list[str]) -> list[dict]:
    """Copy Open-with / AirDrop files into the inbox and ingest them.

    Works even when the opt-in is off — dropping a file on Balance.app is an
    explicit action, not background watching. Files still land in the inbox
    folders so the audit trail stays in one place.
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
        except OSError as exc:
            results.append({
                "filename": name, "status": "failed",
                "error": f"copy_failed: {exc}",
            })
            continue
        results.append(ingest_inbox_file(dest, root=root))
    return results
