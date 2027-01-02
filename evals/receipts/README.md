# Receipt eval fixtures

Synthetic Finnish grocery receipts (K-Market, S-Market, Lidl, Prisma). No real
personal data. PNGs are photo-like renders from
`scripts/render_receipt_fixtures.py`: monospace thermal type at ~900–1100 px
wide, light paper grain, mild blur, ±1.2° deskew. They are meant to look like a
close phone photo of a slip — not a 480 px noisy thumbnail (the first render
was unfairly hard and measured thumbnail OCR more than the pipeline).

```
python3 scripts/eval_receipts.py              # text parse; OCR if an engine is up
python3 scripts/eval_receipts.py --ocr --engine vision   # Mac: require Vision
python3 scripts/bench_receipt_ocr.py          # compare every available engine
```

See `OCR_BAKEOFF.md` for the multi-engine comparison. `--ocr` exits non-zero
below item F1 95%, total 95%, or date 95%. Linux CI scores the heuristic parser
on the ground-truth text; the macOS build job runs Vision via `--engine vision`.
Default runtime engine is `RECEIPT_OCR_ENGINE=auto` (Tesseract → Vision → RapidOCR).
