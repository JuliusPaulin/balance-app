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


def _pdf_unescape(inner: str) -> str:
    return (inner.replace(r"\n", "\n").replace(r"\r", "")
                 .replace(r"\(", "(").replace(r"\)", ")")
                 .replace(r"\\", "\\"))


def _pdf_text_encoding(data: bytes) -> str:
    """Best-effort font encoding for PDF literal strings.

    K-Ruoka till PDFs declare ``/MacRomanEncoding`` on the embedded Menlo
    subset. Decoding those string bytes as Latin-1 leaves C1 controls
    (U+008A for ``ä``, U+009A for ``ö``, U+0080 for ``Ä``) in the OCR text
    and breaks YHTEENSÄ / product names. WinAnsi is cp1252 for our range.
    """
    # Scan the catalog, not inflated font-file streams — Encoding lives on
    # the font dictionary.
    head = data[: min(len(data), 256_000)]
    raw = head.decode("latin-1", errors="ignore")
    if "/MacRomanEncoding" in raw:
        return "mac_roman"
    if "/WinAnsiEncoding" in raw:
        return "cp1252"
    return "latin-1"


def _decode_pdf_literal(inner: str, encoding: str) -> str:
    """Unescape a PDF ``(…)`` string and decode with the font encoding."""
    raw = _pdf_unescape(inner)
    if encoding == "latin-1":
        return raw
    try:
        return raw.encode("latin-1", errors="ignore").decode(
            encoding, errors="replace"
        )
    except LookupError:
        return raw


def fix_macroman_mojibake(text: str) -> str:
    """Repair text that was PDF-MacRoman bytes decoded as Latin-1.

    Cheap fix for rows already stored with U+0080–U+009F C1 controls where
    Finnish letters belong. Correct Unicode (ä ö Ä) is left alone — those
    code points sit outside the C1 range.
    """
    if not text or not any(0x80 <= ord(c) <= 0x9F for c in text):
        return text
    try:
        return text.encode("latin-1").decode("mac_roman")
    except (UnicodeEncodeError, UnicodeDecodeError, LookupError):
        return text


def _pdf_strings_from_content(content: str, encoding: str = "latin-1") -> list[str]:
    """Pull show-text operands (Tj / TJ / ') out of a PDF content stream."""
    import re

    out: list[str] = []
    for m in re.finditer(r"\((?:\\.|[^\\)])*\)\s*Tj", content):
        raw = m.group(0)
        inner = raw[1:raw.rfind(")")]
        s = _decode_pdf_literal(inner, encoding)
        if s.strip():
            out.append(s)
    for m in re.finditer(r"\[(.*?)\]\s*TJ", content, re.S):
        for sm in re.finditer(r"\((?:\\.|[^\\)])*\)", m.group(1)):
            s = _decode_pdf_literal(sm.group(0)[1:-1], encoding)
            if s.strip():
                out.append(s)
    for m in re.finditer(r"\((?:\\.|[^\\)])*\)\s*'", content):
        raw = m.group(0)
        s = _decode_pdf_literal(raw[1:raw.rfind(")")], encoding)
        if s.strip():
            out.append(s)
    return out


def _pdf_inflate_streams(data: bytes) -> list[bytes]:
    """Decompress FlateDecode ``stream…endstream`` bodies."""
    import re
    import zlib

    out: list[bytes] = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        blob = m.group(1)
        try:
            out.append(zlib.decompress(blob))
        except Exception:
            continue
    return out


def _pdf_text_quality_ok(text: str) -> bool:
    import re

    letters = sum(1 for c in text if c.isalpha())
    if letters < 40:
        return False
    if not re.search(r"\d+[.,]\d{2}", text) and not re.search(
            r"(?i)yhteens|summa|total|€|eur", text):
        return False
    return True


def _pdf_embedded_text(data: bytes) -> str:
    """Pull selectable text from a PDF, including Flate-compressed streams.

    The naive ``(…)`` scrape of the raw file only works for uncompressed
    content. Real supermarket PDFs (and Julius's failing K-receipt) keep the
    page stream under ``/FlateDecode`` — so the old path returned empty, fell
    through to Vision's PDF rasteriser, and then crashed in the packaged app
    on the missing ``CGPDFMediaBox`` symbol. Inflating the streams first is
    what the packaged path needs for text PDFs, and it runs the same on Linux
    so tests can cover it without Quartz.

    Literal string bytes are decoded with the document's font Encoding
    (``/MacRomanEncoding`` / ``/WinAnsiEncoding``), not blindly as Latin-1.
    """
    import re

    encoding = _pdf_text_encoding(data)

    # 1) Inflated content streams (Tj/TJ) — the real receipt path.
    pieces: list[str] = []
    for blob in _pdf_inflate_streams(data):
        try:
            # Byte-preserving mirror so we can re-decode string operands
            # with the font encoding afterwards.
            content = blob.decode("latin-1", errors="ignore")
        except Exception:
            continue
        pieces.extend(_pdf_strings_from_content(content, encoding))
    text = "\n".join(pieces)
    if _pdf_text_quality_ok(text):
        return text

    # 2) Fallback: literal strings anywhere in the file (uncompressed PDFs /
    # synthetic fixtures). Refuse binary junk with the same quality gate.
    try:
        raw = data.decode("latin-1", errors="ignore")
    except Exception:
        return ""
    parts = re.findall(r"\((?:\\.|[^\\)])*\)", raw)
    out = []
    for part in parts:
        inner = _decode_pdf_literal(part[1:-1], encoding)
        if inner.strip():
            out.append(inner)
    text = "\n".join(out)
    if _pdf_text_quality_ok(text):
        return text
    return ""


__all__ = [
    "OcrUnavailable",
    "available_engines",
    "describe_engines",
    "fix_macroman_mojibake",
    "ocr_image_bytes",
    "ocr_image_path",
    "ocr_pdf_bytes",
    "reconstruct_lines",
    "resolve_engine",
    "vision_available",
]
