#!/usr/bin/env python3
"""Render photo-like PNG receipts from the synthetic .txt fixtures.

Slight rotation, thermal-receipt monospace, paper grain and light noise.
Deterministic so the committed PNGs can be regenerated.

    python3 scripts/render_receipt_fixtures.py
"""

from __future__ import annotations

import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "evals" / "receipts"

_FONTS = (
    "/System/Library/Fonts/Supplemental/Courier New.ttf",
    "/Library/Fonts/Courier New.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
)


def _font(size: int):
    for path in _FONTS:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def render_receipt(text: str, seed: int) -> Image.Image:
    rng = random.Random(seed)
    font = _font(22)
    lines = text.splitlines() or [""]
    # Measure with a dummy draw.
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    widths = []
    heights = []
    for line in lines:
        box = probe.textbbox((0, 0), line or " ", font=font)
        widths.append(box[2] - box[0])
        heights.append(box[3] - box[1])
    line_h = max(heights) + 8
    pad_x, pad_y = 36, 40
    width = max(widths) + pad_x * 2
    height = pad_y * 2 + line_h * len(lines)

    paper = (246, 241, 230)
    ink = (28, 26, 24)
    img = Image.new("RGB", (width, height), paper)
    draw = ImageDraw.Draw(img)
    y = pad_y
    for line in lines:
        # Thermal fade: slightly uneven darkness.
        shade = rng.randint(-8, 10)
        color = tuple(max(0, min(255, c + shade)) for c in ink)
        draw.text((pad_x, y), line, fill=color, font=font)
        y += line_h

    # Paper grain + speckle.
    px = img.load()
    for _ in range(width * height // 18):
        x = rng.randrange(width)
        yy = rng.randrange(height)
        n = rng.randint(-18, 14)
        r, g, b = px[x, yy]
        px[x, yy] = (
            max(0, min(255, r + n)),
            max(0, min(255, g + n)),
            max(0, min(255, b + n)),
        )

    img = img.filter(ImageFilter.GaussianBlur(radius=0.45))
    angle = rng.uniform(-2.8, 2.8)
    img = img.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=paper)
    return img


def main():
    for i, path in enumerate(sorted(FIXTURES.glob("*.txt"))):
        text = path.read_text(encoding="utf-8")
        img = render_receipt(text, seed=1000 + i)
        out = path.with_suffix(".png")
        img.save(out, format="PNG")
        print(f"wrote {out.name} {img.size[0]}x{img.size[1]}")


if __name__ == "__main__":
    main()
