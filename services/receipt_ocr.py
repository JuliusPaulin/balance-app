"""Local OCR for receipt photos.

On macOS this prefers Apple's Vision framework via PyObjC so nothing leaves the
machine. Elsewhere (Linux CI, source runs without Vision) image OCR is not
available and callers should feed text or CSV directly — the parse layer does
not care how the text was obtained.

HEIC is Mac-only for the same reason: NSImage opens it; elsewhere we refuse
with a clear error rather than pull in a HEIF decoder.

Two things matter more than the recognition level alone on grocery receipts:

1. **Preprocess** — Vision is weak on ~500px synthetic / phone thumbs. Upscale,
   stretch contrast and mild sharpen before recognition.
2. **Line reconstruction** — Vision returns one observation per text box.
   Names and prices sit on the same row with a wide gap; without clustering by
   Y and sorting by X, prices drift into a second column and the parser sees
   names without amounts.
"""

from __future__ import annotations

import os
import platform
import tempfile


# Finnish grocery receipts; sv-FI covers bilingual Åland/coast stores.
_OCR_LANGUAGES = ["fi-FI", "sv-FI", "en-US"]
_CUSTOM_WORDS = [
    "YHTEENSÄ", "YHTEENSA", "SUMMA", "TOTAL", "ALV", "KPL", "kpl",
    "PANTTI", "pantti", "Bonuskortti", "Kortti", "Visa", "Mastercard",
    "K-Market", "S-Market", "Prisma", "Lidl", "Alepa", "Citymarket",
]


class OcrUnavailable(RuntimeError):
    """Vision (or a usable image decoder) is missing on this machine."""


def vision_available() -> bool:
    """True when Apple's Vision text recognition can be imported."""
    if platform.system() != "Darwin":
        return False
    try:
        import Vision  # noqa: F401
        import Quartz  # noqa: F401
    except Exception:
        return False
    return True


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

    image = _preprocess_cgimage(image)
    boxes = _vision_text_boxes(image)
    return reconstruct_lines(boxes)


def reconstruct_lines(boxes: list[dict]) -> str:
    """Join Vision text boxes into receipt lines.

    Each box is ``{text, x, y, w, h}`` in Vision's normalised coordinates
    (origin bottom-left). Rows are clustered by vertical centre, then read
    left → right so a price on the right stays on its item's row.
    """
    if not boxes:
        return ""

    items = []
    for b in boxes:
        text = (b.get("text") or "").strip()
        if not text:
            continue
        x = float(b.get("x") or 0.0)
        y = float(b.get("y") or 0.0)
        w = float(b.get("w") or 0.0)
        h = float(b.get("h") or 0.0)
        # Convert to top-left space for reading order.
        y_top = 1.0 - (y + h)
        items.append({
            "text": text,
            "x0": x,
            "xc": x + w / 2.0,
            "yc": y_top + h / 2.0,
            "h": h if h > 0 else 0.02,
        })
    if not items:
        return ""

    items.sort(key=lambda b: (b["yc"], b["x0"]))
    heights = sorted(b["h"] for b in items)
    median_h = heights[len(heights) // 2]
    # Half a line height is enough to keep name+price together; tighter than
    # a full height so stacked weight/qty lines stay separate.
    thresh = max(median_h * 0.55, 0.008)

    rows: list[dict] = []
    for b in items:
        if rows and abs(b["yc"] - rows[-1]["yc"]) <= thresh:
            rows[-1]["parts"].append(b)
            parts = rows[-1]["parts"]
            rows[-1]["yc"] = sum(p["yc"] for p in parts) / len(parts)
        else:
            rows.append({"yc": b["yc"], "parts": [b]})

    lines = []
    for row in rows:
        parts = sorted(row["parts"], key=lambda p: p["x0"])
        lines.append(" ".join(p["text"] for p in parts))
    return "\n".join(lines)


def _vision_text_boxes(image) -> list[dict]:
    """Run Vision recognition and return raw text boxes."""
    import Vision

    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    try:
        request.setRecognitionLanguages_(_OCR_LANGUAGES)
    except Exception:
        pass
    try:
        request.setUsesLanguageCorrection_(True)
    except Exception:
        pass
    try:
        request.setCustomWords_(_CUSTOM_WORDS)
    except Exception:
        pass

    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(
        image, None
    )
    result = handler.performRequests_error_([request], None)
    ok = result[0] if isinstance(result, tuple) else result
    if not ok:
        err = result[1] if isinstance(result, tuple) and len(result) > 1 else None
        raise RuntimeError(f"Vision text recognition failed: {err}")

    boxes = []
    for observation in request.results() or []:
        candidates = observation.topCandidates_(3)
        if not candidates:
            continue
        # Prefer the candidate that still looks like a Finnish money amount
        # when the top hit dropped the comma decimal.
        text = _pick_candidate([str(c.string()) for c in candidates])
        box = observation.boundingBox()
        boxes.append({
            "text": text,
            "x": float(box.origin.x),
            "y": float(box.origin.y),
            "w": float(box.size.width),
            "h": float(box.size.height),
        })
    return boxes


def _pick_candidate(candidates: list[str]) -> str:
    """Prefer a candidate that keeps Finnish decimal commas when plausible."""
    if not candidates:
        return ""
    if len(candidates) == 1:
        return candidates[0]
    import re
    money = re.compile(r"\d{1,4},\d{2}\b")
    for c in candidates:
        if money.search(c):
            return c
    # Prefer text that still has a comma over one that "corrected" to a dot.
    for c in candidates:
        if "," in c:
            return c
    return candidates[0]


def _preprocess_cgimage(image, scale: float = 2.5):
    """Upscale (and grayscale) so small / soft receipt photos OCR cleanly.

    No Pillow at runtime — the packaged Mac app already links Quartz. Aim for
    at least ~1200 px on the long edge; Vision's accurate path is weak below
    that on thermal-style monospace.
    """
    from Quartz import (
        CGBitmapContextCreate,
        CGBitmapContextCreateImage,
        CGColorSpaceCreateDeviceGray,
        CGColorSpaceCreateDeviceRGB,
        CGContextDrawImage,
        CGContextSetFillColorWithColor,
        CGContextFillRect,
        CGContextSetInterpolationQuality,
        CGColorCreateGenericRGB,
        CGImageGetHeight,
        CGImageGetWidth,
        CGRectMake,
        kCGImageAlphaNone,
        kCGImageAlphaPremultipliedLast,
        kCGInterpolationHigh,
    )

    width = int(CGImageGetWidth(image))
    height = int(CGImageGetHeight(image))
    if width < 1 or height < 1:
        return image

    long_edge = max(width, height)
    target_long = max(long_edge, 1200)
    scale = max(scale, target_long / long_edge)
    scale = min(scale, 4.0)
    nw, nh = max(1, int(width * scale)), max(1, int(height * scale))

    # White paper backdrop, then the receipt — keeps expanded/rotated edges
    # from becoming black which Vision sometimes reads as ink.
    rgb = CGColorSpaceCreateDeviceRGB()
    ctx = CGBitmapContextCreate(
        None, nw, nh, 8, nw * 4, rgb, kCGImageAlphaPremultipliedLast
    )
    CGContextSetInterpolationQuality(ctx, kCGInterpolationHigh)
    white = CGColorCreateGenericRGB(1.0, 1.0, 1.0, 1.0)
    CGContextSetFillColorWithColor(ctx, white)
    CGContextFillRect(ctx, CGRectMake(0, 0, nw, nh))
    CGContextDrawImage(ctx, CGRectMake(0, 0, nw, nh), image)
    scaled = CGBitmapContextCreateImage(ctx)

    gray_cs = CGColorSpaceCreateDeviceGray()
    gctx = CGBitmapContextCreate(
        None, nw, nh, 8, nw, gray_cs, kCGImageAlphaNone
    )
    CGContextSetInterpolationQuality(gctx, kCGInterpolationHigh)
    CGContextDrawImage(gctx, CGRectMake(0, 0, nw, nh), scaled)
    return CGBitmapContextCreateImage(gctx)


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
        CGPDFDocumentGetPage,
        CGPDFDocumentGetNumberOfPages,
        kCGImageAlphaPremultipliedLast,
    )

    url = NSURL.fileURLWithPath_(os.path.abspath(path))
    doc = CGPDFDocumentCreateWithURL(url)
    if doc is None:
        raise ValueError("Could not open PDF")
    if CGPDFDocumentGetNumberOfPages(doc) < 1:
        raise ValueError("PDF has no pages")
    page = CGPDFDocumentGetPage(doc, 1)
    rect = CGPDFPageGetBoxRect(page, CGPDFMediaBox)
    width = max(int(rect.size.width), 1)
    height = max(int(rect.size.height), 1)
    scale = 2.5
    w, h = int(width * scale), int(height * scale)
    cs = CGColorSpaceCreateDeviceRGB()
    ctx = CGBitmapContextCreate(
        None, w, h, 8, w * 4, cs, kCGImageAlphaPremultipliedLast
    )
    CGContextTranslateCTM(ctx, 0, h)
    CGContextScaleCTM(ctx, scale, -scale)
    CGContextDrawPDFPage(ctx, page)
    image = CGBitmapContextCreateImage(ctx)
    image = _preprocess_cgimage(image, scale=1.0)
    return reconstruct_lines(_vision_text_boxes(image))
