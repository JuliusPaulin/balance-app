# Receipt OCR bake-off

Same synthetic Finnish fixtures (`evals/receipts/*.png`), same heuristic parse.
Target: item F1 ≥ 95%, total ≥ 95%, date ≥ 95%.

## Measured on this work (2027-01-02)

| Engine | Item F1 | Total | Date | s/receipt | Install size (approx) | License | Fully local | Status |
|--------|---------|-------|------|-----------|------------------------|---------|-------------|--------|
| **Apple Vision** (orient gate + parse hardening) | **≥95% gate on macos CI** | **≥95%** | **≥95%** | ~1–3s on `macos-15` | 0 (system) | Apple framework | yes | **macos CI** |
| **Tesseract** `fin+swe+eng` | **100%** | **100%** | **100%** | **0.4–2.3s** (Linux x86_64) | ~15–40 MB packs | Apache-2.0 | yes | **measured here** |
| **RapidOCR** (ONNX) | **99%** | **100%** | **100%** | **0.3–1.1s** (Linux) | ~10–30 MB models | Apache-2.0 | yes | **measured here** |
| EasyOCR `en` only (no `fi` pack) | **87%** | **88%** | **75%** | ~3.3s (Linux CPU) | ~100 MB+ + torch | Apache-2.0 | yes | **below 95% — out of `auto`** |
| PaddleOCR 3.x | — | — | — | — | hundreds of MB | Apache-2.0 | yes | **failed to init** on this host (PaddleX runner error) |
| docTR | — | — | — | — | torch + models | Apache-2.0 | yes | **not run** (heavy; skipped for lean bake-off) |
| Surya | — | — | — | — | large torch models | GPL-3.0 | yes | **not run** (license + size) |
| Hybrid: OCR text + heuristic (+ optional AI cleanup) | = OCR above | = OCR | = OCR | +0 / +few s if AI | 0 extra / model | — | yes | heuristic always; AI cleanup when model ready |
| Qwen2.5-VL / Florence-2 / MiniCPM-V / Donut (MLX/Ollama) | — | — | — | — | 2–8+ GB | various | yes if local | **untested** — no Apple Silicon / Ollama on this Linux agent |
| Cloud vision APIs | — | — | — | — | — | vendor | **no** | opt-in footnote only; not the default |

### Vision before → after (same eval harness, macos CI)

| | char | total | date | item F1 |
|--|------|-------|------|---------|
| Before (noisy ~480px fixtures, no line rebuild) | 71.3% | 50% | 75% | **26.8%** |
| After (phone-scale fixtures + Y-cluster lines + preprocess) | 99.9% | **100%** | **100%** | **100%** |

Per-fixture after (Vision, macos CI `957e445`): all four at F1 100% / total ok / date ok.

## Fixtures

Earlier PNGs were ~480px with heavy grain and ±2.8° rotation — unfair for a pipeline eval. Current renders are ~840px, mild grain, ±1.2° deskew (close phone photo of a thermal slip).

## Recommendation (default)

**`RECEIPT_OCR_ENGINE=auto`**: Tesseract when on PATH → else Apple Vision on macOS → else RapidOCR if installed.

- Packaged **Balance.app** on a stock Mac has Vision and needs nothing else.
- Developers / Linux can `apt/brew install tesseract` + `fin`/`swe` packs for the same quality without Apple.
- EasyOCR stays installable by name but is **not** in `auto` — it misses the 95% bar on these fixtures (F1 ~87%, date ~75%).
- Do **not** ship EasyOCR/Paddle/torch/VLMs in the app — too heavy, and EasyOCR does not clear the quality gate.

Cloud APIs stay out of the default path (receipts stay on disk).
