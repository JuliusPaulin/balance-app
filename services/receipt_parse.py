"""Turn receipt OCR text into structured line items.

Two paths share one result shape:

* :func:`parse_receipt_heuristic` — deterministic Finnish grocery layout
  (K-Ruoka / S-kauppa / Lidl style). Always available; what the tests and the
  eval hold to.
* :func:`parse_receipt_with_ai` — Balance AI when the local model is already
  running. Falls back to the heuristic on any failure.

The route calls :func:`parse_receipt_text`, which prefers AI when ready and
otherwise uses the heuristic. OCR and parse stay separate so the eval can
score each on its own.
"""

from __future__ import annotations

import json
import re
from datetime import date


_MONEY = r"(\d{1,4}(?:[.,]\d{2}))"
_SKIP_LINE = re.compile(
    r"(?i)^(yhteens[aä]|summa|total|kortti|card|visa|mastercard|käteis|"
    r"käteinen|debit|credit|alv|vat|veroton|vero|säästit|bonus|"
    r"kiitos|thank|huom|www\.|puh\.|tel\.|iban|bic|y-tunnus|"
    r"kuvaus|kpl\s+a-hinta|-------|\*+|=+)"
)
_DATE_PATTERNS = (
    re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b"),
    re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),
    re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"),
)
_MERCHANT_HINTS = (
    ("k-market", "K-Market"),
    ("k-citymarket", "K-Citymarket"),
    ("k-supermarket", "K-Supermarket"),
    ("k-ruoka", "K-Ruoka"),
    ("s-market", "S-Market"),
    ("prisma", "Prisma"),
    ("alepa", "Alepa"),
    ("sale ", "Sale"),
    ("lidl", "Lidl"),
)


def parse_money(value) -> float | None:
    """Finnish/EU amount → float. Accepts ``1,99``, ``1.99``, ``12,50``."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return round(float(value), 2)
    s = str(value).strip().replace("\u00a0", "").replace(" ", "")
    s = s.replace("€", "").replace("EUR", "").replace("eur", "")
    if not s:
        return None
    if "," in s and "." in s:
        # 1.234,56 → thousands dot
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def _iso_date(y, m, d):
    try:
        return date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return None


def extract_date(text: str) -> str | None:
    for pat in _DATE_PATTERNS:
        m = pat.search(text)
        if not m:
            continue
        g = m.groups()
        if len(g[0]) == 4:
            return _iso_date(g[0], g[1], g[2])
        return _iso_date(g[2], g[1], g[0])
    return None


def extract_merchant(text: str) -> str | None:
    lower = text.lower()
    for needle, label in _MERCHANT_HINTS:
        if needle in lower:
            return label
    # First non-empty, non-noise line as a weak fallback.
    for line in text.splitlines():
        s = line.strip()
        if len(s) < 3 or _SKIP_LINE.match(s) or parse_money(s) is not None:
            continue
        if re.search(r"\d", s) and not re.search(r"[A-Za-zÅÄÖåäö]", s):
            continue
        return s[:80]
    return None


def extract_total(text: str) -> float | None:
    """Prefer an explicit YHTEENSÄ / SUMMA line; else the last money-looking total."""
    for line in text.splitlines():
        if re.search(r"(?i)yhteens[aä]|summa|total\b", line):
            amounts = [parse_money(m) for m in re.findall(_MONEY, line)]
            amounts = [a for a in amounts if a is not None]
            if amounts:
                return amounts[-1]
    # Fallback: largest amount on the receipt under 2000 € (guards barcodes).
    amounts = [parse_money(m) for m in re.findall(_MONEY, text)]
    amounts = [a for a in amounts if a is not None and a < 2000]
    return max(amounts) if amounts else None


# "2 kpl x 1,25" / "0,312 kg x 1,99" — optionally followed by a line total.
_QTY_UNIT = re.compile(
    rf"(?P<qty>\d+(?:[.,]\d+)?)\s*(?:kpl|kg|g|l|ltr|litraa)?\s*[x×*]\s*(?P<unit>{_MONEY})"
    rf"(?:\s+(?P<total>{_MONEY}))?\s*$",
    re.I,
)
_LINE_TOTAL = re.compile(rf"(?P<total>{_MONEY})\s*$")
_UNIT_AND_TOTAL = re.compile(rf"(?P<unit>{_MONEY})\s+(?P<total>{_MONEY})\s*$")
_NAME_ONLY = re.compile(r"^[A-Za-zÅÄÖåäö0-9][\wÅÄÖåäö /&.'%\-]{1,80}$")


def _clean_name(name: str) -> str:
    name = re.sub(r"\s+", " ", (name or "").strip(" -–\t"))
    name = re.sub(r"\s+\d+[.,]\d+\s*[x×*]\s*$", "", name, flags=re.I).strip()
    return name[:120]


def parse_receipt_heuristic(text: str) -> dict:
    """Deterministic parse of Finnish grocery OCR text."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    items = []
    pending_name = None

    for raw in text.splitlines():
        s = raw.strip()
        if not s or _SKIP_LINE.match(s):
            pending_name = None
            continue

        # Bare total carrying a name from the previous line (weight/qty split).
        if pending_name and re.fullmatch(rf"{_MONEY}", s):
            total = parse_money(s)
            if total is not None:
                items.append({
                    "name": _clean_name(pending_name),
                    "quantity": 1.0,
                    "unit_price": total,
                    "total_price": total,
                })
            pending_name = None
            continue

        qm = _QTY_UNIT.search(s)
        if qm:
            quantity = parse_money(qm.group("qty"))
            unit_price = parse_money(qm.group("unit"))
            total = parse_money(qm.group("total"))
            if total is None and quantity is not None and unit_price is not None:
                total = round(quantity * unit_price, 2)
            name = _clean_name(s[: qm.start()])
            if not name:
                name = _clean_name(pending_name) if pending_name else ""
            pending_name = None
            if name and total is not None:
                items.append({
                    "name": name,
                    "quantity": quantity,
                    "unit_price": unit_price,
                    "total_price": total,
                })
            continue

        um = _UNIT_AND_TOTAL.search(s)
        if um:
            name = _clean_name(s[: um.start()])
            total = parse_money(um.group("total"))
            unit_price = parse_money(um.group("unit"))
            pending_name = None
            if name and total is not None and not re.search(
                    r"(?i)yhteens|summa|total|alv|visa|mastercard|debit", name):
                items.append({
                    "name": name,
                    "quantity": 1.0,
                    "unit_price": unit_price,
                    "total_price": total,
                })
            continue

        tm = _LINE_TOTAL.search(s)
        if tm and not re.fullmatch(rf"{_MONEY}", s):
            total = parse_money(tm.group("total"))
            name = _clean_name(s[: tm.start()])
            pending_name = None
            if (name and total is not None
                    and not re.search(r"(?i)yhteens|summa|total|alv|visa|mastercard|debit", name)
                    and not re.fullmatch(r"[\d./:\-]+", name)):
                items.append({
                    "name": name,
                    "quantity": 1.0,
                    "unit_price": total,
                    "total_price": total,
                })
            continue

        # Name-only line — product may be followed by a qty/total line.
        if _NAME_ONLY.match(s) and not re.search(r"\d{1,2}\.\d{1,2}\.\d{4}", s):
            pending_name = s
            continue
        pending_name = None

    total = extract_total(text)
    if total is None and items:
        total = round(sum(i["total_price"] for i in items), 2)

    if items and total is not None:
        last = items[-1]
        if (last["total_price"] == total
                and re.search(r"(?i)yhteens|summa|total", last["name"])):
            items = items[:-1]

    return {
        "merchant": extract_merchant(text),
        "receipt_date": extract_date(text),
        "total": total,
        "currency": "EUR",
        "items": items,
        "parser": "heuristic",
    }


def parse_receipt_csv(text: str) -> dict:
    """Simple receipt CSV: name,quantity,unit_price,total_price[,date][,merchant][,receipt_total].

    Header row optional. Also accepts Finnish headers.
    """
    import csv
    import io

    rows = list(csv.reader(io.StringIO(text.strip())))
    if not rows:
        return {"merchant": None, "receipt_date": None, "total": None,
                "currency": "EUR", "items": [], "parser": "csv"}

    header = [c.strip().lower() for c in rows[0]]
    has_header = any(h in header for h in (
        "name", "nimi", "item", "tuote", "quantity", "määrä", "maara",
        "total", "summa", "price", "hinta",
    ))
    data_rows = rows[1:] if has_header else rows

    def col(*names, default=None):
        for n in names:
            if n in header:
                return header.index(n)
        return default

    if has_header:
        i_name = col("name", "nimi", "item", "tuote", default=0)
        i_qty = col("quantity", "määrä", "maara", "qty", "kpl")
        i_unit = col("unit_price", "unit", "a-hinta", "ahinta", "price")
        i_total = col("total_price", "total", "summa", "hinta", "amount")
        i_date = col("date", "päivä", "paiva", "receipt_date")
        i_merchant = col("merchant", "kauppa", "store")
        i_rtotal = col("receipt_total", "yhteensä", "yhteensa")
    else:
        i_name, i_qty, i_unit, i_total = 0, 1, 2, 3
        i_date = i_merchant = i_rtotal = None

    items = []
    merchant = None
    receipt_date = None
    receipt_total = None
    for row in data_rows:
        if not row or not any(c.strip() for c in row):
            continue
        def get(i):
            return row[i].strip() if i is not None and i < len(row) else ""

        name = get(i_name)
        if not name:
            continue
        total = parse_money(get(i_total) if i_total is not None else (
            row[-1] if len(row) > 1 else None))
        if total is None:
            continue
        items.append({
            "name": name[:120],
            "quantity": parse_money(get(i_qty)) if i_qty is not None else 1.0,
            "unit_price": parse_money(get(i_unit)) if i_unit is not None else total,
            "total_price": total,
        })
        if i_merchant is not None and get(i_merchant):
            merchant = get(i_merchant)
        if i_date is not None and get(i_date):
            receipt_date = extract_date(get(i_date)) or get(i_date)
        if i_rtotal is not None and get(i_rtotal):
            receipt_total = parse_money(get(i_rtotal))

    if receipt_total is None and items:
        receipt_total = round(sum(i["total_price"] for i in items), 2)
    if receipt_date is None:
        receipt_date = extract_date(text)

    return {
        "merchant": merchant,
        "receipt_date": receipt_date,
        "total": receipt_total,
        "currency": "EUR",
        "items": items,
        "parser": "csv",
    }


_AI_SYSTEM = (
    "Extract structured data from a Finnish grocery receipt OCR text. "
    "Reply with ONLY a JSON object, no markdown, shaped as:\n"
    '{"merchant": string|null, "receipt_date": "YYYY-MM-DD"|null, '
    '"total": number|null, "items": [{"name": string, "quantity": number|null, '
    '"unit_price": number|null, "total_price": number}]}\n'
    "Amounts are euros with a dot decimal. Keep product names as printed. "
    "Skip payment, VAT and thank-you lines."
)


def parse_receipt_with_ai(text: str) -> dict | None:
    """Ask the local Balance AI model to structure the OCR text.

    Returns None when the model is not ready, times out, or returns junk —
    callers fall back to the heuristic.
    """
    import concurrent.futures

    try:
        from ai.backends import get_backend
        from ai.icon_suggest import _ready
    except Exception:
        return None

    try:
        backend = get_backend()
        if not _ready(backend):
            return None
    except Exception:
        return None

    def ask():
        turn = backend.complete(
            _AI_SYSTEM,
            [{"role": "user", "content": text[:6000]}],
        )
        raw = (turn.text or "").strip()
        # Strip optional fences / think tags.
        raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end < 0:
            return None
        data = json.loads(raw[start:end + 1])
        items = []
        for row in data.get("items") or []:
            total = parse_money(row.get("total_price"))
            if total is None or not str(row.get("name") or "").strip():
                continue
            items.append({
                "name": str(row["name"]).strip()[:120],
                "quantity": parse_money(row.get("quantity")),
                "unit_price": parse_money(row.get("unit_price")),
                "total_price": total,
            })
        total = parse_money(data.get("total"))
        if total is None and items:
            total = round(sum(i["total_price"] for i in items), 2)
        rdate = data.get("receipt_date")
        if rdate:
            rdate = extract_date(str(rdate)) or str(rdate)[:10]
        return {
            "merchant": (str(data["merchant"]).strip()[:80]
                         if data.get("merchant") else None),
            "receipt_date": rdate,
            "total": total,
            "currency": "EUR",
            "items": items,
            "parser": "ai",
        }

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(ask).result(timeout=45)
    except Exception:
        return None
    finally:
        pool.shutdown(wait=False)


def parse_receipt_text(text: str, prefer_ai: bool = True) -> dict:
    """Public entry: AI when ready and asked for, else the heuristic."""
    if prefer_ai:
        ai = parse_receipt_with_ai(text)
        if ai and ai.get("items"):
            return ai
    return parse_receipt_heuristic(text)
