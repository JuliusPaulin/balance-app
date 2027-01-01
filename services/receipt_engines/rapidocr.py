"""Optional RapidOCR (ONNX) engine — Apache-2.0, no Apple dependency."""

from __future__ import annotations


def available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
    except Exception:
        return False
    return True


_reader = None


def _get_reader():
    global _reader
    if _reader is None:
        from rapidocr_onnxruntime import RapidOCR
        _reader = RapidOCR()
    return _reader


def ocr_image_path(path: str) -> str:
    if not available():
        raise RuntimeError(
            "RapidOCR is not installed. pip install rapidocr-onnxruntime"
        )
    result, _ = _get_reader()(path)
    if not result:
        return ""
    rows = []
    for box, txt, _score in result:
        ys = sum(p[1] for p in box) / 4.0
        xs = min(p[0] for p in box)
        rows.append((ys, xs, txt))
    rows.sort()
    out = []
    cur = None
    for ys, xs, txt in rows:
        if cur and abs(ys - cur[0]) < 18:
            cur[1].append((xs, txt))
        else:
            if cur:
                out.append(" ".join(t for _, t in sorted(cur[1])))
            cur = [ys, [(xs, txt)]]
    if cur:
        out.append(" ".join(t for _, t in sorted(cur[1])))
    return "\n".join(out)
