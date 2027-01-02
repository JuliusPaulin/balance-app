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
