"""Local OCR for receipt photos — facade over pluggable engines.

Default engine order (``RECEIPT_OCR_ENGINE=auto``):

1. **Tesseract** with Finnish/Swedish/English — best score on the synthetic
   fixture bake-off; needs the ``tesseract`` binary on PATH.
2. **Apple Vision** — zero-install on macOS; always the Mac fallback.
3. **RapidOCR** — optional ONNX package when neither of the above is present.

HEIC stays Mac-only (NSImage / Vision). Elsewhere we refuse HEIC rather than
pull in a HEIF decoder.
"""

from __future__ import annotations

import os
import tempfile

from services.receipt_engines import (
    available_engines,
    describe_engines,
    ocr_image_path as _engines_ocr_image_path,
    resolve_engine,
)
from services.receipt_engines.registry import OcrUnavailable
from services.receipt_engines.vision import (
    available as _vision_available,
    ocr_pdf_first_page as _vision_ocr_pdf,
    reconstruct_lines,
)


def vision_available() -> bool:
    """True when Apple's Vision text recognition can be imported."""
    return _vision_available()


def ocr_image_bytes(data: bytes, filename: str = "receipt.jpg",
                    engine: str | None = None) -> str:
    """Recognise text in an image. Raises :class:`OcrUnavailable` if none work."""
    ext = os.path.splitext(filename)[1].lower() or ".jpg"
    fd, path = tempfile.mkstemp(suffix=ext)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        return ocr_image_path(path, engine=engine)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def ocr_image_path(path: str, engine: str | None = None) -> str:
    """Run the selected OCR engine on a file path."""
    return _engines_ocr_image_path(path, engine=engine)


def ocr_pdf_bytes(data: bytes) -> str:
    """Best-effort PDF text. Prefer embedded text; else rasterise + image OCR."""
    text = _pdf_embedded_text(data)
    if text.strip():
        return text
    # Rasterise page 1 when we can (pdftoppm / pdf2image), then run the same
    # image OCR chain. Vision remains the Mac-native path when poppler is away.
    raster = _pdf_rasterize_first_page(data)
    if raster is not None:
        fd, path = tempfile.mkstemp(suffix=".png")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(raster)
            return ocr_image_path(path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
    if vision_available():
        fd, path = tempfile.mkstemp(suffix=".pdf")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            return _vision_ocr_pdf(path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
    raise OcrUnavailable(
        "This PDF has no selectable text, and no PDF rasteriser is available. "
        "Photograph the receipt or export it as a CSV."
    )


def _pdf_rasterize_first_page(data: bytes) -> bytes | None:
    """PNG bytes for page 1, or None when poppler/pdf2image is missing."""
    try:
        from pdf2image import convert_from_bytes
        pages = convert_from_bytes(data, first_page=1, last_page=1, dpi=200)
        if not pages:
            return None
        import io
        buf = io.BytesIO()
        pages[0].save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        pass
    # pdftoppm CLI fallback
    import subprocess
    fd, pdf_path = tempfile.mkstemp(suffix=".pdf")
    out_prefix = pdf_path + "_page"
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        subprocess.run(
            ["pdftoppm", "-png", "-r", "200", "-f", "1", "-l", "1",
             pdf_path, out_prefix],
            check=False, capture_output=True,
        )
        cand = out_prefix + "-1.png"
        if os.path.isfile(cand):
            with open(cand, "rb") as fh:
                return fh.read()
    except Exception:
        return None
    finally:
        for p in (pdf_path, out_prefix + "-1.png"):
            try:
                os.unlink(p)
            except OSError:
                pass
    return None


def _pdf_embedded_text(data: bytes) -> str:
    """Pull literal strings from a simple PDF. Refuse binary/compressed junk.

    Real bank PDFs often store text in Flate streams — the naive ``(…)`` scrape
    then returns mojibake that looks non-empty and blocks the image-OCR
    fallback. Require a minimum of letters + a money or total keyword.
    """
    import re

    try:
        raw = data.decode("latin-1", errors="ignore")
    except Exception:
        return ""
    parts = re.findall(r"\((?:\\.|[^\\)])*\)", raw)
    out = []
    for part in parts:
        inner = part[1:-1]
        inner = (inner.replace(r"\n", "\n").replace(r"\r", "")
                      .replace(r"\(", "(").replace(r"\)", ")")
                      .replace(r"\\", "\\"))
        if inner.strip():
            out.append(inner)
    text = "\n".join(out)
    letters = sum(1 for c in text if c.isalpha())
    if letters < 40:
        return ""
    if not re.search(r"\d+[.,]\d{2}", text) and not re.search(
            r"(?i)yhteens|summa|total|€|eur", text):
        return ""
    return text


__all__ = [
    "OcrUnavailable",
    "available_engines",
    "describe_engines",
    "ocr_image_bytes",
    "ocr_image_path",
    "ocr_pdf_bytes",
    "reconstruct_lines",
    "resolve_engine",
    "vision_available",
]
