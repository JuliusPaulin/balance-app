# Receipt eval fixtures

Synthetic Finnish grocery receipts (K-Market, S-Market, Lidl, Prisma). No real
personal data. PNGs are photo-like renders from
`scripts/render_receipt_fixtures.py`: monospace thermal type at ~900–1100 px
wide, light paper grain, mild blur, ±1.2° deskew. They are meant to look like a
close phone photo of a slip — not a 480 px noisy thumbnail (the first render
was unfairly hard and measured thumbnail OCR more than the pipeline).

```
python3 scripts/eval_receipts.py              # text parse; OCR if Vision is up
python3 scripts/eval_receipts.py --ocr        # Mac: require Apple Vision OCR
```

On macOS this scores Vision character accuracy, field accuracy (merchant /
date / total) and end-to-end item F1 from the images. `--ocr` exits non-zero
below item F1 85% or total 95%. Linux CI scores the heuristic parser on the
ground-truth text only; the macOS build job runs `--ocr`.
