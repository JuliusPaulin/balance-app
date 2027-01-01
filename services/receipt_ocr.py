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
    """Best-effort PDF text. Prefer embedded text; Vision page render is Mac-only."""
    text = _pdf_embedded_text(data)
    if text.strip():
        return text
    if not vision_available():
        # Fall back: rasterising a PDF without Vision is out of scope; tell the
        # user to photograph the page or install nothing extra — just refuse.
        raise OcrUnavailable(
            "This PDF has no selectable text, and image OCR for PDFs needs "
            "macOS Vision. Photograph the receipt or export it as a CSV."
        )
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


def _pdf_embedded_text(data: bytes) -> str:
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
    return "\n".join(out)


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
