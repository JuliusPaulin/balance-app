"""Engine registry and ``auto`` selection for receipt OCR."""

from __future__ import annotations

import os
from typing import Callable

from . import easyocr_engine as _easyocr
from . import rapidocr as _rapidocr
from . import tesseract as _tesseract
from . import vision as _vision
from .orient import ocr_with_orientation


class OcrUnavailable(RuntimeError):
    """No usable OCR engine is available on this machine."""


EngineFn = Callable[[str], str]

_ENGINES: dict[str, dict] = {
    "tesseract": {
        "fn": _tesseract.ocr_image_path,
        "available": _tesseract.available,
        "label": "Tesseract (fin+swe+eng)",
        "local": True,
        "license": "Apache-2.0",
        "install": "brew/apt tesseract + fin/swe packs; pip pytesseract",
    },
    "vision": {
        "fn": _vision.ocr_image_path,
        "available": _vision.available,
        "label": "Apple Vision",
        "local": True,
        "license": "Apple system framework",
        "install": "macOS (PyObjC Vision)",
    },
    "rapidocr": {
        "fn": _rapidocr.ocr_image_path,
        "available": _rapidocr.available,
        "label": "RapidOCR (ONNX)",
        "local": True,
        "license": "Apache-2.0",
        "install": "pip install rapidocr-onnxruntime",
    },
    "easyocr": {
        "fn": _easyocr.ocr_image_path,
        "available": _easyocr.available,
        "label": "EasyOCR",
        "local": True,
        "license": "Apache-2.0",
        "install": "pip install easyocr",
    },
}

# Quality-first order from the fixture bake-off. Only engines that clear the
# ≥95% item-F1 / total / date bar on the synthetic fixtures. Vision stays as
# the Mac fallback when Tesseract is not on PATH. EasyOCR is available by
# name but stays out of ``auto`` — on these fixtures it lands ~87% F1.
_AUTO_ORDER = ("tesseract", "vision", "rapidocr")


def available_engines() -> list[str]:
    return [name for name, meta in _ENGINES.items() if meta["available"]()]


def describe_engines() -> list[dict]:
    rows = []
    for name, meta in _ENGINES.items():
        rows.append({
            "id": name,
            "label": meta["label"],
            "available": bool(meta["available"]()),
            "local": meta["local"],
            "license": meta["license"],
            "install": meta["install"],
        })
    return rows


def resolve_engine(name: str | None = None) -> str:
    """Pick an engine id. ``auto`` / None → first available in ``_AUTO_ORDER``."""
    if name is None:
        try:
            import config
            name = getattr(config, "RECEIPT_OCR_ENGINE", None)
        except Exception:
            name = None
    chosen = (name or os.environ.get("RECEIPT_OCR_ENGINE") or "auto").strip().lower()
    if chosen in ("", "auto"):
        for candidate in _AUTO_ORDER:
            if _ENGINES[candidate]["available"]():
                return candidate
        raise OcrUnavailable(
            "No receipt OCR engine is available. On a Mac, Apple Vision should "
            "load via PyObjC; otherwise install Tesseract with Finnish data "
            "(`tesseract` + `fin`) or `pip install rapidocr-onnxruntime`."
        )
    if chosen not in _ENGINES:
        raise OcrUnavailable(
            f"Unknown OCR engine {chosen!r}. "
            f"Choose one of: auto, {', '.join(_ENGINES)}."
        )
    if not _ENGINES[chosen]["available"]():
        raise OcrUnavailable(
            f"OCR engine {chosen!r} is not available on this machine. "
            f"{_ENGINES[chosen]['install']}."
        )
    return chosen


def ocr_image_path(path: str, engine: str | None = None) -> str:
    """Run one engine (or ``auto``) on an image path → plain text.

    Tries upright first, then rotates when the text looks sideways or empty.
    """
    name = resolve_engine(engine)
    return ocr_with_orientation(path, _ENGINES[name]["fn"])
