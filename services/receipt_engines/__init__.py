"""Pluggable receipt OCR engines.

Each engine turns an image path into plain text. Parsing stays in
``receipt_parse`` so engines are scored on the same fixture set.

Built-ins
---------
* ``tesseract`` — local Tesseract with ``fin+swe+eng`` (best quality so far)
* ``vision`` — Apple Vision on macOS (zero install; always the Mac fallback)
* ``rapidocr`` — optional ONNX RapidOCR if ``rapidocr-onnxruntime`` is installed
* ``easyocr`` — optional EasyOCR (manual only; below the 95% fixture bar)

``auto`` (the default) picks the first available engine in that order. Every
engine path also tries upright → rotated orientations when the first pass
looks empty or sideways. Override with ``RECEIPT_OCR_ENGINE`` or
``ocr_image_path(..., engine=...)``.
"""

from __future__ import annotations

from .registry import (
    available_engines,
    describe_engines,
    ocr_image_path,
    resolve_engine,
)

__all__ = [
    "available_engines",
    "describe_engines",
    "ocr_image_path",
    "resolve_engine",
]
