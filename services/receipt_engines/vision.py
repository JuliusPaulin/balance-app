"""Apple Vision OCR engine (macOS only)."""

from __future__ import annotations

import platform


_OCR_LANGUAGES = ["fi-FI", "sv-FI", "en-US"]
_CUSTOM_WORDS = [
    "YHTEENSÄ", "YHTEENSA", "SUMMA", "TOTAL", "ALV", "KPL", "kpl",
    "PANTTI", "pantti", "Bonuskortti", "Kortti", "Visa", "Mastercard",
    "K-Market", "S-Market", "Prisma", "Lidl", "Alepa", "Citymarket",
]


def available() -> bool:
    if platform.system() != "Darwin":
        return False
    try:
        import Vision  # noqa: F401
        import Quartz  # noqa: F401
    except Exception:
        return False
    return True


def reconstruct_lines(boxes: list[dict]) -> str:
    """Join Vision text boxes into receipt lines (Y-cluster, X-sort)."""
    if not boxes:
        return ""

    items = []
    for b in boxes:
        text = (b.get("text") or "").strip()
        if not text:
            continue
        x = float(b.get("x") or 0.0)
        y = float(b.get("y") or 0.0)
        h = float(b.get("h") or 0.0)
        y_top = 1.0 - (y + h)
        items.append({
            "text": text,
            "x0": x,
            "yc": y_top + h / 2.0,
            "h": h if h > 0 else 0.02,
        })
    if not items:
        return ""

    items.sort(key=lambda b: (b["yc"], b["x0"]))
    heights = sorted(b["h"] for b in items)
    median_h = heights[len(heights) // 2]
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


def ocr_image_path(path: str) -> str:
    if not available():
        raise RuntimeError("Apple Vision is not available on this platform.")

    import os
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


def _pick_candidate(candidates: list[str]) -> str:
    if not candidates:
        return ""
    if len(candidates) == 1:
        return candidates[0]
    import re
    money = re.compile(r"\d{1,4},\d{2}\b")
    for c in candidates:
        if money.search(c):
            return c
    for c in candidates:
        if "," in c:
            return c
    return candidates[0]


def _vision_text_boxes(image) -> list[dict]:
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


def _preprocess_cgimage(image, scale: float = 2.5):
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


def _pdf_media_box_constant():
    """PDF box selector for ``CGPDFPageGetBoxRect``.

    Apple's public name is ``kCGPDFMediaBox`` (value 0). An older alias
    ``CGPDFMediaBox`` is missing from the Quartz package PyInstaller collects
    into Balance.app, which is what blew up every packaged PDF receipt with
    ``cannot import name 'CGPDFMediaBox' from 'Quartz'``. Prefer the ``k``
    name; fall back to the bare alias; then to the documented integer.
    """
    try:
        from Quartz import kCGPDFMediaBox
        return kCGPDFMediaBox
    except ImportError:
        pass
    try:
        from Quartz import CGPDFMediaBox
        return CGPDFMediaBox
    except ImportError:
        return 0  # kCGPDFMediaBox


def ocr_pdf_first_page(path: str) -> str:
    from Foundation import NSURL
    from Quartz import (
        CGPDFDocumentCreateWithURL,
        CGPDFPageGetBoxRect,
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
    import os

    media_box = _pdf_media_box_constant()
    url = NSURL.fileURLWithPath_(os.path.abspath(path))
    doc = CGPDFDocumentCreateWithURL(url)
    if doc is None:
        raise ValueError("Could not open PDF")
    if CGPDFDocumentGetNumberOfPages(doc) < 1:
        raise ValueError("PDF has no pages")
    page = CGPDFDocumentGetPage(doc, 1)
    rect = CGPDFPageGetBoxRect(page, media_box)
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
