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
        merchant="Demo Market Westbest",
        encoding="mac_roman",
        till_header="K005   M053133/3768*    17.23    2.12.2026",
        lines=[
            ("BF Double täyter 5kpl 160g ank", "4,89"),
            ("Keiju rypsiöljy 1l", "6,19"),
            ("Demo snack", "2,99"),
        ],
        total="14,07",
        date="2.12.2026",
    )
    text = receipt_ocr.ocr_pdf_bytes(pdf)
    assert "\u008a" not in text and "\u009a" not in text and "\u0080" not in text
    assert "täyter" in text
    assert "rypsiöljy" in text
    assert "YHTEENSÄ" in text
    parsed = receipt_parse.parse_receipt_text(text, prefer_ai=False)
    assert parsed.get("receipt_date") == "2026-12-02"
    assert parsed.get("total") == pytest.approx(14.07)
    names = [i["name"] for i in parsed.get("items") or []]
    assert any("täyter" in n for n in names)
    assert any("rypsiöljy" in n for n in names)
    # Till chrome must not become a 17.23 product line.
    assert not any(n.startswith("K005") for n in names)


def test_till_time_is_not_the_receipt_date():
    """``17.23    2.12.2026`` → 2 Dec, never day-17 from the clock."""
    line = "K005   M053133/3768*    17.23    2.12.2026"
    assert receipt_parse.extract_date(line) == "2026-12-02"
    # Garbled OCR that drops the dotted date can still invent day-17; when a
    # proper dotted date is present anywhere, it must win over spaces.
    mixed = "K005 M053133/3768* 17 12 2026\nSomething 2.12.2026"
    assert receipt_parse.extract_date(mixed) == "2026-12-02"


def test_fix_macroman_mojibake_roundtrip():
    bad = "BF Double t\x8ayter · YHTEENS\x80 · rypsi\x9aljy"
    fixed = receipt_ocr.fix_macroman_mojibake(bad)
    assert "täyter" in fixed
    assert "YHTEENSÄ" in fixed
    assert "rypsiöljy" in fixed
    # Already-correct Unicode is left alone.
    assert receipt_ocr.fix_macroman_mojibake("täyter YHTEENSÄ") == (
        "täyter YHTEENSÄ"
    )


def test_repair_macroman_receipts_rewrites_stored_c1(client):
    """Existing rows with C1 controls are re-parsed on the next list."""
    from data.schema import db_conn
    import config

    # Store a receipt the way 1.29.1 did: MacRoman bytes as Latin-1.
    bad_text = (
        "Demo Market Westbest\n"
        "K005   M053133/3768*    17.23    2.12.2026\n"
        "BF Double t\x8ayter 5kpl 160g ank       4,89\n"
        "Demo snack                           2,99\n"
        "YHTEENS\x80                            7,88\n"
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
            (config.LOCAL_USER_ID, "Demo Market", "2026-12-17", 31.36,
             bad_text, "demo.pdf"),
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO receipt_items "
            "(receipt_id, name, quantity, unit_price, total_price, sort_order) "
            "VALUES (%s,%s,1,4.89,4.89,0)",
            (rid, "BF Double t\x8ayter 5kpl 160g ank"),
        )

    rows = client.get("/api/receipts").get_json()
    row = next(r for r in rows if r["id"] == rid)
    assert row["receipt_date"] == "2026-12-02"
    assert abs(row["total"] - 7.88) < 0.02
    assert any("täyter" in (i["name"] or "") for i in row["items"])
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
