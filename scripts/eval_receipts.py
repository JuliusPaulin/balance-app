#!/usr/bin/env python3
"""Score OCR + receipt parsing against synthetic Finnish fixtures.

    python3 scripts/eval_receipts.py
    python3 scripts/eval_receipts.py --json evals/receipts/last_run.json

OCR accuracy is measured with Apple Vision when available. Off macOS the
script scores parsing only and reports OCR as skipped — the fixtures still
carry expected OCR text so a Mac run is comparable.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Keep any accidental import of config off the real DB.
os.environ.setdefault(
    "SQLITE_PATH",
    str(Path(tempfile.mkdtemp(prefix="balance-receipt-eval-")) / "eval.db"),
)

from services import receipt_ocr, receipt_parse  # noqa: E402


FIXTURES = ROOT / "evals" / "receipts"


def _norm_text(text: str) -> str:
    return " ".join((text or "").lower().split())


def _ocr_score(expected: str, got: str) -> float:
    if not expected.strip():
        return 0.0
    return SequenceMatcher(None, _norm_text(expected), _norm_text(got)).ratio()


def _item_key(name: str) -> str:
    return " ".join((name or "").lower().split())


def _match_items(expected_items, got_items):
    """Pair by normalised name; return precision/recall/price accuracy."""
    exp = {_item_key(i["name"]): i for i in expected_items}
    got = {_item_key(i["name"]): i for i in got_items}
    matched = set(exp) & set(got)
    price_ok = 0
    for key in matched:
        e = receipt_parse.parse_money(exp[key]["total_price"])
        g = receipt_parse.parse_money(got[key]["total_price"])
        if e is not None and g is not None and abs(e - g) <= 0.02:
            price_ok += 1
    precision = len(matched) / len(got) if got else 0.0
    recall = len(matched) / len(exp) if exp else 0.0
    price_acc = price_ok / len(matched) if matched else 0.0
    return {
        "expected": len(exp),
        "got": len(got),
        "matched": len(matched),
        "precision": precision,
        "recall": recall,
        "f1": (2 * precision * recall / (precision + recall)
               if precision + recall else 0.0),
        "price_accuracy": price_acc,
        "missing": sorted(set(exp) - set(got)),
        "extra": sorted(set(got) - set(exp)),
    }


def evaluate_case(entry: dict) -> dict:
    text = (FIXTURES / entry["text"]).read_text(encoding="utf-8")
    expected = json.loads((FIXTURES / entry["expected"]).read_text(encoding="utf-8"))

    ocr = {"available": receipt_ocr.vision_available(), "score": None, "skipped": True}
    ocr_text_used = text
    if ocr["available"]:
        image = FIXTURES / entry["image"]
        try:
            got_ocr = receipt_ocr.ocr_image_path(str(image))
            ocr["score"] = _ocr_score(text, got_ocr)
            ocr["skipped"] = False
            ocr["chars"] = len(got_ocr)
            # Prefer Vision text for the parse score when OCR ran — that is the
            # real pipeline. Fall back to fixture text if Vision returned nothing.
            if got_ocr.strip():
                ocr_text_used = got_ocr
        except Exception as exc:
            ocr["error"] = str(exc)

    parsed = receipt_parse.parse_receipt_heuristic(ocr_text_used)
    items = _match_items(expected.get("items") or [], parsed.get("items") or [])
    meta = {
        "merchant_ok": (parsed.get("merchant") or "").lower()
                       == (expected.get("merchant") or "").lower()
                       or (expected.get("merchant") or "").lower()
                       in (parsed.get("merchant") or "").lower(),
        "date_ok": parsed.get("receipt_date") == expected.get("receipt_date"),
        "total_ok": (
            parsed.get("total") is not None
            and expected.get("total") is not None
            and abs(float(parsed["total"]) - float(expected["total"])) <= 0.02
        ),
    }
    return {
        "id": entry["id"],
        "ocr": ocr,
        "parse": {
            **meta,
            "items": items,
            "parser": parsed.get("parser"),
            "got_total": parsed.get("total"),
            "got_date": parsed.get("receipt_date"),
            "got_merchant": parsed.get("merchant"),
        },
    }


def summarise(results: list[dict]) -> dict:
    n = len(results) or 1
    ocr_scores = [r["ocr"]["score"] for r in results
                  if r["ocr"].get("score") is not None]
    return {
        "cases": len(results),
        "ocr_available": any(r["ocr"]["available"] for r in results),
        "ocr_mean_similarity": (
            sum(ocr_scores) / len(ocr_scores) if ocr_scores else None
        ),
        "merchant_accuracy": sum(r["parse"]["merchant_ok"] for r in results) / n,
        "date_accuracy": sum(r["parse"]["date_ok"] for r in results) / n,
        "total_accuracy": sum(r["parse"]["total_ok"] for r in results) / n,
        "item_precision": sum(r["parse"]["items"]["precision"] for r in results) / n,
        "item_recall": sum(r["parse"]["items"]["recall"] for r in results) / n,
        "item_f1": sum(r["parse"]["items"]["f1"] for r in results) / n,
        "item_price_accuracy": sum(
            r["parse"]["items"]["price_accuracy"] for r in results
        ) / n,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", type=Path, help="Write full results JSON here")
    args = ap.parse_args()

    index = json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))
    results = [evaluate_case(entry) for entry in index]
    summary = summarise(results)

    print("Receipt eval (synthetic Finnish fixtures)")
    print(f"  cases:              {summary['cases']}")
    if summary["ocr_available"]:
        print(f"  OCR similarity:     {summary['ocr_mean_similarity']:.1%}")
    else:
        print("  OCR similarity:     skipped (Apple Vision not available)")
    print(f"  merchant accuracy:  {summary['merchant_accuracy']:.1%}")
    print(f"  date accuracy:      {summary['date_accuracy']:.1%}")
    print(f"  total accuracy:     {summary['total_accuracy']:.1%}")
    print(f"  item precision:     {summary['item_precision']:.1%}")
    print(f"  item recall:        {summary['item_recall']:.1%}")
    print(f"  item F1:            {summary['item_f1']:.1%}")
    print(f"  item price accuracy:{summary['item_price_accuracy']:.1%}")
    print()
    for r in results:
        p = r["parse"]
        print(f"  - {r['id']}: merchant={'ok' if p['merchant_ok'] else 'miss'} "
              f"date={'ok' if p['date_ok'] else 'miss'} "
              f"total={'ok' if p['total_ok'] else 'miss'} "
              f"items F1={p['items']['f1']:.0%}")

    payload = {"summary": summary, "results": results}
    out = args.json or (FIXTURES / "last_run.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"\nWrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
