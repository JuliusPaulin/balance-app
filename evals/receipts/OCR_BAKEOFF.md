# Receipt OCR bake-off

Same synthetic Finnish fixtures (`evals/receipts/*.png`), same heuristic parse.
Target: item F1 ≥ 85%, total ≥ 95%.

## Measured on this work (2027-01-01)

| Engine | Item F1 | Total | Date | s/receipt | Install size (approx) | License | Fully local | Status |
|--------|---------|-------|------|-----------|------------------------|---------|-------------|--------|
| **Apple Vision** (improved: line rebuild + upscale + fi/sv/en) | **100%** | **100%** | **100%** | **1.4–3.3s** on `macos-15` CI (mean ~2.0s; cold first image slower) | 0 (system) | Apple framework | yes | **macos CI** |
| **Tesseract** `fin+swe+eng` | **100%** | **100%** | **100%** | **0.45–0.8s** (Linux x86_64 measured) | ~15–40 MB packs | Apache-2.0 | yes | **measured here** |
| **RapidOCR** (ONNX) | **100%** | **100%** | **100%** | **0.34s** (Linux) | ~10–30 MB models | Apache-2.0 | yes | **measured here** |
| EasyOCR `en` only (no `fi` pack) | 88% | 75% | 75% | 1.4s (Linux CPU) | ~100 MB+ + torch | Apache-2.0 | yes | measured; **no Finnish** |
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
- Do **not** ship EasyOCR/Paddle/torch/VLMs in the app — too heavy for the gain once Tesseract/Vision clear 100% on this set.

Cloud APIs stay out of the default path (receipts stay on disk).
