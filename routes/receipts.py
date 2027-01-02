"""Receipts: upload, OCR, parse, match to transactions, line-item search.

Also the iCloud Drive inbox (opt-in): preferences, status, forced scan, and
Open-with / AirDrop ingest of images and PDFs.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

from flask import Blueprint, jsonify, request, send_file

from core import bump_data_version, current_user_id
from data.schema import db_conn
from services import (
    receipt_inbox,
    receipt_ingest,
    receipt_match,
    receipt_ocr,
    receipt_parse,
    receipt_shortcut,
    receipt_store,
)

bp = Blueprint("receipts", __name__)

# Thin aliases so the rest of this module (and older call sites) keep working.
_serialize_receipt = receipt_ingest.serialize_receipt
_item_rows = receipt_ingest.item_rows


@bp.route("/api/receipts", methods=["GET"])
def list_receipts():
    uid = current_user_id()
    with db_conn() as conn:
        receipt_match.release_dangling_links(conn, uid)
        receipt_ingest.repair_macroman_receipts(conn, uid)
        rows = conn.execute(
            "SELECT * FROM receipts WHERE user_id = %s "
            "ORDER BY COALESCE(receipt_date, created_at) DESC, id DESC",
            (uid,),
        ).fetchall()
        return jsonify([_serialize_receipt(conn, r) for r in rows])


@bp.route("/api/receipts/attention")
def receipts_attention():
    """Sidebar badge fodder: how many existing receipts still need a link.

    Independent of the iPhone inbox opt-in — delete / link / unlink / import
    all change this number, and the UI refreshes it after each of those.
    """
    counts = receipt_inbox.attention_counts()
    return jsonify({
        "needs_choice": counts["needs_choice"],
        "imported_today": counts["imported_today"],
        "failed_count": counts["failed_count"],
    })


@bp.route("/api/receipts/<int:rid>", methods=["GET"])
def get_receipt(rid):
    uid = current_user_id()
    with db_conn() as conn:
        receipt_match.release_dangling_links(conn, uid)
        receipt_ingest.repair_macroman_receipts(conn, uid)
        row = conn.execute(
            "SELECT * FROM receipts WHERE id = %s AND user_id = %s",
            (rid, uid),
        ).fetchone()
        if not row:
            return jsonify({"error": "Not found"}), 404
        data = _serialize_receipt(conn, row)
        data["ocr_text"] = row["ocr_text"]
        if row["match_status"] in ("unmatched", "ambiguous") and row["total"]:
            match = receipt_match.match_receipt(
                conn, uid, row["receipt_date"], row["total"]
            )
            data["candidates"] = match["candidates"]
        else:
            data["candidates"] = []
        return jsonify(data)


@bp.route("/api/receipts/ocr-status")
def ocr_status():
    import platform
    engines = receipt_ocr.describe_engines()
    try:
        active = receipt_ocr.resolve_engine()
    except receipt_ocr.OcrUnavailable:
        active = None
    return jsonify({
        "vision_available": receipt_ocr.vision_available(),
        "platform": platform.system(),
        "engine": active,
        "engines": engines,
    })


@bp.route("/api/receipts/upload", methods=["POST"])
def upload_receipt():
    """Upload one receipt photo/PDF/CSV. Parses and attempts an auto-match."""
    if request.is_json:
        body = request.get_json(silent=True) or {}
        prefer_ai = body.get("prefer_ai", True) is not False
        try:
            data = receipt_ingest.ingest_receipt_text(
                body.get("text") or "",
                filename=body.get("filename") or "pasted.txt",
                prefer_ai=prefer_ai,
            )
        except receipt_ingest.ReceiptIngestError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(data), 201

    prefer_ai = request.form.get("prefer_ai", "1") != "0"
    f = request.files.get("file")
    if f is None or not f.filename:
        return jsonify({"error": "Choose a receipt file"}), 400
    raw = f.read()
    try:
        data = receipt_ingest.ingest_receipt_bytes(
            raw, f.filename, prefer_ai=prefer_ai
        )
    except receipt_ingest.ReceiptIngestError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify(data), 201


@bp.route("/api/receipts/<int:rid>", methods=["PUT"])
def update_receipt(rid):
    """Edit merchant/date/total/items after a bad parse."""
    uid = current_user_id()
    body = request.get_json(silent=True) or {}
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM receipts WHERE id = %s AND user_id = %s",
            (rid, uid),
        ).fetchone()
        if not row:
            return jsonify({"error": "Not found"}), 404

        merchant = body.get("merchant", row["merchant"])
        receipt_date = body.get("receipt_date", row["receipt_date"])
        total = body.get("total", row["total"])
        if total is not None:
            total = receipt_parse.parse_money(total)

        conn.execute(
            "UPDATE receipts SET merchant = %s, receipt_date = %s, total = %s, "
            "updated_at = datetime('now') WHERE id = %s",
            (merchant, receipt_date, total, rid),
        )
        if "items" in body:
            conn.execute(
                "DELETE FROM receipt_items WHERE receipt_id = %s", (rid,)
            )
            for item in _item_rows(body.get("items")):
                conn.execute(
                    "INSERT INTO receipt_items "
                    "(receipt_id, name, quantity, unit_price, total_price, sort_order) "
                    "VALUES (%s,%s,%s,%s,%s,%s)",
                    (rid, item["name"], item["quantity"], item["unit_price"],
                     item["total_price"], item["sort_order"]),
                )

        if row["transaction_id"] is None:
            match = receipt_match.match_receipt(conn, uid, receipt_date, total)
            conn.execute(
                "UPDATE receipts SET transaction_id = %s, match_status = %s "
                "WHERE id = %s",
                (match["transaction_id"], match["match_status"], rid),
            )
        bump_data_version()
        row = conn.execute(
            "SELECT * FROM receipts WHERE id = %s", (rid,)
        ).fetchone()
        return jsonify(_serialize_receipt(conn, row))


@bp.route("/api/receipts/<int:rid>", methods=["DELETE"])
def delete_receipt(rid):
    uid = current_user_id()
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM receipts WHERE id = %s AND user_id = %s",
            (rid, uid),
        ).fetchone()
        if not row:
            return jsonify({"error": "Not found"}), 404
        path = row["source_path"]
        # Drop the blob only when no other receipt still points at it
        # (content-addressed originals are shared across duplicate uploads).
        receipt_store.unlink_if_unreferenced(
            conn, path, exclude_receipt_id=rid
        )
        conn.execute("DELETE FROM receipts WHERE id = %s", (rid,))
        bump_data_version()
    return jsonify({"ok": True})


@bp.route("/api/receipts/<int:rid>/link", methods=["POST"])
def link_receipt(rid):
    """Manually link (or clear) a transaction. Body: {transaction_id: int|null}."""
    uid = current_user_id()
    body = request.get_json(silent=True) or {}
    if "transaction_id" not in body:
        return jsonify({"error": "transaction_id required (number or null)"}), 400
    tx_id = body.get("transaction_id")
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM receipts WHERE id = %s AND user_id = %s",
            (rid, uid),
        ).fetchone()
        if not row:
            return jsonify({"error": "Not found"}), 404
        if tx_id is None:
            conn.execute(
                "UPDATE receipts SET transaction_id = NULL, match_status = 'unmatched', "
                "updated_at = datetime('now') WHERE id = %s",
                (rid,),
            )
        else:
            tx = conn.execute(
                "SELECT id FROM transactions WHERE id = %s AND user_id = %s",
                (tx_id, uid),
            ).fetchone()
            if not tx:
                return jsonify({"error": "Transaction not found"}), 404
            conn.execute(
                "UPDATE receipts SET transaction_id = %s, match_status = 'manual', "
                "updated_at = datetime('now') WHERE id = %s",
                (tx_id, rid),
            )
        bump_data_version()
        row = conn.execute(
            "SELECT * FROM receipts WHERE id = %s", (rid,)
        ).fetchone()
        return jsonify(_serialize_receipt(conn, row))


@bp.route("/api/receipts/<int:rid>/file")
def receipt_file(rid):
    """Serve the stored original. ``?download=1`` forces a Save As attachment."""
    uid = current_user_id()
    with db_conn() as conn:
        row = conn.execute(
            "SELECT source_path, source_filename FROM receipts "
            "WHERE id = %s AND user_id = %s",
            (rid, uid),
        ).fetchone()
    if not row or not row["source_path"]:
        return jsonify({"error": "No file"}), 404
    full = receipt_store.absolute_path(row["source_path"])
    if not full or not os.path.isfile(full):
        return jsonify({"error": "File missing"}), 404
    as_attachment = request.args.get("download") in ("1", "true", "yes")
    return send_file(
        full,
        download_name=row["source_filename"] or os.path.basename(full),
        as_attachment=as_attachment,
    )


@bp.route("/api/receipts/<int:rid>/reveal", methods=["POST"])
def reveal_receipt_original(rid):
    """Reveal the stored original in Finder (macOS ``open -R``)."""
    uid = current_user_id()
    with db_conn() as conn:
        row = conn.execute(
            "SELECT source_path FROM receipts WHERE id = %s AND user_id = %s",
            (rid, uid),
        ).fetchone()
    if not row or not row["source_path"]:
        return jsonify({"error": "Original not saved"}), 404
    full = receipt_store.absolute_path(row["source_path"])
    if not full or not os.path.isfile(full):
        return jsonify({"error": "Original not saved"}), 404
    if sys.platform == "darwin":
        try:
            subprocess.Popen(["open", "-R", full])  # noqa: S603
        except OSError as exc:
            return jsonify({"error": str(exc)}), 500
    return jsonify({"ok": True, "path": full})


@bp.route("/api/receipts/storage")
def receipt_storage():
    """Where originals live and how much space they use — Settings."""
    stats = receipt_store.storage_stats()
    return jsonify(stats)


@bp.route("/api/transactions/<int:tid>/receipt")
def transaction_receipt(tid):
    """The receipt linked to a transaction, if any — for the detail view."""
    uid = current_user_id()
    with db_conn() as conn:
        tx = conn.execute(
            "SELECT id FROM transactions WHERE id = %s AND user_id = %s",
            (tid, uid),
        ).fetchone()
        if not tx:
            return jsonify({"error": "Not found"}), 404
        row = conn.execute(
            "SELECT * FROM receipts WHERE user_id = %s AND transaction_id = %s "
            "ORDER BY id DESC LIMIT 1",
            (uid, tid),
        ).fetchone()
        if not row:
            return jsonify({"receipt": None})
        return jsonify({"receipt": _serialize_receipt(conn, row)})


# ── iPhone inbox (iCloud Drive) ───────────────────────────────────────

@bp.route("/api/receipts/inbox", methods=["GET", "PUT"])
def receipt_inbox_api():
    """Opt-in status (GET) or toggle + optional shortcut URL (PUT)."""
    if request.method == "PUT":
        body = request.get_json(silent=True) or {}
        if "enabled" in body:
            receipt_inbox.set_enabled(bool(body.get("enabled")))
        if "shortcut_url" in body:
            url = (body.get("shortcut_url") or "").strip()
            if url and not (
                url.startswith("https://www.icloud.com/shortcuts/")
                or url.startswith("https://icloud.com/shortcuts/")
            ):
                return jsonify({
                    "error": "Paste an iCloud Shortcuts link "
                             "(https://www.icloud.com/shortcuts/…)"
                }), 400
            uid = current_user_id()
            with db_conn() as conn:
                conn.execute(
                    "INSERT INTO receipt_inbox_preferences "
                    "(user_id, enabled, shortcut_url) VALUES (%s, %s, %s) "
                    "ON CONFLICT (user_id) DO UPDATE SET "
                    "shortcut_url = EXCLUDED.shortcut_url",
                    (uid, 1 if receipt_inbox.is_enabled(uid) else 0, url or None),
                )
        data = receipt_inbox.status()
        data["shortcut_url"] = _shortcut_url()
        return jsonify(data)

    data = receipt_inbox.status()
    data["shortcut_url"] = _shortcut_url()
    return jsonify(data)


def _shortcut_url():
    with db_conn() as conn:
        row = conn.execute(
            "SELECT shortcut_url FROM receipt_inbox_preferences WHERE user_id = %s",
            (current_user_id(),),
        ).fetchone()
    return (row["shortcut_url"] if row else None) or None


@bp.route("/api/receipts/inbox/scan", methods=["POST"])
def receipt_inbox_scan():
    """Scan the inbox now. No-op when the opt-in is off.

    Also retries ``failed/`` when this app version has not yet done so (so a
    PDF-parser fix after an update picks stuck receipts back up).
    """
    if not receipt_inbox.is_enabled():
        return jsonify({
            "ok": True,
            "enabled": False,
            "results": [],
            "message": "Receive receipts from iPhone is off.",
        })
    results = receipt_inbox.scan_inbox()
    data = receipt_inbox.status()
    data["shortcut_url"] = _shortcut_url()
    data["results"] = results
    return jsonify(data)


@bp.route("/api/receipts/inbox/retry-failed", methods=["POST"])
def receipt_inbox_retry_failed():
    """Re-process every file sitting in watched ``failed/`` folders."""
    if not receipt_inbox.is_enabled():
        return jsonify({
            "ok": True,
            "enabled": False,
            "results": [],
            "message": "Receive receipts from iPhone is off.",
        })
    results = receipt_inbox.retry_failed()
    data = receipt_inbox.status()
    data["shortcut_url"] = _shortcut_url()
    data["results"] = results
    return jsonify(data)


@bp.route("/api/receipts/inbox/reveal", methods=["POST"])
def receipt_inbox_reveal():
    """Open watched Balance Inbox folder(s) in Finder (macOS).

    Prefer the Shortcuts Documents inbox when present — that is where the
    bundled Save File action actually writes — and also open CloudDocs.
    """
    try:
        roots = receipt_inbox.ensure_inboxes() or [receipt_inbox.ensure_inbox()]
    except OSError as exc:
        return jsonify({"error": f"Could not create inbox: {exc}"}), 500
    if sys.platform == "darwin":
        # Shortcuts path first so Julius lands on the folder shares actually use.
        ordered = sorted(
            roots,
            key=lambda p: (0 if "iCloud~is~workflow~my~workflows" in p else 1, p),
        )
        try:
            subprocess.Popen(["open", *ordered])  # noqa: S603
        except OSError as exc:
            return jsonify({"error": str(exc)}), 500
    return jsonify({
        "ok": True,
        "inbox_path": roots[0],
        "inbox_paths": roots,
    })


@bp.route("/api/receipts/inbox/shortcut")
def receipt_inbox_shortcut_file():
    """Serve the unsigned Send to Balance.shortcut (manual / fallback path)."""
    path = receipt_shortcut.unsigned_recipe_path()
    if not path or not os.path.isfile(path):
        return jsonify({
            "error": "Shortcut file is not in this build. "
                     "Follow the in-app guide to build it by hand."
        }), 404
    return send_file(
        path,
        as_attachment=True,
        download_name="Send to Balance.shortcut",
        mimetype="application/x-shortcut",
    )


@bp.route("/api/receipts/inbox/setup-shortcut", methods=["POST"])
def receipt_inbox_setup_shortcut():
    """Sign the bundled recipe with the local shortcuts CLI and open it.

    Happy path on Julius's Mac: one click → Shortcuts Add Shortcut sheet →
    iCloud sync to the phone. Failure codes expand the manual steps in the UI.
    """
    result = receipt_shortcut.sign_and_open()
    if not result.get("ok"):
        # 422: client-actionable setup problem, not a server bug.
        status = 503 if result.get("error") == "macos_only" else 422
        return jsonify(result), status
    return jsonify(result)


@bp.route("/api/receipts/items")
def search_items():
    """Line items matching a free-text query — Balance AI tool endpoint.

    Matching is by item name (case-insensitive substring). The ``q`` value may
    be a single word or several synonyms separated by ``|`` / commas; the AI
    tool expands food groups (pasta → spaghetti, penne, barilla…) before it
    calls this, so the endpoint itself stays a plain filter.
    """
    uid = current_user_id()
    q = (request.args.get("q") or "").strip()
    date_from = request.args.get("date_from")
    date_to = request.args.get("date_to")
    month = request.args.get("month")
    months = request.args.get("months")
    limit = min(int(request.args.get("limit") or 50), 100)

    terms = []
    if q:
        for part in re.split(r"[|,]", q):
            part = part.strip()
            if part:
                terms.append(part)

    conditions = ["r.user_id = %s"]
    params = [uid]
    if terms:
        term_sql = " OR ".join(["i.name ILIKE %s"] * len(terms))
        conditions.append(f"({term_sql})")
        params.extend(f"%{t}%" for t in terms)
    if month:
        conditions.append("substr(COALESCE(r.receipt_date, t.date), 1, 7) = %s")
        params.append(month)
    if months:
        ml = [m.strip() for m in months.split(",") if m.strip()]
        if ml:
            conditions.append(
                f"substr(COALESCE(r.receipt_date, t.date), 1, 7) "
                f"IN ({','.join(['%s'] * len(ml))})"
            )
            params.extend(ml)
    if date_from:
        conditions.append("COALESCE(r.receipt_date, t.date) >= %s")
        params.append(date_from)
    if date_to:
        conditions.append("COALESCE(r.receipt_date, t.date) <= %s")
        params.append(date_to)

    where = " AND ".join(conditions)
    with db_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT i.id, i.name, i.quantity, i.unit_price, i.total_price,
                   r.id AS receipt_id, r.merchant, r.receipt_date,
                   r.transaction_id, t.store AS transaction_store,
                   t.amount AS tx_amount, t.original_amount AS tx_original_amount
            FROM receipt_items i
            JOIN receipts r ON r.id = i.receipt_id
            LEFT JOIN transactions t ON t.id = r.transaction_id
            WHERE {where}
            ORDER BY COALESCE(r.receipt_date, r.created_at) DESC, i.sort_order
            LIMIT %s
            """,
            (*params, limit),
        ).fetchall()

    items = []
    sum_total = 0.0
    any_share = False
    for r in rows:
        it = dict(r)
        share = 1.0
        note = None
        orig = it.pop("tx_original_amount", None)
        amt = it.pop("tx_amount", None)
        if orig is not None and amt is not None and float(orig) > 0:
            share = float(amt) / float(orig)
            if abs(share - 1.0) > 0.01:
                any_share = True
                note = ("your share (½)" if abs(share - 0.5) < 0.02
                        else f"your share ({share:.0%})")
                it["total_price"] = round(float(it["total_price"]) * share, 2)
                if it.get("unit_price") is not None:
                    it["unit_price"] = round(float(it["unit_price"]) * share, 2)
        it["share_of_receipt"] = share
        it["share_note"] = note
        sum_total += float(it["total_price"] or 0)
        items.append(it)

    return jsonify({
        "q": q,
        "terms": terms,
        "count": len(items),
        "total": round(sum_total, 2),
        "total_eur": _eur(sum_total),
        "counted_at_share": any_share,
        "share_note": (
            "Line items on split transactions are counted at your share."
            if any_share else None
        ),
        "items": [
            {
                **it,
                "total_price_eur": _eur(it["total_price"]),
            }
            for it in items
        ],
    })


def _eur(amount):
    try:
        whole = round(float(amount))
    except (TypeError, ValueError):
        return None
    return f"{whole:,}".replace(",", "\u00a0") + "\u00a0€"
