"""Local OCR for receipt photos.

On macOS this prefers Apple's Vision framework via PyObjC so nothing leaves the
machine. Elsewhere (Linux CI, source runs without Vision) image OCR is not
available and callers should feed text or CSV directly — the parse layer does
not care how the text was obtained.

HEIC is Mac-only for the same reason: NSImage opens it; elsewhere we refuse
with a clear error rather than pull in a HEIF decoder.
"""

from __future__ import annotations

import os
import platform
import tempfile


class OcrUnavailable(RuntimeError):
    """Vision (or a usable image decoder) is missing on this machine."""


def vision_available() -> bool:
    """True when Apple's Vision text recognition can be imported."""
    if platform.system() != "Darwin":
        return False
    try:
        import Vision  # noqa: F401
        import Quartz  # noqa: F401
        return True
    except Exception:
        return False


def ocr_image_bytes(data: bytes, filename: str = "receipt.jpg") -> str:
    """Recognise text in an image. Raises :class:`OcrUnavailable` off macOS."""
    if not vision_available():
        raise OcrUnavailable(
            "Receipt photo OCR needs Apple's Vision framework on macOS. "
            "On this machine, upload a receipt CSV or paste OCR text instead."
        )
    ext = os.path.splitext(filename)[1].lower() or ".jpg"
    fd, path = tempfile.mkstemp(suffix=ext)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        return ocr_image_path(path)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def ocr_image_path(path: str) -> str:
    """Run Vision OCR on a file path. macOS only."""
    if not vision_available():
        raise OcrUnavailable("Apple Vision is not available on this platform.")

    import Vision
    from Foundation import NSURL
    from Quartz import (
        CGImageSourceCreateImageAtIndex,
        CGImageSourceCreateWithURL,
    )

    url = NSURL.fileURLWithPath_(os.path.abspath(path))
    source = CGImageSourceCreateWithURL(url, None)
    if source is None:
        raise ValueError(f"Could not open image: {path}")
    image = CGImageSourceCreateImageAtIndex(source, 0, None)
    if image is None:
        raise ValueError(f"Could not decode image: {path}")

    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    # Finnish + English grocery receipts; Vision ignores unknown codes quietly.
    try:
        request.setRecognitionLanguages_(["fi-FI", "en-US"])
    except Exception:
        pass
    try:
        request.setUsesLanguageCorrection_(True)
    except Exception:
        pass

    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(
        image, None
    )
    result = handler.performRequests_error_([request], None)
    # Newer PyObjC returns (ok, error); older builds return a bare BOOL.
    ok = result[0] if isinstance(result, tuple) else result
    if not ok:
        err = result[1] if isinstance(result, tuple) and len(result) > 1 else None
        raise RuntimeError(f"Vision text recognition failed: {err}")

    lines = []
    for observation in request.results() or []:
        candidates = observation.topCandidates_(1)
        if candidates:
            lines.append(str(candidates[0].string()))
    return "\n".join(lines)


def ocr_pdf_bytes(data: bytes) -> str:
    """Best-effort PDF text. Prefer embedded text; Vision page render is Mac-only.

    A scanned PDF without a text layer returns empty here off macOS — the upload
    route then tells the user to photograph the page instead.
    """
    text = _pdf_embedded_text(data)
    if text.strip():
        return text
    if not vision_available():
        raise OcrUnavailable(
            "This PDF has no selectable text, and image OCR needs macOS Vision. "
            "Photograph the receipt or export it as a CSV."
        )
    # Render first page via Quartz and OCR it.
    fd, path = tempfile.mkstemp(suffix=".pdf")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        return _ocr_pdf_first_page(path)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _pdf_embedded_text(data: bytes) -> str:
    """Very small PDF text scrape — enough for digital receipts, no extra deps."""
    # PDF string literals in parentheses. Not a full parser; good enough for
    # short Finnish grocery PDFs that embed text as literal strings.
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


def _ocr_pdf_first_page(path: str) -> str:
    import Vision
    from Foundation import NSURL
    from Quartz import (
        CGPDFDocumentCreateWithURL,
        CGPDFPageGetBoxRect,
        CGPDFMediaBox,
        CGBitmapContextCreate,
        CGBitmapContextCreateImage,
        CGColorSpaceCreateDeviceRGB,
        CGContextDrawPDFPage,
        CGContextTranslateCTM,
        CGContextScaleCTM,
        kCGImageAlphaPremultipliedLast,
    )

    url = NSURL.fileURLWithPath_(os.path.abspath(path))
    doc = CGPDFDocumentCreateWithURL(url)
    if doc is None:
        raise ValueError("Could not open PDF")
    page = doc.pageAtIndex_(1) if hasattr(doc, "pageAtIndex_") else None
    # PyObjC CGPDFDocument uses CGPDFDocumentGetPage.
    from Quartz import CGPDFDocumentGetPage, CGPDFDocumentGetNumberOfPages
    if CGPDFDocumentGetNumberOfPages(doc) < 1:
        raise ValueError("PDF has no pages")
    page = CGPDFDocumentGetPage(doc, 1)
    rect = CGPDFPageGetBoxRect(page, CGPDFMediaBox)
    width = max(int(rect.size.width), 1)
    height = max(int(rect.size.height), 1)
    # Scale up for better OCR on small pages.
    scale = 2.0
    w, h = int(width * scale), int(height * scale)
    cs = CGColorSpaceCreateDeviceRGB()
    ctx = CGBitmapContextCreate(
        None, w, h, 8, w * 4, cs, kCGImageAlphaPremultipliedLast
    )
    CGContextTranslateCTM(ctx, 0, h)
    CGContextScaleCTM(ctx, scale, -scale)
    CGContextDrawPDFPage(ctx, page)
    image = CGBitmapContextCreateImage(ctx)

    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    try:
        request.setRecognitionLanguages_(["fi-FI", "en-US"])
    except Exception:
        pass
    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(
        image, None
    )
    handler.performRequests_error_([request], None)
    lines = []
    for observation in request.results() or []:
        candidates = observation.topCandidates_(1)
        if candidates:
            lines.append(str(candidates[0].string()))
    return "\n".join(lines)
