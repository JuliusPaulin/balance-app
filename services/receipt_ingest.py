"""Shared receipt ingest: bytes → OCR/parse → match → DB row.

Used by the upload route, the iCloud inbox watcher, and Open-with / AirDrop
handlers. Keeps those three paths on the same pipeline so a photo from the
phone and one dropped on the Receipts page land the same way.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import config
from core import bump_data_version, current_user_id
from data.schema import db_conn
from services import receipt_match, receipt_ocr, receipt_parse

_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".gif"}
_PDF_EXT = {".pdf"}
_CSV_EXT = {".csv", ".txt"}
_ALLOWED = _IMAGE_EXT | _PDF_EXT | _CSV_EXT

MAX_BYTES = 25 * 1024 * 1024


class ReceiptIngestError(Exception):
    """User-facing reason a receipt could not be ingested."""


def safe_ext(filename: str) -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    return ext if ext in _ALLOWED else ""


def receipts_dir() -> str:
    path = config.RECEIPTS_DIR
    os.makedirs(path, exist_ok=True)
    return path


def store_file(data: bytes, filename: str) -> tuple[str, str]:
    """Write bytes under RECEIPTS_DIR; return (relative_name, source_type)."""
    ext = safe_ext(filename) or ".bin"
    if ext in _IMAGE_EXT:
        source_type = "image"
    elif ext in _PDF_EXT:
        source_type = "pdf"
    else:
        source_type = "csv"
    name = f"{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}{ext}"
    path = os.path.join(receipts_dir(), name)
    with open(path, "wb") as fh:
        fh.write(data)
    return name, source_type


def item_rows(parsed_items):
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


def serialize_receipt(conn, row):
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


def insert_receipt(conn, uid, *, merchant, receipt_date, total, currency,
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


def _read_and_parse(raw: bytes, filename: str, prefer_ai: bool):
    ext = safe_ext(filename)
    if not ext:
        raise ReceiptIngestError(
            "Use a photo (jpg, png, heic), a PDF, or a receipt CSV"
        )
    if not raw:
        raise ReceiptIngestError("Empty file")
    if len(raw) > MAX_BYTES:
        raise ReceiptIngestError("File too large (25 MB max)")

    if ext in {".heic", ".heif"} and not receipt_ocr.vision_available():
        raise ReceiptIngestError(
            "HEIC photos need macOS. Convert to JPEG or PNG, or upload a CSV."
        )

    try:
        if ext in _CSV_EXT:
            text = raw.decode("utf-8-sig", errors="replace")
            if "," in text.splitlines()[0] if text.splitlines() else False:
                parsed = receipt_parse.parse_receipt_csv(text)
            else:
                parsed = receipt_parse.parse_receipt_text(
                    text, prefer_ai=prefer_ai
                )
            rel_name, _ = store_file(raw, filename if ext else filename + ".csv")
            source_type = "csv"
        elif ext in _PDF_EXT:
            try:
                text = receipt_ocr.ocr_pdf_bytes(raw)
            except receipt_ocr.OcrUnavailable as exc:
                raise ReceiptIngestError(str(exc)) from exc
            parsed = receipt_parse.parse_receipt_text(text, prefer_ai=prefer_ai)
            rel_name, source_type = store_file(raw, filename)
        else:
            try:
                text = receipt_ocr.ocr_image_bytes(raw, filename)
            except receipt_ocr.OcrUnavailable as exc:
                raise ReceiptIngestError(str(exc)) from exc
            except ValueError as exc:
                raise ReceiptIngestError(str(exc)) from exc
            parsed = receipt_parse.parse_receipt_text(text, prefer_ai=prefer_ai)
            rel_name, source_type = store_file(raw, filename)
    except ReceiptIngestError:
        raise
    except Exception as exc:
        raise ReceiptIngestError(f"Could not read receipt: {exc}") from exc

    return text, parsed, rel_name, source_type


def ingest_receipt_bytes(raw: bytes, filename: str, *, prefer_ai: bool = True,
                         user_id: int | None = None) -> dict:
    """OCR/parse/match one receipt file and persist it.

    Returns the serialized receipt plus ``parser``, ``candidates``, and
    ``ocr_text``. Raises :class:`ReceiptIngestError` on refusal.
    """
    uid = user_id if user_id is not None else current_user_id()
    text, parsed, rel_name, source_type = _read_and_parse(raw, filename, prefer_ai)
    items = item_rows(parsed.get("items"))
    with db_conn() as conn:
        match = receipt_match.match_receipt(
            conn, uid, parsed.get("receipt_date"), parsed.get("total")
        )
        rid = insert_receipt(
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
        data = serialize_receipt(conn, row)
        data["parser"] = parsed.get("parser")
        data["candidates"] = match["candidates"]
        data["ocr_text"] = text
        return data


def ingest_receipt_text(text: str, *, filename: str = "pasted.txt",
                        prefer_ai: bool = True,
                        user_id: int | None = None) -> dict:
    """Text-only ingest (paste / eval). Same response shape as file ingest."""
    uid = user_id if user_id is not None else current_user_id()
    text = (text or "").strip()
    if not text:
        raise ReceiptIngestError("No receipt text")
    parsed = receipt_parse.parse_receipt_text(text, prefer_ai=prefer_ai)
    items = item_rows(parsed.get("items"))
    with db_conn() as conn:
        match = receipt_match.match_receipt(
            conn, uid, parsed.get("receipt_date"), parsed.get("total")
        )
        rid = insert_receipt(
            conn, uid,
            merchant=parsed.get("merchant"),
            receipt_date=parsed.get("receipt_date"),
            total=parsed.get("total"),
            currency=parsed.get("currency") or "EUR",
            ocr_text=text,
            source_filename=filename,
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
        data = serialize_receipt(conn, row)
        data["parser"] = parsed.get("parser")
        data["candidates"] = match["candidates"]
        data["ocr_text"] = text
        return data
