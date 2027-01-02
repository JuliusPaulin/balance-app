"""Optional EasyOCR engine — heavy, local, last resort after RapidOCR."""

from __future__ import annotations

_READER = None


def available() -> bool:
    try:
        import easyocr  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except Exception:
        return False


def ocr_image_path(path: str) -> str:
    if not available():
        raise RuntimeError(
            "EasyOCR is not installed (`pip install easyocr`)."
        )
    import numpy as np
    from PIL import Image

    global _READER
    if _READER is None:
        import easyocr
        # EasyOCR has no dedicated Finnish pack; Latin ``en`` still reads
        # Finnish receipts (digits, YHTEENSÄ-ish tokens, product names).
        _READER = easyocr.Reader(["en"], gpu=False, verbose=False)

    im = Image.open(path).convert("RGB")
    arr = np.asarray(im)
    rows = _READER.readtext(arr, detail=1, paragraph=False)
    # Sort top→bottom, left→right then rebuild lines by Y proximity.
    boxes = []
    for (pts, text, _conf) in rows or []:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        boxes.append({
            "text": (text or "").strip(),
            "x": min(xs),
            "y": min(ys),
            "w": max(xs) - min(xs),
            "h": max(ys) - min(ys),
        })
    boxes = [b for b in boxes if b["text"]]
    if not boxes:
        return ""
    boxes.sort(key=lambda b: (b["y"], b["x"]))
    lines = []
    cur = [boxes[0]]
    for b in boxes[1:]:
        prev = cur[-1]
        same = abs(b["y"] - prev["y"]) <= max(prev["h"], b["h"]) * 0.6
        if same:
            cur.append(b)
        else:
            cur.sort(key=lambda x: x["x"])
            lines.append(" ".join(x["text"] for x in cur))
            cur = [b]
    cur.sort(key=lambda x: x["x"])
    lines.append(" ".join(x["text"] for x in cur))
    return "\n".join(lines)
