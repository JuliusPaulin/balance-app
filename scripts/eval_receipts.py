#!/usr/bin/env python3
"""Score receipt OCR + parsing against synthetic Finnish fixtures.

    python3 scripts/eval_receipts.py
    python3 scripts/eval_receipts.py --ocr          # require Apple Vision
    python3 scripts/eval_receipts.py --json out.json

`--ocr` is the one command to run on a Mac: it OCRs the photo-like PNGs with
Apple Vision, then scores character accuracy and end-to-end item F1. Off
macOS (or without the Vision PyObjC binding) OCR is skipped unless `--ocr`
is set, in which case the script exits non-zero and says why.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import tempfile
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault(
    "SQLITE_PATH",
    str(Path(tempfile.mkdtemp(prefix="balance-receipt-eval-")) / "eval.db"),
)

from services import receipt_ocr, receipt_parse  # noqa: E402


FIXTURES = ROOT / "evals" / "receipts"


def _norm_text(text: str) -> str:
    return " ".join((text or "").lower().split())


def _char_accuracy(expected: str, got: str) -> float:
    """1 − CER, with CER = edit distance / max(len(ref), 1), on normalised text."""
    ref, hyp = _norm_text(expected), _norm_text(got)
    if not ref:
        return 0.0
    # Levenshtein; receipts are short so the quadratic table is fine.
    prev = list(range(len(hyp) + 1))
    for i, rc in enumerate(ref, 1):
        cur = [i]
        for j, hc in enumerate(hyp, 1):
            cur.append(min(
                prev[j] + 1,
                cur[j - 1] + 1,
                prev[j - 1] + (rc != hc),
            ))
        prev = cur
    cer = prev[-1] / len(ref)
    return max(0.0, 1.0 - cer)


def _ocr_similarity(expected: str, got: str) -> float:
    if not expected.strip():
        return 0.0
    return SequenceMatcher(None, _norm_text(expected), _norm_text(got)).ratio()


def _item_key(name: str) -> str:
    return " ".join((name or "").lower().split())


def _fuzzy_match_items(expected_items, got_items, threshold=0.72):
    """Pair items by name similarity so OCR typos still count as a hit."""
    exp = list(expected_items)
    got = list(got_items)
    used = set()
    matched = []
    for e in exp:
        best_i, best_s = None, 0.0
        ek = _item_key(e["name"])
        for i, g in enumerate(got):
            if i in used:
                continue
            score = SequenceMatcher(None, ek, _item_key(g["name"])).ratio()
            if score > best_s:
                best_s, best_i = score, i
        if best_i is not None and best_s >= threshold:
            used.add(best_i)
            matched.append((e, got[best_i], best_s))
    precision = len(matched) / len(got) if got else 0.0
    recall = len(matched) / len(exp) if exp else 0.0
    price_ok = 0
    for e, g, _ in matched:
        ep = receipt_parse.parse_money(e["total_price"])
        gp = receipt_parse.parse_money(g["total_price"])
        if ep is not None and gp is not None and abs(ep - gp) <= 0.05:
            price_ok += 1
    return {
        "expected": len(exp),
        "got": len(got),
        "matched": len(matched),
        "precision": precision,
        "recall": recall,
        "f1": (2 * precision * recall / (precision + recall)
               if precision + recall else 0.0),
        "price_accuracy": price_ok / len(matched) if matched else 0.0,
        "pairs": [
            {"expected": e["name"], "got": g["name"], "similarity": s}
            for e, g, s in matched
        ],
    }


def _exact_match_items(expected_items, got_items):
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
    return {
        "expected": len(exp),
        "got": len(got),
        "matched": len(matched),
        "precision": precision,
        "recall": recall,
        "f1": (2 * precision * recall / (precision + recall)
               if precision + recall else 0.0),
        "price_accuracy": price_ok / len(matched) if matched else 0.0,
        "missing": sorted(set(exp) - set(got)),
        "extra": sorted(set(got) - set(exp)),
    }


def _field_ok(parsed, expected):
    merchant = (parsed.get("merchant") or "").lower()
    want = (expected.get("merchant") or "").lower()
    # null/empty expected merchant (email order screenshots) is a pass —
    # there is nothing to match, not a miss.
    if want:
        merchant_ok = bool(
            merchant == want or want in merchant or merchant in want
        )
    else:
        merchant_ok = not merchant
    return {
        "merchant_ok": merchant_ok,
        "date_ok": parsed.get("receipt_date") == expected.get("receipt_date"),
        "total_ok": (
            parsed.get("total") is not None
            and expected.get("total") is not None
            and abs(float(parsed["total"]) - float(expected["total"])) <= 0.05
        ),
    }


def evaluate_text_parse(entry: dict) -> dict:
    """Heuristic parse of the ground-truth OCR text (no camera)."""
    text = (FIXTURES / entry["text"]).read_text(encoding="utf-8")
    expected = json.loads((FIXTURES / entry["expected"]).read_text(encoding="utf-8"))
    parsed = receipt_parse.parse_receipt_heuristic(text)
    items = _exact_match_items(expected.get("items") or [], parsed.get("items") or [])
    return {
        "id": entry["id"],
        "parse": {
            **_field_ok(parsed, expected),
            "items": items,
            "got_total": parsed.get("total"),
            "got_date": parsed.get("receipt_date"),
            "got_merchant": parsed.get("merchant"),
        },
    }


def evaluate_image_ocr(entry: dict, engine: str | None = None) -> dict:
    """OCR on the photo-like PNG, then heuristic parse of that text."""
    import time
    text = (FIXTURES / entry["text"]).read_text(encoding="utf-8")
    expected = json.loads((FIXTURES / entry["expected"]).read_text(encoding="utf-8"))
    image = FIXTURES / entry["image"]
    t0 = time.perf_counter()
    got_ocr = receipt_ocr.ocr_image_path(str(image), engine=engine)
    seconds = time.perf_counter() - t0
    parsed = receipt_parse.parse_receipt_heuristic(got_ocr)
    items = _fuzzy_match_items(expected.get("items") or [], parsed.get("items") or [])
    return {
        "id": entry["id"],
        "ocr": {
            "char_accuracy": _char_accuracy(text, got_ocr),
            "similarity": _ocr_similarity(text, got_ocr),
            "chars_expected": len(_norm_text(text)),
            "chars_got": len(_norm_text(got_ocr)),
            "seconds": seconds,
            "text": got_ocr,
        },
        "e2e": {
            **_field_ok(parsed, expected),
            "items": items,
            "got_total": parsed.get("total"),
            "got_date": parsed.get("receipt_date"),
            "got_merchant": parsed.get("merchant"),
        },
    }


def _mean(rows, path):
    vals = []
    for row in rows:
        cur = row
        for key in path:
            cur = cur[key]
        vals.append(cur)
    return sum(vals) / len(vals) if vals else None


def summarise_text(results):
    n = len(results) or 1
    return {
        "cases": len(results),
        "merchant_accuracy": sum(r["parse"]["merchant_ok"] for r in results) / n,
        "date_accuracy": sum(r["parse"]["date_ok"] for r in results) / n,
        "total_accuracy": sum(r["parse"]["total_ok"] for r in results) / n,
        "item_f1": sum(r["parse"]["items"]["f1"] for r in results) / n,
        "item_price_accuracy": sum(
            r["parse"]["items"]["price_accuracy"] for r in results) / n,
    }


def summarise_ocr(results):
    n = len(results) or 1
    return {
        "cases": len(results),
        "ocr_char_accuracy": _mean(results, ("ocr", "char_accuracy")),
        "ocr_similarity": _mean(results, ("ocr", "similarity")),
        "field_merchant": sum(r["e2e"]["merchant_ok"] for r in results) / n,
        "field_date": sum(r["e2e"]["date_ok"] for r in results) / n,
        "field_total": sum(r["e2e"]["total_ok"] for r in results) / n,
        "e2e_item_f1": sum(r["e2e"]["items"]["f1"] for r in results) / n,
        "e2e_item_price_accuracy": sum(
            r["e2e"]["items"]["price_accuracy"] for r in results) / n,
    }


def ocr_skip_reason(engine: str | None = None) -> str | None:
    """When ``--ocr`` is set, require the named engine (default: vision on Mac)."""
    want = (engine or "vision").strip().lower()
    if want == "auto":
        try:
            receipt_ocr.resolve_engine("auto")
            return None
        except receipt_ocr.OcrUnavailable as exc:
            return str(exc)
    if want == "vision":
        if platform.system() != "Darwin":
            return (
                f"Apple Vision OCR needs macOS; this machine is {platform.system()}."
            )
        if not receipt_ocr.vision_available():
            return "receipt_ocr.vision_available() is False on this Mac."
        return None
    try:
        receipt_ocr.resolve_engine(want)
        return None
    except receipt_ocr.OcrUnavailable as exc:
        return str(exc)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", type=Path, help="Write full results JSON here")
    ap.add_argument("--ocr", action="store_true",
                    help="Require image OCR of the PNG fixtures")
    ap.add_argument("--engine", default="vision",
                    help="OCR engine for --ocr (default: vision; or auto/tesseract/rapidocr)")
    ap.add_argument("--min-item-f1", type=float, default=None,
                    help="With --ocr, exit 1 if e2e item F1 is below this")
    ap.add_argument("--min-total", type=float, default=None,
                    help="With --ocr, exit 1 if field total accuracy is below this")
    ap.add_argument("--min-date", type=float, default=None,
                    help="With --ocr, exit 1 if field date accuracy is below this")
    args = ap.parse_args()

    index = json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))
    text_results = [evaluate_text_parse(entry) for entry in index]
    text_summary = summarise_text(text_results)

    print("Receipt eval (synthetic Finnish fixtures)")
    print("Text parse (ground-truth OCR text, heuristic):")
    print(f"  cases:              {text_summary['cases']}")
    print(f"  merchant accuracy:  {text_summary['merchant_accuracy']:.1%}")
    print(f"  date accuracy:      {text_summary['date_accuracy']:.1%}")
    print(f"  total accuracy:     {text_summary['total_accuracy']:.1%}")
    print(f"  item F1:            {text_summary['item_f1']:.1%}")
    print(f"  item price accuracy:{text_summary['item_price_accuracy']:.1%}")

    if args.ocr:
        engine = args.engine
        skip = ocr_skip_reason(engine)
    else:
        # Casually run image OCR when any engine is already available.
        try:
            receipt_ocr.resolve_engine("auto")
            engine, skip = "auto", None
        except receipt_ocr.OcrUnavailable as exc:
            engine, skip = None, str(exc)

    ocr_results = []
    ocr_summary = None
    if skip is None and engine is not None:
        resolved = receipt_ocr.resolve_engine(engine)
        print(f"\nImage OCR ({resolved} on photo-like PNGs):")
        ocr_results = [
            evaluate_image_ocr(entry, engine=resolved) for entry in index
        ]
        ocr_summary = summarise_ocr(ocr_results)
        print(f"  engine:             {resolved}")
        print(f"  char accuracy:      {ocr_summary['ocr_char_accuracy']:.1%}")
        print(f"  OCR similarity:     {ocr_summary['ocr_similarity']:.1%}")
        print(f"  field merchant:     {ocr_summary['field_merchant']:.1%}")
        print(f"  field date:         {ocr_summary['field_date']:.1%}")
        print(f"  field total:        {ocr_summary['field_total']:.1%}")
        print(f"  e2e item F1:        {ocr_summary['e2e_item_f1']:.1%}")
        print(f"  e2e price accuracy: {ocr_summary['e2e_item_price_accuracy']:.1%}")
        mean_s = sum(r["ocr"]["seconds"] for r in ocr_results) / len(ocr_results)
        print(f"  seconds / receipt:  {mean_s:.2f}")
        print()
        for r in ocr_results:
            e = r["e2e"]
            print(f"  - {r['id']}: char={r['ocr']['char_accuracy']:.0%} "
                  f"merchant={'ok' if e['merchant_ok'] else 'miss'} "
                  f"date={'ok' if e['date_ok'] else 'miss'} "
                  f"total={'ok' if e['total_ok'] else 'miss'} "
                  f"items F1={e['items']['f1']:.0%} "
                  f"({r['ocr']['seconds']:.2f}s)")
    else:
        print(f"\nImage OCR: skipped — {skip}")
        if args.ocr:
            print("Pass --ocr with an available engine "
                  "(vision on Mac, or tesseract/rapidocr).", file=sys.stderr)
            return 2

    payload = {
        "text_summary": text_summary,
        "text_results": text_results,
        "ocr_skip_reason": skip,
        "ocr_engine": (
            receipt_ocr.resolve_engine(engine) if skip is None else None
        ),
        "ocr_summary": ocr_summary,
        "ocr_results": [
            {**r, "ocr": {k: v for k, v in r["ocr"].items() if k != "text"},
             "ocr_text": r["ocr"].get("text")}
            for r in ocr_results
        ],
    }
    out = args.json or (FIXTURES / "last_run.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                   encoding="utf-8")
    print(f"\nWrote {out}")

    if args.ocr and ocr_summary is not None:
        # Defaults match the receipts quality bar when flags are omitted but
        # --ocr is set: CI passes the explicit floors so a regression fails loud.
        min_f1 = 0.95 if args.min_item_f1 is None else args.min_item_f1
        min_total = 0.95 if args.min_total is None else args.min_total
        min_date = 0.95 if args.min_date is None else args.min_date
        f1 = ocr_summary["e2e_item_f1"] or 0.0
        tot = ocr_summary["field_total"] or 0.0
        date_acc = ocr_summary["field_date"] or 0.0
        if f1 < min_f1 or tot < min_total or date_acc < min_date:
            print(
                f"Below OCR target: item F1 {f1:.1%} (need ≥ {min_f1:.0%}), "
                f"total {tot:.1%} (need ≥ {min_total:.0%}), "
                f"date {date_acc:.1%} (need ≥ {min_date:.0%})",
                file=sys.stderr,
            )
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
