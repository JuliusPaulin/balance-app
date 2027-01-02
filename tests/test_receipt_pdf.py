"""PDF receipt path: Flate text extraction + packaged Quartz PDF constants."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from services import receipt_ingest, receipt_ocr, receipt_parse
from services.receipt_engines import vision
from tests.fixtures.make_receipt_pdf import make_flate_receipt_pdf


def test_flate_pdf_embedded_text_without_vision():
    """Packaged-app text PDFs: inflate Flate streams; no Quartz required."""
    pdf = make_flate_receipt_pdf()
    text = receipt_ocr.ocr_pdf_bytes(pdf)
    assert "TEST MARKET" in text
    assert "12.50" in text or "12,50" in text
    assert "YHTEENS" in text.upper() or "YHTEENSÄ" in text.upper()
    parsed = receipt_parse.parse_receipt_text(text, prefer_ai=False)
    assert parsed.get("total") == pytest.approx(12.50)
    assert parsed.get("merchant")
    assert len(parsed.get("items") or []) >= 1


def test_flate_pdf_macroman_decodes_finnish_letters():
    """MacRoman 0x8A/0x9A/0x80 must become ä/ö/Ä — not C1 controls."""
    pdf = make_flate_receipt_pdf(
        merchant="Demo Market",
        encoding="mac_roman",
        till_header="K001   M000000/0000*    12.34    3.4.2026",
        lines=[
            ("Testi täyte 5kpl", "3,50"),
            ("Testi öljy 1l", "4,00"),
            ("Kahvi 500g", "2,50"),
        ],
        total="10,00",
        date="3.4.2026",
    )
    text = receipt_ocr.ocr_pdf_bytes(pdf)
    assert "\u008a" not in text and "\u009a" not in text and "\u0080" not in text
    assert "täyte" in text
    assert "öljy" in text
    assert "YHTEENSÄ" in text
    parsed = receipt_parse.parse_receipt_text(text, prefer_ai=False)
    assert parsed.get("receipt_date") == "2026-04-03"
    assert parsed.get("total") == pytest.approx(10.00)
    names = [i["name"] for i in parsed.get("items") or []]
    assert any("täyte" in n for n in names)
    assert any("öljy" in n for n in names)
    # Till chrome must not become a 12.34 product line.
    assert not any(n.startswith("K001") for n in names)


def test_till_time_is_not_the_receipt_date():
    """``12.34    3.4.2026`` → 3 Apr, never day-12 from the clock."""
    line = "K001   M000000/0000*    12.34    3.4.2026"
    assert receipt_parse.extract_date(line) == "2026-04-03"
    # Garbled OCR that drops the dotted date can still invent day-12; when a
    # proper dotted date is present anywhere, it must win over spaces.
    mixed = "K001 M000000/0000* 12 4 2026\nSomething 3.4.2026"
    assert receipt_parse.extract_date(mixed) == "2026-04-03"


def test_fix_macroman_mojibake_roundtrip():
    bad = "Testi t\x8ayte · YHTEENS\x80 · \x9aljy"
    fixed = receipt_ocr.fix_macroman_mojibake(bad)
    assert "täyte" in fixed
    assert "YHTEENSÄ" in fixed
    assert "öljy" in fixed
    # Already-correct Unicode is left alone.
    assert receipt_ocr.fix_macroman_mojibake("täyte YHTEENSÄ") == (
        "täyte YHTEENSÄ"
    )


def test_repair_macroman_receipts_rewrites_stored_c1(client):
    """Existing rows with C1 controls are re-parsed on the next list."""
    from data.schema import db_conn
    import config

    # Store a receipt the way 1.29.1 did: MacRoman bytes as Latin-1.
    bad_text = (
        "Demo Market\n"
        "K001   M000000/0000*    12.34    3.4.2026\n"
        "Testi t\x8ayte 5kpl                     3,50\n"
        "Kahvi 500g                           2,50\n"
        "YHTEENS\x80                            6,00\n"
    )
    with db_conn() as conn:
        rid = conn.execute(
            """
            INSERT INTO receipts (
                user_id, merchant, receipt_date, total, currency, ocr_text,
                source_filename, source_path, source_type, match_status
            ) VALUES (%s,%s,%s,%s,'EUR',%s,%s,NULL,'pdf','unmatched')
            RETURNING id
            """,
            (config.LOCAL_USER_ID, "Demo Market", "2026-04-12", 18.34,
             bad_text, "demo.pdf"),
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO receipt_items "
            "(receipt_id, name, quantity, unit_price, total_price, sort_order) "
            "VALUES (%s,%s,1,3.50,3.50,0)",
            (rid, "Testi t\x8ayte 5kpl"),
        )

    rows = client.get("/api/receipts").get_json()
    row = next(r for r in rows if r["id"] == rid)
    assert row["receipt_date"] == "2026-04-03"
    assert abs(row["total"] - 6.00) < 0.02
    assert any("täyte" in (i["name"] or "") for i in row["items"])
    assert not any("\x8a" in (i["name"] or "") for i in row["items"])


def test_flate_pdf_ingest_pipeline():
    """Manual upload path uses the same ocr_pdf_bytes → parse chain."""
    pdf = make_flate_receipt_pdf(
        merchant="FIXTURE SHOP DEMO",
        total="9.90",
        date="2026-04-01",
    )
    text, parsed, stored = receipt_ingest._read_and_parse(  # noqa: SLF001
        pdf, "fixture-receipt.pdf", prefer_ai=False
    )
    assert "FIXTURE SHOP" in text
    assert parsed.get("total") == pytest.approx(9.90)
    assert stored["source_type"] == "pdf"


def test_vision_pdf_path_does_not_import_missing_cgpdmediabox():
    """The symbol that crashed Balance.app must not be a hard import.

    PyInstaller's collected Quartz package exposes ``kCGPDFMediaBox`` (and
    the integer 0) but not the bare ``CGPDFMediaBox`` alias — that was the
    ImportError on Julius's Mac for every PDF receipt.
    """
    src = Path(vision.__file__).read_text(encoding="utf-8")
    # Hard ``from Quartz import (… CGPDFMediaBox …)`` is the packaged failure.
    assert "CGPDFMediaBox," not in src
    assert "kCGPDFMediaBox" in src
    assert "_pdf_media_box_constant" in src
    assert vision._pdf_media_box_constant() == 0


def test_pdf_media_box_constant_survives_quartz_without_alias(monkeypatch):
    """Simulate the packaged Quartz module: k-name present, bare alias gone."""
    import sys

    class _Quartz:
        kCGPDFMediaBox = 0

        def __getattr__(self, name):
            raise ImportError(name)

    monkeypatch.setitem(sys.modules, "Quartz", _Quartz())
    assert vision._pdf_media_box_constant() == 0


def test_ocr_pdf_first_page_source_uses_helper():
    """ocr_pdf_first_page must go through _pdf_media_box_constant."""
    src = inspect.getsource(vision.ocr_pdf_first_page)
    assert "_pdf_media_box_constant" in src
    assert "CGPDFMediaBox" not in src
