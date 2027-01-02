"""Auto-rotation and dark-mode prep shared by OCR engines.

Phone photos of receipts are often sideways (warranty slips, long thermal
rolls) and email screenshots are often dark-mode. Trying four orientations and
inverting a near-black frame is cheaper than asking the user to retake.

Pillow is required for rotation. It is a declared runtime dependency — without
it the Vision path used to return the first (sideways) OCR silently and the
macOS eval collapsed to 25% character accuracy on rotated fixtures.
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
_TOTAL_HINT = re.compile(
    r"(?i)\b(yhteens[aäãá]|summa|total|loppusumma)\b"
)
_MONEY = re.compile(r"\d{1,4}[.,]\d{2}")

# Angles tried after an incomplete first pass (Pillow counter-clockwise).
_ROTATION_ANGLES = (0, 90, 270, 180)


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
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    bonus = 4.0 if _TOTAL_HINT.search(text) else 0.0
    # Multi-line structure beats a sideways collapse that still finds
    # "YHTEENSÄ" and a couple of amounts in one long jumble.
    line_bonus = min(len(lines), 12) * 0.8
    structured_total = 0.0
    for ln in lines:
        if _TOTAL_HINT.search(ln) and _MONEY.search(ln):
            structured_total = 5.0
            break
    return (words * 3.0 + money * 1.5 + min(letters, 400) * 0.01
            + bonus + line_bonus + structured_total)


def _looks_complete_receipt(text: str) -> bool:
    """True only when a till total is readable in a real receipt layout.

    Sideways Vision often still hits a merchant name, ``YHTEENSÄ``, and a
    couple of amounts while collapsing the slip into one or two long lines —
    that must not short-circuit orientation search.
    """
    if not text:
        return False
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 4 or len(_MONEY.findall(text)) < 1:
        return False
    for i, ln in enumerate(lines):
        if not _TOTAL_HINT.search(ln):
            continue
        if _MONEY.search(ln):
            return True
        # Label alone on a short line, amount on the next ("YHTEENSÄ" / "12,50").
        if len(ln) <= 24 and i + 1 < len(lines) and _MONEY.search(lines[i + 1]):
            return True
    return False


def pick_best_ocr_candidate(candidates: list[tuple[str, float, int | None]]) -> str:
    """Choose the best ``(text, score, angle)`` from orientation trials.

    Prefers a complete receipt layout over a higher-scoring sideways jumble.
    ``angle`` may be ``None`` for the initial upright pass.
    """
    if not candidates:
        return ""
    ranked = []
    for text, score, angle in candidates:
        complete = _looks_complete_receipt(text)
        # Completeness outranks raw keyword score — sideways Vision can still
        # rack up merchant + money hits in one long line.
        key = (
            1 if complete else 0,
            score - {None: 0, 0: 0, 90: 0.2, 270: 0.2, 180: 0.4}.get(angle, 0),
        )
        ranked.append((key, text))
    ranked.sort(key=lambda row: row[0], reverse=True)
    return ranked[0][1]


def ocr_with_orientation(path: str, engine_fn) -> str:
    """Run ``engine_fn(path)`` on the best of 0/90/180/270° when needed."""
    best_text = engine_fn(path) or ""
    best_score = score_ocr_text(best_text)
    if _looks_complete_receipt(best_text) and best_score >= 12:
        return best_text

    try:
        from PIL import Image
    except ImportError as exc:
        # Upright receipts can still OCR; sideways ones need Pillow to rotate.
        if _looks_complete_receipt(best_text):
            return best_text
        raise RuntimeError(
            "Pillow is required for receipt auto-rotation. "
            "Install it with `pip install Pillow`."
        ) from exc

    try:
        base = Image.open(path)
    except Exception:
        return best_text

    prepared = prepare_image(base)
    candidates: list[tuple[str, float, int | None]] = [
        (best_text, best_score, None),
    ]
    # Try prepared upright plus the three rotations; pick the best score.
    for angle in _ROTATION_ANGLES:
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
        if _looks_complete_receipt(text):
            score += 6.0
        candidates.append((text, score, angle))
        # Keep a running best for the early-break below.
        if score > best_score:
            best_score = score
            best_text = text
        if _looks_complete_receipt(best_text) and best_score >= 20:
            break
    return pick_best_ocr_candidate(candidates)
