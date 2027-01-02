#!/usr/bin/env python3
"""Render photo-like PNG receipts from the synthetic .txt fixtures.

Phone-photo realism without stacking the deck against OCR: readable type at
≥900 px wide, mild paper grain, very light blur, and a small deskew. The first
fixtures were ~480 px with heavy noise and ±2.8° rotation — Vision's accurate
path dropped to ~57–85% character accuracy on those, which is unfair for a
synthetic eval meant to measure the pipeline, not punish thumbnail resolution.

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


def render_receipt(text: str, seed: int, *, dark: bool = False,
                   rotate: int = 0) -> Image.Image:
    rng = random.Random(seed)
    # ~40 px glyphs → ~900–1100 px wide receipts after padding; comparable to a
    # close phone photo of a thermal slip, not a thumbnail.
    font = _font(40)
    lines = text.splitlines() or [""]
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    widths = []
    heights = []
    for line in lines:
        box = probe.textbbox((0, 0), line or " ", font=font)
        widths.append(box[2] - box[0])
        heights.append(box[3] - box[1])
    line_h = max(heights) + 14
    pad_x, pad_y = 56, 64
    width = max(widths) + pad_x * 2
    height = pad_y * 2 + line_h * len(lines)

    if dark:
        paper = (18, 18, 20)
        ink = (230, 232, 235)
    else:
        paper = (246, 241, 230)
        ink = (28, 26, 24)
    img = Image.new("RGB", (width, height), paper)
    draw = ImageDraw.Draw(img)
    y = pad_y
    for line in lines:
        shade = rng.randint(-4, 6)
        color = tuple(max(0, min(255, c + shade)) for c in ink)
        draw.text((pad_x, y), line, fill=color, font=font)
        y += line_h

    # Light paper grain — enough to look like a photo, not enough to eat commas.
    px = img.load()
    for _ in range(width * height // 55):
        x = rng.randrange(width)
        yy = rng.randrange(height)
        n = rng.randint(-10, 8)
        r, g, b = px[x, yy]
        px[x, yy] = (
            max(0, min(255, r + n)),
            max(0, min(255, g + n)),
            max(0, min(255, b + n)),
        )

    img = img.filter(ImageFilter.GaussianBlur(radius=0.2))
    angle = rng.uniform(-1.2, 1.2)
    img = img.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=paper)
    if rotate:
        img = img.rotate(int(rotate), expand=True, fillcolor=paper)
    return img


def main():
    import json

    index_path = FIXTURES / "index.json"
    meta = {}
    if index_path.is_file():
        for entry in json.loads(index_path.read_text(encoding="utf-8")):
            meta[entry["text"]] = entry

    for i, path in enumerate(sorted(FIXTURES.glob("*.txt"))):
        text = path.read_text(encoding="utf-8")
        info = meta.get(path.name, {})
        img = render_receipt(
            text,
            seed=1000 + i,
            dark=info.get("style") == "dark",
            rotate=int(info.get("rotate") or 0),
        )
        out = path.with_suffix(".png")
        img.save(out, format="PNG")
        print(f"wrote {out.name} {img.size[0]}x{img.size[1]}")


if __name__ == "__main__":
    main()
