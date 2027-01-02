"""Tesseract OCR engine with Finnish + Swedish + English packs."""

from __future__ import annotations

import shutil


def available() -> bool:
    if shutil.which("tesseract") is None:
        return False
    try:
        import pytesseract  # noqa: F401
        from PIL import Image  # noqa: F401
    except Exception:
        return False
    return True


def ocr_image_path(path: str) -> str:
    if not available():
        raise RuntimeError(
            "Tesseract is not available (need the tesseract binary, "
            "pytesseract, Pillow, and preferably fin+swe language packs)."
        )
    import pytesseract
    from PIL import Image, ImageFilter, ImageOps

    from .orient import prepare_image

    im = prepare_image(Image.open(path)).convert("L")
    w, h = im.size
    scale = max(1200 / max(w, h), 1.0)
    if scale > 1.01:
        im = im.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    im = ImageOps.autocontrast(im)
    im = im.filter(ImageFilter.SHARPEN)

    langs = _langs()
    config = "--oem 3 --psm 6"
    return pytesseract.image_to_string(im, lang=langs, config=config) or ""


def _langs() -> str:
    """Prefer fin+swe+eng when the packs exist; fall back gracefully."""
    import pytesseract
    try:
        have = set(pytesseract.get_languages(config=""))
    except Exception:
        have = set()
    wanted = [code for code in ("fin", "swe", "eng") if not have or code in have]
    return "+".join(wanted) or "eng"
