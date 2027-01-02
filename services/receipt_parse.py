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


# Do not treat fragments of a calendar date (03.03.2026 → "03.20") as money.
_MONEY = r"((?<![\d.])\d{1,4}[.,]\d{2})(?![\d.])"
_TOTAL_LABEL = re.compile(
    r"(?i)\b(yhteens[aäãá]|yht\.?|summa|total|loppusumma)\b"
)
# Payment / VAT / promo / email chrome — never product lines.
_SKIP_LINE = re.compile(
    r"(?i)^(yhteens[aäãá]|yht\.?|summa|total|loppusumma|kortti|card|visa|"
    r"mastercard|käteis|käteinen|debit|credit|alv|vat|veroton|vero|"
    r"säästit|säästö|saasto|bonus|kiitos|thank|huom|www\.|puh\.|tel\.|"
    r"iban|bic|y-tunnus|kuvaus|kpl\s+a-hinta|-------|\*+|=+|bonuskortti|"
    # OST0 is OCR for OSTO (O/0 confusion on till chrome).
    r"ost[o0](\s+eur)?|korttimaksu|hyväksytty|lidl\s*plus|plussa|"
    r"unit\s*price|subtotal|vat\s*amount|order\s*summary|"
    r"shipping\s*address|toimitusosoite|alv%\s*vero|kanta-asiakas|"
    r"korttitapahtuma|viite)"
)
# Standalone qty / weight explainers after a priced line ("3 x 2,59 EUR",
# "4 KPL 4,55 €/KPL", "0,216 KG 19,86 €/KG").
_QTY_ONLY = re.compile(
    rf"^(?:(?P<qty>\d+(?:[.,]\d+)?)\s*(?:kpl|kg|g|l|ltr|litraa)?\s*"
    rf"(?:[x×*]{{1,2}})\s*(?P<unit>{_MONEY})"
    rf"(?:\s*(?:EUR|€)?(?:/kg|/kpl)?)?"
    rf"|(?P<qty2>\d+)\s*kpl\s+(?P<unit2>{_MONEY})\s*(?:€|EUR)?(?:/kpl)?"
    rf"|(?P<wqty>\d+[.,]\d+)\s*kg\s+(?P<wunit>{_MONEY})\s*(?:€|EUR)?(?:/kg)?)\s*$",
    re.I,
)
_DATE_PATTERNS = (
    re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b"),
    re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),
    re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"),
    # OCR sometimes turns dots into spaces or dashes: 15 02 2026 / 15-02-2026
    re.compile(r"\b(\d{1,2})[\s\-]+(\d{1,2})[\s\-]+(\d{4})\b"),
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
    ("alko", "Alko"),
)
def parse_money(value) -> float | None:
    """Finnish/EU amount → float. Accepts ``1,99``, ``1.99``, ``12,50``."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return round(float(value), 2)
    s = str(value).strip().replace("\u00a0", "").replace(" ", "")
    s = s.replace("€", "").replace("EUR", "").replace("eur", "")
    # OCR noise: leading/trailing junk around a money token.
    m = re.search(r"-?\d{1,4}(?:[.,]\d{2})", s)
    if m:
        s = m.group(0)
    if not s:
        return None
    neg = s.startswith("-")
    s = s.lstrip("-")
    if "," in s and "." in s:
        # 1.234,56 → thousands dot
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        val = round(float(s), 2)
    except ValueError:
        return None
    return -val if neg else val


def _fix_ocr_year(year: int) -> int:
    """Repair a common OCR slip: 2026 → 2006 (middle digit read as 0).

    Receipts in this app are current; a year in 2000–2009 that becomes a
    near-present year by flipping the third digit is almost always that slip.
    """
    if 2000 <= year <= 2009:
        fixed = 2020 + (year % 10)
        today = date.today()
        if today.year - 1 <= fixed <= today.year + 1:
            return fixed
    return year


def _iso_date(y, m, d):
    try:
        y = _fix_ocr_year(int(y))
        return date(y, int(m), int(d)).isoformat()
    except ValueError:
        return None


# K-Ruoka till chrome: register + lane + time + calendar date on one line.
# The time (17.23) must never win over the trailing 2.12.2026.
_TILL_HEADER = re.compile(
    r"(?i)^\s*K\d{2,4}\b.*?\bM\d+/\d+"
)
_TILL_TIME_THEN_DATE = re.compile(
    r"(?i)\bK\d{2,4}\b.*?\b\d{1,2}\.\d{2}\s+(\d{1,2})\.(\d{1,2})\.(\d{4})\b"
)


def _iso_from_groups(g) -> str | None:
    if len(g[0]) == 4:
        return _iso_date(g[0], g[1], g[2])
    return _iso_date(g[2], g[1], g[0])


def extract_date(text: str) -> str | None:
    """Pick a calendar date from OCR text.

    Prefer an explicit ``d.m.yyyy`` on a K-till header (after the HH.MM time)
    so ``17.23    2.12.2026`` yields 2026-12-02, never 2026-12-17. Fall back
    to dotted/ISO/slash dates anywhere in the text before the looser
    space-separated pattern, which can turn a garbled ``17 12 2026`` into a
    false day-17 when the real dotted date was lost to OCR.
    """
    text = text or ""
    for line in text.splitlines():
        m = _TILL_TIME_THEN_DATE.search(line)
        if m:
            iso = _iso_date(m.group(3), m.group(2), m.group(1))
            if iso:
                return iso

    # Prefer precise calendar forms over space-separated guesses.
    for pat in _DATE_PATTERNS[:3]:
        m = pat.search(text)
        if not m:
            continue
        iso = _iso_from_groups(m.groups())
        if iso:
            return iso
    for pat in _DATE_PATTERNS[3:]:
        m = pat.search(text)
        if not m:
            continue
        iso = _iso_from_groups(m.groups())
        if iso:
            return iso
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
    """Prefer an explicit YHTEENSÄ / SUMMA line; amount may sit on the next line.

    Vision often returns the label and the figure as two boxes that survive as
    consecutive lines even after Y-clustering when the gap is large.
    """
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for i, line in enumerate(lines):
        if not _TOTAL_LABEL.search(line):
            continue
        amounts = [parse_money(m) for m in re.findall(_MONEY, line)]
        amounts = [a for a in amounts if a is not None and a >= 0]
        if amounts:
            return amounts[-1]
        # Label alone — take the next bare money line.
        for j in range(i + 1, min(i + 3, len(lines))):
            nxt = lines[j]
            if _TOTAL_LABEL.search(nxt) or _SKIP_LINE.match(nxt):
                continue
            # A plain amount, or an amount that is the whole line aside from €.
            only = re.fullmatch(rf"(?:EUR|€)?\s*{_MONEY}\s*(?:EUR|€)?", nxt, re.I)
            if only:
                return parse_money(only.group(1) if only.lastindex else nxt)
            money_only = parse_money(nxt)
            if money_only is not None and re.fullmatch(
                    rf"-?{_MONEY}", nxt.replace(" ", "")):
                return money_only
    return None


# "2 kpl x 1,25" / "0,312 kg x 1,99" — optionally followed by a line total.
# OCR often emits Xx / xX / × for the multiply sign, and sometimes drops the
# comma in the unit price ("x 25" for "x 1,25") — allow a bare integer unit
# when a proper money total still follows.
_QTY_UNIT = re.compile(
    rf"(?P<qty>\d+(?:[.,]\d+)?)\s*(?:kpl|kg|g|l|ltr|litraa)?\s*(?:[x×*]{{1,2}})\s*"
    rf"(?P<unit>\d+(?:[.,]\d{{2}})?)"
    rf"(?:\s+(?P<total>{_MONEY}))?\s*$",
    re.I,
)
# Lidl prints a VAT class letter after the price: "Mozzarella 2,25 B".
# Phone OCR often leaves glyph crumbs after the amount ("34.99 I J s |" /
# "19.99 1 |").
_TRAIL = r"(?:\s*[A-D])?(?:\s*[|IlJjSsNnKk,.:€\d]*)*"
_LINE_TOTAL = re.compile(rf"(?P<total>{_MONEY}){_TRAIL}$")
_UNIT_AND_TOTAL = re.compile(
    rf"(?P<unit>{_MONEY})\s+(?P<total>{_MONEY}){_TRAIL}$"
)
_NAME_ONLY = re.compile(r"^[A-Za-zÅÄÖåäö0-9][\wÅÄÖåäö /&.'%\-]{1,80}$")
# Email / web order noise that still looks like "Name 18,40".
_SKIP_NAME = re.compile(
    r"(?i)^(unit\s*price|subtotal|vat(\s*amount)?|shipping|toimitusmaksu|"
    r"order\s*total|grand\s*total|säästöt\s*yhteensä|viite)$"
)


def _clean_name(name: str) -> str:
    name = re.sub(r"\s+", " ", (name or "").strip(" -–\t|"))
    name = re.sub(r"\s+\d+[.,]\d+\s*[x×*]\s*$", "", name, flags=re.I).strip()
    # Alko / warehouse product codes glued on: "771201&NORDIC…" / "900001 & GIN"
    name = re.sub(r"^\d{3,}[&\s]*", "", name)
    name = re.sub(r"^[&\s\-–]+", "", name)
    name = re.sub(r"[:€]+\s*$", "", name).strip()
    # Trailing OCR crumbs after a clean name.
    name = re.sub(r"\s+[|IlJjSsN,]{1,4}$", "", name).strip()
    return name[:120]


def _is_totalish_name(name: str) -> bool:
    return bool(re.search(
        r"(?i)yhteens|yht\.?|summa|total|alv|visa|mastercard|debit|loppusumma|"
        r"ost[o0]|kortti|säästö|saasto|unit\s*price|subtotal|vat|viite",
        name or "",
    ))


def _is_qty_explainer_name(name: str) -> bool:
    """True when the 'name' is really a qty line that lost its product."""
    s = (name or "").strip()
    if re.match(r"(?i)^\d+(?:[.,]\d+)?\s*(?:kpl|kg|g|l)\b", s):
        return True
    # Broken decimal fragment left when OCR spaced "1, 5 kg" → name "1,".
    if re.match(r"^\d+[.,]?$", s):
        return True
    return False


def parse_receipt_heuristic(text: str) -> dict:
    """Deterministic parse of Finnish grocery OCR text."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    # PDF Flate path used to Latin-1-decode MacRoman bytes — repair that
    # before YHTEENSÄ / product-name rules see C1 controls.
    from services.receipt_ocr import fix_macroman_mojibake
    text = fix_macroman_mojibake(text)
    # Soft OCR fixes that help every downstream rule.
    text = _normalize_ocr_text(text)
    items = []
    pending_name = None

    for raw in text.splitlines():
        s = raw.strip()
        # Blank lines are common in OCR output between a name and its
        # qty/price — keep pending_name across them.
        if not s:
            continue
        if _SKIP_LINE.match(s):
            pending_name = None
            continue
        # Till chrome ("K005  M053133/3768*  17.23  2.12.2026") carries a
        # time that looks like money — never a product line.
        if _TILL_HEADER.match(s) and re.search(r"\d{1,2}\.\d{1,2}\.\d{4}", s):
            pending_name = None
            continue
        if _TOTAL_LABEL.search(s) and not re.search(_MONEY, s):
            pending_name = None
            continue
        # Negative promo / discount lines ("Lidl Plus -säästösi -0,23",
        # "PLUSSA-ETU 3,20-").
        if re.search(
                r"(?i)säästö|saasto|alennus|discount|lidl\s*plus|plussa-etu",
                s) and (
                re.search(r"-\s*\d+[.,]\d{2}", s)
                or re.search(rf"{_MONEY}\s*-$", s)):
            pending_name = None
            continue
        # Bare qty/weight explainer after a priced row — not its own item.
        if _QTY_ONLY.match(s):
            pending_name = None
            continue
        # ALV percentage table rows: "25.50%" / "B 13,5% 7,41 56,77 64,18"
        if re.search(r"\d+[.,]\d+\s*%", s) and not re.search(
                r"[A-Za-zÅÄÖåäö]{3,}", re.sub(r"(?i)alv|vat|brutto|netto|vero", "", s)):
            pending_name = None
            continue

        # Bare total carrying a name from the previous line (weight/qty split).
        if pending_name and re.fullmatch(rf"{_MONEY}\s*[A-D]?", s):
            total = parse_money(s)
            if total is not None and total > 0:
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
            if not name or _is_qty_explainer_name(name):
                name = _clean_name(pending_name) if pending_name else ""
            pending_name = None
            if (name and total is not None and total > 0
                    and not _is_totalish_name(name)
                    and not _is_qty_explainer_name(name)
                    and not _SKIP_NAME.match(name)):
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
            if not name or _is_qty_explainer_name(name):
                name = _clean_name(pending_name) if pending_name else ""
            pending_name = None
            if (name and total is not None and total > 0
                    and not _is_totalish_name(name)
                    and not _is_qty_explainer_name(name)
                    and not _SKIP_NAME.match(name)):
                items.append({
                    "name": name,
                    "quantity": 1.0,
                    "unit_price": unit_price,
                    "total_price": total,
                })
            continue

        tm = _LINE_TOTAL.search(s)
        if tm and not re.fullmatch(rf"{_MONEY}\s*[A-D]?", s):
            total = parse_money(tm.group("total"))
            name = _clean_name(s[: tm.start()])
            if not name or _is_qty_explainer_name(name):
                name = _clean_name(pending_name) if pending_name else ""
            pending_name = None
            if (name and total is not None and total > 0
                    and not _is_totalish_name(name)
                    and not _is_qty_explainer_name(name)
                    and not _SKIP_NAME.match(name)
                    and not re.fullmatch(r"[\d./:\-]+", name)):
                items.append({
                    "name": name,
                    "quantity": 1.0,
                    "unit_price": total,
                    "total_price": total,
                })
            continue

        # Last money token on the line — phone OCR often leaves junk after
        # the price that breaks a strict end-anchor (backslashes, barcodes).
        money_hits = list(re.finditer(_MONEY, s))
        if money_hits and not re.fullmatch(rf"{_MONEY}\s*[A-D]?", s):
            last = money_hits[-1]
            total = parse_money(last.group(1))
            name = _clean_name(s[: last.start()])
            if not name or _is_qty_explainer_name(name):
                name = _clean_name(pending_name) if pending_name else ""
            pending_name = None
            if (name and total is not None and total > 0
                    and not _is_totalish_name(name)
                    and not _is_qty_explainer_name(name)
                    and not _SKIP_NAME.match(name)
                    and not re.fullmatch(r"[\d./:\-]+", name)
                    and re.search(r"[A-Za-zÅÄÖåäö]{2,}", name)):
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

    labeled_total = extract_total(text)
    # Drop items that are clearly the labeled total repeated as a product.
    if items and labeled_total is not None:
        items = [
            i for i in items
            if not (abs(i["total_price"] - labeled_total) <= 0.02
                    and _is_totalish_name(i["name"]))
        ]
    item_sum = round(sum(i["total_price"] for i in items), 2) if items else None

    total = _reconcile_total(labeled_total, item_sum, items)

    return {
        "merchant": extract_merchant(text),
        "receipt_date": extract_date(text),
        "total": total,
        "currency": "EUR",
        "items": items,
        "parser": "heuristic",
    }


def _normalize_ocr_text(text: str) -> str:
    """Cheap OCR cleanup that does not need a model."""
    # Fancy spaces / hyphens Vision sometimes emits.
    text = (text.replace("\u00a0", " ").replace("\u202f", " ")
                .replace("–", "-").replace("—", "-"))
    # YHTEENSA / YHTEENSÃ → keep; regex already accepts. Fix common OCR of Ä.
    text = re.sub(r"(?i)yhteens[aãáàâ]", "YHTEENSÄ", text)
    # Vision sometimes inserts a space inside a decimal: "1, 5 kg" → "1,5 kg".
    text = re.sub(r"(\d)([.,])\s+(\d)", r"\1\2\3", text)
    # Fix `1 59` style amounts that lost their comma. Do not touch day/month
    # pairs that still have a year after them (`15 02 2026`).
    def _join_money(m):
        a, b = int(m.group(1)), int(m.group(2))
        if 1 <= a <= 31 and 1 <= b <= 12:
            return m.group(0)
        return f"{m.group(1)},{m.group(2)}"
    # Join "1 59" → "1,59", but never "12 34,50" (qty/code before a real price)
    # or a day/month pair ahead of a year.
    text = re.sub(
        r"(?<![/\d])\b(\d{1,4})[ ](\d{2})\b(?!\s*\d{4})(?![.,]\d)",
        _join_money,
        text,
    )
    return text


def _reconcile_total(labeled, item_sum, items):
    """Prefer an explicit YHTEENSÄ / SUMMA total over a reconstructed sum.

    Lidl and similar layouts print the real total on YHTEENSÄ and also repeat
    it on OSTO / VAT brutto lines. When the item list is incomplete (discount
    lines skipped, weight explainers ignored), the sum can be wildly wrong —
    never let that override a labeled total. The only time we prefer the sum
    is when the label is missing entirely.
    """
    if labeled is not None:
        return labeled
    return item_sum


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
    "Skip payment, VAT and thank-you lines. "
    "YHTEENSÄ / SUMMA is the receipt total. kpl means pieces. "
    " pantti is a bottle deposit — include it as an item."
)

_AI_CLEANUP_SYSTEM = (
    "You clean raw OCR text from a Finnish grocery receipt. "
    "Return ONLY the cleaned plain text, no markdown. "
    "Keep one product per line as 'NAME  price' with Finnish comma decimals. "
    "Put YHTEENSÄ or SUMMA and the total on one line. "
    "Do not invent items. Fix obvious OCR typos in amounts and keywords."
)


def cleanup_ocr_text_with_ai(text: str) -> str | None:
    """Optional Balance AI pass over raw OCR. None when the model is not ready."""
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
            _AI_CLEANUP_SYSTEM,
            [{"role": "user", "content": text[:6000]}],
        )
        raw = (turn.text or "").strip()
        raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:\w+)?\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)
        return raw if len(raw) > 20 else None

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(ask).result(timeout=45)
    except Exception:
        return None
    finally:
        pool.shutdown(wait=False)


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
    """Public entry: AI when ready and asked for, else the heuristic.

    A cleanup pass runs first only when the raw OCR looks thin (few money
    tokens) — otherwise a ready model would add a full turn of latency on
    every clear receipt.
    """
    working = text or ""
    if prefer_ai:
        if len(re.findall(_MONEY, working)) < 2:
            working = cleanup_ocr_text_with_ai(working) or working
        ai = parse_receipt_with_ai(working)
        if ai and ai.get("items"):
            return ai
    return parse_receipt_heuristic(working)
