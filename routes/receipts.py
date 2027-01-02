"""Receipts: upload, OCR, parse, match to transactions, line-item search."""

from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request, send_file

import config
from core import bump_data_version, current_user_id
from data.schema import db_conn
from services import receipt_match, receipt_ocr, receipt_parse

bp = Blueprint("receipts", __name__)

_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".gif"}
_PDF_EXT = {".pdf"}
_CSV_EXT = {".csv", ".txt"}


def _receipts_dir():
    path = config.RECEIPTS_DIR
    os.makedirs(path, exist_ok=True)
    return path


def _safe_ext(filename: str) -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    if ext in _IMAGE_EXT | _PDF_EXT | _CSV_EXT:
        return ext
    return ""


def _store_file(data: bytes, filename: str) -> tuple[str, str]:
    """Write bytes under RECEIPTS_DIR; return (relative_name, source_type)."""
    ext = _safe_ext(filename) or ".bin"
    if ext in _IMAGE_EXT:
        source_type = "image"
    elif ext in _PDF_EXT:
        source_type = "pdf"
    else:
        source_type = "csv"
    name = f"{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}{ext}"
    path = os.path.join(_receipts_dir(), name)
    with open(path, "wb") as fh:
        fh.write(data)
    return name, source_type


def _item_rows(parsed_items):
    rows = []
    for i, item in enumerate(parsed_items or []):
        total = receipt_parse.parse_money(item.get("total_price"))
        if total is None:
            continue
        name = (item.get("name") or "").strip()
        if not name:
            continue
        rows.append({
            "name": name[:120],
            "quantity": receipt_parse.parse_money(item.get("quantity")),
            "unit_price": receipt_parse.parse_money(item.get("unit_price")),
            "total_price": total,
            "sort_order": i,
        })
    return rows


def _serialize_receipt(conn, row):
    items = conn.execute(
        "SELECT id, name, quantity, unit_price, total_price, sort_order "
        "FROM receipt_items WHERE receipt_id = %s ORDER BY sort_order, id",
        (row["id"],),
    ).fetchall()
    tx = None
    if row["transaction_id"]:
        tx = conn.execute(
            "SELECT t.id, t.date, t.store, t.amount, c.name AS category "
            "FROM transactions t JOIN categories c ON c.id = t.category_id "
            "WHERE t.id = %s",
            (row["transaction_id"],),
        ).fetchone()
    return {
        "id": row["id"],
        "merchant": row["merchant"],
        "receipt_date": row["receipt_date"],
        "total": row["total"],
        "currency": row["currency"],
        "source_filename": row["source_filename"],
        "source_type": row["source_type"],
        "has_file": bool(row["source_path"]),
        "transaction_id": row["transaction_id"],
        "match_status": row["match_status"],
        "created_at": row["created_at"],
        "items": [dict(i) for i in items],
        "transaction": dict(tx) if tx else None,
    }


def _insert_receipt(conn, uid, *, merchant, receipt_date, total, currency,
                    ocr_text, source_filename, source_path, source_type,
                    items, transaction_id, match_status):
    row = conn.execute(
        """
        INSERT INTO receipts (
            user_id, merchant, receipt_date, total, currency, ocr_text,
            source_filename, source_path, source_type, transaction_id, match_status
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        RETURNING id
        """,
        (uid, merchant, receipt_date, total, currency or "EUR", ocr_text,
         source_filename, source_path, source_type, transaction_id, match_status),
    ).fetchone()
    rid = row["id"]
    for item in items:
        conn.execute(
            "INSERT INTO receipt_items "
            "(receipt_id, name, quantity, unit_price, total_price, sort_order) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (rid, item["name"], item["quantity"], item["unit_price"],
             item["total_price"], item["sort_order"]),
        )
    return rid


@bp.route("/api/receipts", methods=["GET"])
def list_receipts():
    uid = current_user_id()
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM receipts WHERE user_id = %s "
            "ORDER BY COALESCE(receipt_date, created_at) DESC, id DESC",
            (uid,),
        ).fetchall()
        return jsonify([_serialize_receipt(conn, r) for r in rows])


@bp.route("/api/receipts/<int:rid>", methods=["GET"])
def get_receipt(rid):
    uid = current_user_id()
    with db_conn() as conn:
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
    uid = current_user_id()

    # Text-only path (eval / paste / no Vision).
    if request.is_json:
        body = request.get_json(silent=True) or {}
        prefer_ai = body.get("prefer_ai", True) is not False
        text = (body.get("text") or "").strip()
        if not text:
            return jsonify({"error": "No receipt text"}), 400
        parsed = receipt_parse.parse_receipt_text(text, prefer_ai=prefer_ai)
        items = _item_rows(parsed.get("items"))
        with db_conn() as conn:
            match = receipt_match.match_receipt(
                conn, uid, parsed.get("receipt_date"), parsed.get("total")
            )
            rid = _insert_receipt(
                conn, uid,
                merchant=parsed.get("merchant"),
                receipt_date=parsed.get("receipt_date"),
                total=parsed.get("total"),
                currency=parsed.get("currency") or "EUR",
                ocr_text=text,
                source_filename=body.get("filename") or "pasted.txt",
                source_path=None,
                source_type="text",
                items=items,
                transaction_id=match["transaction_id"],
                match_status=match["match_status"],
            )
            bump_data_version()
            row = conn.execute(
                "SELECT * FROM receipts WHERE id = %s", (rid,)
            ).fetchone()
            data = _serialize_receipt(conn, row)
            data["parser"] = parsed.get("parser")
            data["candidates"] = match["candidates"]
            data["ocr_text"] = text
            return jsonify(data), 201

    prefer_ai = request.form.get("prefer_ai", "1") != "0"
    f = request.files.get("file")
    if f is None or not f.filename:
        return jsonify({"error": "Choose a receipt file"}), 400

    raw = f.read()
    if not raw:
        return jsonify({"error": "Empty file"}), 400
    if len(raw) > 25 * 1024 * 1024:
        return jsonify({"error": "File too large (25 MB max)"}), 400

    filename = f.filename
    ext = _safe_ext(filename)
    if not ext:
        return jsonify({
            "error": "Use a photo (jpg, png, heic), a PDF, or a receipt CSV"
        }), 400

    # HEIC only where NSImage/Vision can open it.
    if ext in {".heic", ".heif"} and not receipt_ocr.vision_available():
        return jsonify({
            "error": "HEIC photos need macOS. Convert to JPEG or PNG, "
                     "or upload a CSV."
        }), 400

    try:
        if ext in _CSV_EXT:
            text = raw.decode("utf-8-sig", errors="replace")
            # A real receipt CSV uses columns; plain OCR dumps use the heuristic.
            if "," in text.splitlines()[0] if text.splitlines() else False:
                parsed = receipt_parse.parse_receipt_csv(text)
            else:
                parsed = receipt_parse.parse_receipt_text(
                    text, prefer_ai=prefer_ai
                )
            source_type = "csv"
            rel_name, _ = _store_file(raw, filename if ext else filename + ".csv")
        elif ext in _PDF_EXT:
            try:
                text = receipt_ocr.ocr_pdf_bytes(raw)
            except receipt_ocr.OcrUnavailable as exc:
                return jsonify({"error": str(exc)}), 400
            parsed = receipt_parse.parse_receipt_text(text, prefer_ai=prefer_ai)
            rel_name, source_type = _store_file(raw, filename)
        else:
            try:
                text = receipt_ocr.ocr_image_bytes(raw, filename)
            except receipt_ocr.OcrUnavailable as exc:
                return jsonify({"error": str(exc)}), 400
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
            parsed = receipt_parse.parse_receipt_text(text, prefer_ai=prefer_ai)
            rel_name, source_type = _store_file(raw, filename)
    except Exception as exc:
        return jsonify({"error": f"Could not read receipt: {exc}"}), 400

    items = _item_rows(parsed.get("items"))
    with db_conn() as conn:
        match = receipt_match.match_receipt(
            conn, uid, parsed.get("receipt_date"), parsed.get("total")
        )
        rid = _insert_receipt(
            conn, uid,
            merchant=parsed.get("merchant"),
            receipt_date=parsed.get("receipt_date"),
            total=parsed.get("total"),
            currency=parsed.get("currency") or "EUR",
            ocr_text=text,
            source_filename=filename,
            source_path=rel_name,
            source_type=source_type,
            items=items,
            transaction_id=match["transaction_id"],
            match_status=match["match_status"],
        )
        bump_data_version()
        row = conn.execute(
            "SELECT * FROM receipts WHERE id = %s", (rid,)
        ).fetchone()
        data = _serialize_receipt(conn, row)
        data["parser"] = parsed.get("parser")
        data["candidates"] = match["candidates"]
        data["ocr_text"] = text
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

        # Re-run match only when still unlinked.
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
        conn.execute("DELETE FROM receipts WHERE id = %s", (rid,))
        bump_data_version()
    if path:
        full = os.path.join(config.RECEIPTS_DIR, path)
        if os.path.isfile(full):
            try:
                os.unlink(full)
            except OSError:
                pass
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
    uid = current_user_id()
    with db_conn() as conn:
        row = conn.execute(
            "SELECT source_path, source_filename FROM receipts "
            "WHERE id = %s AND user_id = %s",
            (rid, uid),
        ).fetchone()
    if not row or not row["source_path"]:
        return jsonify({"error": "No file"}), 404
    full = os.path.join(config.RECEIPTS_DIR, row["source_path"])
    if not os.path.isfile(full):
        return jsonify({"error": "File missing"}), 404
    return send_file(full, download_name=row["source_filename"] or "receipt")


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

    # Split transactions (÷2): count line items at the user's share by default.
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
