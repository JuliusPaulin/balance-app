# Receipt eval fixtures

Synthetic Finnish grocery receipts (K-Market, S-Market, Lidl, Prisma). No real
personal data. PNGs are photo-like renders (thermal font, slight rotation, noise)
from `scripts/render_receipt_fixtures.py`.

```
python3 scripts/eval_receipts.py              # text parse; OCR if Vision is up
python3 scripts/eval_receipts.py --ocr        # Mac: require Apple Vision OCR
```

On macOS this scores Vision character accuracy, field accuracy (merchant /
date / total) and end-to-end item F1 from the images. Linux CI scores the
heuristic parser on the ground-truth text only; the macOS build job runs
`--ocr`.
