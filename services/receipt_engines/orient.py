"""Auto-rotation and dark-mode prep shared by OCR engines.

Phone photos of receipts are often sideways (warranty slips, long thermal
rolls) and email screenshots are often dark-mode. Trying four orientations and
inverting a near-black frame is cheaper than asking the user to retake.

Pillow is imported lazily so importing the OCR registry (and thus the Flask
app) does not require Pillow on machines that only ever feed plain text.
"""

from __future__ import annotations

import os
import re
import tempfile


_SCORE_WORDS = re.compile(
    r"(?i)\b(yhteens[aäãá]|summa|total|loppusumma|lidl|prisma|alko|"
    r"k-market|k-supermarket|s-market|pantti|pullopantti|eur|osto|"
    r"takuu|toimitus)\b"
)
_MONEY = re.compile(r"\d{1,4}[.,]\d{2}")


def prepare_image(im):
    """RGB image, inverted when the frame is clearly a dark-mode screenshot."""
    from PIL import ImageOps

    rgb = im.convert("RGB")
    grey = rgb.convert("L")
    # Sample a coarse grid — full mean on a tall slip is fine, but keep it
    # cheap anyway.
    w, h = grey.size
    step = max(1, min(w, h) // 80)
    samples = []
    px = grey.load()
    for y in range(0, h, step):
        for x in range(0, w, step):
            samples.append(px[x, y])
    if samples and (sum(samples) / len(samples)) < 90:
        rgb = ImageOps.invert(rgb)
    return rgb


def score_ocr_text(text: str) -> float:
    """Higher is better. Favours Finnish receipt keywords and money tokens."""
    if not text or not text.strip():
        return -1.0
    words = len(_SCORE_WORDS.findall(text))
    money = len(_MONEY.findall(text))
    # Penalise near-empty OCR and pure glyph soup (rotated text).
    letters = sum(1 for c in text if c.isalpha())
    return words * 3.0 + money * 1.5 + min(letters, 400) * 0.01


def ocr_with_orientation(path: str, engine_fn) -> str:
    """Run ``engine_fn(path)`` on the best of 0/90/180/270° when needed."""
    # Fast path: score upright first; only rotate when it looks wrong.
    best_text = engine_fn(path) or ""
    best_score = score_ocr_text(best_text)
    if best_score >= 12:
        return best_text

    try:
        from PIL import Image
        base = Image.open(path)
    except Exception:
        return best_text

    prepared = prepare_image(base)
    # Also try the prepared (possibly inverted) upright frame.
    for angle in (0, 90, 270, 180):
        if angle == 0 and prepared is base:
            continue
        rotated = prepared if angle == 0 else prepared.rotate(
            angle, expand=True, fillcolor=(255, 255, 255)
        )
        fd, tmp = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            rotated.save(tmp, format="PNG")
            text = engine_fn(tmp) or ""
        except Exception:
            text = ""
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        score = score_ocr_text(text)
        # Slight preference for less rotation when scores tie.
        score -= {0: 0, 90: 0.2, 270: 0.2, 180: 0.4}.get(angle, 0)
        if score > best_score:
            best_score = score
            best_text = text
        if best_score >= 20:
            break
    return best_text
