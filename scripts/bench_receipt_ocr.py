#!/usr/bin/env python3
"""Compare receipt OCR engines on the synthetic Finnish fixtures.

Runs every engine that is available on this machine through the same parse +
scoring path as ``eval_receipts.py``. Writes
``evals/receipts/ocr_bakeoff.json``.

    python3 scripts/bench_receipt_ocr.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault(
    "SQLITE_PATH",
    str(Path(tempfile.mkdtemp(prefix="balance-receipt-bench-")) / "eval.db"),
)

from services import receipt_ocr, receipt_parse  # noqa: E402
from services.receipt_engines import registry as engines  # noqa: E402

FIXTURES = ROOT / "evals" / "receipts"


def _fuzzy_f1(expected_items, got_items, threshold=0.72):
    used = set()
    matched = 0
    for e in expected_items:
        best_i, best_s = None, 0.0
        ek = " ".join((e["name"] or "").lower().split())
        for i, g in enumerate(got_items):
            if i in used:
                continue
            gk = " ".join((g["name"] or "").lower().split())
            score = SequenceMatcher(None, ek, gk).ratio()
            if score > best_s:
                best_s, best_i = score, i
        if best_i is not None and best_s >= threshold:
            used.add(best_i)
            matched += 1
    precision = matched / len(got_items) if got_items else 0.0
    recall = matched / len(expected_items) if expected_items else 0.0
    f1 = (2 * precision * recall / (precision + recall)
          if precision + recall else 0.0)
    return f1


def _score_engine(engine_id: str, index: list) -> dict:
    f1s, totals, dates, secs = [], [], [], []
    per = []
    for entry in index:
        expected = json.loads(
            (FIXTURES / entry["expected"]).read_text(encoding="utf-8")
        )
        image = str(FIXTURES / entry["image"])
        t0 = time.perf_counter()
        text = receipt_ocr.ocr_image_path(image, engine=engine_id)
        dt = time.perf_counter() - t0
        parsed = receipt_parse.parse_receipt_heuristic(text)
        f1 = _fuzzy_f1(expected.get("items") or [], parsed.get("items") or [])
        total_ok = (
            parsed.get("total") is not None
            and abs(float(parsed["total"]) - float(expected["total"])) <= 0.05
        )
        date_ok = parsed.get("receipt_date") == expected.get("receipt_date")
        f1s.append(f1)
        totals.append(total_ok)
        dates.append(date_ok)
        secs.append(dt)
        per.append({
            "id": entry["id"],
            "item_f1": f1,
            "total_ok": total_ok,
            "date_ok": date_ok,
            "seconds": dt,
        })
        print(f"  {entry['id']}: F1={f1:.0%} total="
              f"{'ok' if total_ok else 'miss'} date="
              f"{'ok' if date_ok else 'miss'} {dt:.2f}s")
    n = len(index) or 1
    return {
        "engine": engine_id,
        "item_f1": sum(f1s) / n,
        "total_accuracy": sum(totals) / n,
        "date_accuracy": sum(dates) / n,
        "seconds_per_receipt": sum(secs) / n,
        "cases": per,
    }


def main():
    index = json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))
    print("Available:", engines.available_engines())
    results = []
    for name in engines.available_engines():
        print(f"\n=== {name} ===")
        results.append(_score_engine(name, index))

    out = {
        "host": {
            "platform": __import__("platform").platform(),
            "machine": __import__("platform").machine(),
        },
        "results": results,
        "notes": (
            "Vision only runs on macOS CI. docTR / Surya / PaddleOCR / EasyOCR "
            "(fi) / VLMs are documented in OCR_BAKEOFF.md — not all install on "
            "this host."
        ),
    }
    path = FIXTURES / "ocr_bakeoff.json"
    path.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(f"\nWrote {path}")
    for row in results:
        print(
            f"{row['engine']}: F1={row['item_f1']:.1%} "
            f"total={row['total_accuracy']:.0%} "
            f"date={row['date_accuracy']:.0%} "
            f"{row['seconds_per_receipt']:.2f}s"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
