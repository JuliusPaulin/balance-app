"""Receipt → unit-price observations for the Personal CPI grocery layer.

Pure-ish helpers (difflib matching, unit parsing) plus a thin DB reader that
applies split-bill *weights* without scaling the till unit price.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher
from typing import Iterable

from services.cpi_math import PricePoint

# Same spirit as merchant-rule "smart" matching; a touch stricter because a
# false join between unrelated groceries corrupts the index.
MATCH_THRESHOLD = 0.86

_SIZE_RE = re.compile(
    r"(?i)(?P<num>\d+(?:[.,]\d+)?)\s*(?P<unit>kg|g|gr|l|ltr|litraa|litra|ml|cl|kpl|pcs|st)\b"
)
_NOISE_RE = re.compile(r"[^\w\s]", re.UNICODE)
_SPACE_RE = re.compile(r"\s+")


def parse_size_token(name: str) -> tuple[float | None, str | None]:
    """Pull a trailing/embedded pack size out of a product name.

    Returns ``(quantity_in_base_unit, unit)`` where unit is ``kg``, ``l`` or
    ``pcs``. Grams and millilitres are folded into kg / l.
    """
    if not name:
        return None, None
    matches = list(_SIZE_RE.finditer(name))
    if not matches:
        return None, None
    m = matches[-1]
    try:
        qty = float(m.group("num").replace(",", "."))
    except ValueError:
        return None, None
    unit = m.group("unit").lower()
    if unit in ("g", "gr"):
        return qty / 1000.0, "kg"
    if unit == "ml":
        return qty / 1000.0, "l"
    if unit == "cl":
        return qty / 100.0, "l"
    if unit in ("ltr", "litraa", "litra"):
        return qty, "l"
    if unit in ("kpl", "pcs", "st"):
        return qty, "pcs"
    if unit in ("kg", "l"):
        return qty, unit
    return None, None


def normalize_product_name(name: str) -> str:
    """Lowercase, strip size tokens and punctuation — matching key only."""
    if not name:
        return ""
    text = unicodedata.normalize("NFKD", name)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = _SIZE_RE.sub(" ", text)
    text = _NOISE_RE.sub(" ", text.lower())
    text = _SPACE_RE.sub(" ", text).strip()
    return text


def unit_price_from_item(
    *,
    name: str,
    quantity: float | None,
    unit_price: float | None,
    total_price: float,
) -> tuple[float | None, str]:
    """Derive a comparable unit price and its unit label.

    Prefer size-in-name (shrinkflation-aware). A 400 g pack at the same shelf
    total as last year's 500 g pack therefore reads as a higher €/kg.
    """
    size_qty, size_unit = parse_size_token(name or "")
    total = float(total_price or 0.0)
    qty = float(quantity) if quantity is not None else None

    if size_qty and size_qty > 0 and total > 0 and size_unit in ("kg", "l", "pcs"):
        measure = size_qty
        # Integer pack counts (2 × 500 g) multiply the measure. A quantity that
        # already *is* the size in base units (OCR "0.5" for 500 g) must not.
        if (
            qty is not None
            and qty > 1.01
            and abs(qty - size_qty) > 1e-6
            and size_unit in ("kg", "l")
        ):
            measure = size_qty * qty
        elif size_unit == "pcs" and qty is not None and qty > 0:
            measure = size_qty * qty
        if measure > 0:
            return total / measure, size_unit

    if qty is not None and qty > 0 and total > 0:
        return total / qty, "pcs"
    if unit_price is not None and float(unit_price) > 0:
        return float(unit_price), "pcs"
    if total > 0:
        return total, "pcs"
    return None, "pcs"


def names_match(a: str, b: str, *, threshold: float = MATCH_THRESHOLD) -> bool:
    na, nb = normalize_product_name(a), normalize_product_name(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    # Require a shared token ≥ 3 chars so "milk" cannot join "multivitamin".
    tokens_a = {t for t in na.split() if len(t) >= 3}
    tokens_b = {t for t in nb.split() if len(t) >= 3}
    if tokens_a and tokens_b and tokens_a.isdisjoint(tokens_b):
        return False
    return SequenceMatcher(None, na, nb).ratio() >= threshold


def cluster_product_keys(names: Iterable[str]) -> dict[str, str]:
    """Map each raw name → a stable cluster key (first-seen normalised name).

    Greedy single-linkage on the order given. Deterministic for a fixed input.
    """
    ordered = list(names)
    representatives: list[tuple[str, str]] = []  # (raw_name, key)
    mapping: dict[str, str] = {}
    for raw in ordered:
        norm = normalize_product_name(raw)
        if not norm:
            mapping[raw] = raw
            continue
        found = None
        for rep_raw, rep_key in representatives:
            if names_match(raw, rep_raw):
                found = rep_key
                break
        if found is None:
            found = norm
            representatives.append((raw, found))
        mapping[raw] = found
    return mapping


def observations_from_rows(rows) -> list[PricePoint]:
    """Build monthly unit-price points from receipt item dicts.

    Each row needs: name, quantity, unit_price, total_price, receipt_date,
    and optional share (default 1.0). Unit prices are never share-scaled;
    weights (= spend) are.
    """
    points, _meta = observations_and_meta(rows)
    return points


def observations_and_meta(rows) -> tuple[list[PricePoint], dict]:
    """Like :func:`observations_from_rows`, plus per-key unit and date span.

    Meta shape: ``{key: {"unit", "first_date", "last_date", "label"}}``.
    """
    names = [r["name"] for r in rows if r.get("name")]
    keys = cluster_product_keys(names)

    # (key, month) → list of (price, weight, unit, date)
    buckets: dict[tuple[str, str], list[tuple[float, float, str, str]]] = defaultdict(list)
    labels: dict[str, str] = {}
    for r in rows:
        name = r.get("name") or ""
        day = (r.get("receipt_date") or "")[:10]
        if len(day) < 7:
            continue
        month = day[:7]
        price, unit = unit_price_from_item(
            name=name,
            quantity=r.get("quantity"),
            unit_price=r.get("unit_price"),
            total_price=float(r.get("total_price") or 0),
        )
        if price is None or price <= 0:
            continue
        share = float(r.get("share") or 1.0)
        if share <= 0:
            continue
        weight = float(r.get("total_price") or 0) * share
        if weight <= 0:
            continue
        key = keys.get(name) or normalize_product_name(name) or name
        buckets[(key, month)].append((price, weight, unit or "pcs", day))
        labels.setdefault(key, normalize_product_name(name) or name)

    points: list[PricePoint] = []
    meta: dict[str, dict] = {}
    for (key, month), samples in buckets.items():
        wsum = sum(w for _, w, _, _ in samples)
        if wsum <= 0:
            continue
        price = sum(p * w for p, w, _, _ in samples) / wsum
        # Unit: the one carrying the most spend that month.
        unit_weights: dict[str, float] = defaultdict(float)
        for _, w, u, _ in samples:
            unit_weights[u] += w
        unit = max(unit_weights.items(), key=lambda kv: kv[1])[0]
        points.append(PricePoint(
            key=key, month=month, price=price, weight=wsum, unit=unit,
        ))
        dates = [d for _p, _w, _u, d in samples]
        entry = meta.setdefault(key, {
            "unit": unit,
            "first_date": min(dates),
            "last_date": max(dates),
            "label": labels.get(key, key),
        })
        entry["first_date"] = min(entry["first_date"], min(dates))
        entry["last_date"] = max(entry["last_date"], max(dates))
        # Prefer a kg/l unit if any month used one (shrinkflation path).
        if unit in ("kg", "l"):
            entry["unit"] = unit
        elif entry.get("unit") not in ("kg", "l"):
            entry["unit"] = unit
    return points, meta


def count_overlap_pairs(points: list[PricePoint], month_a: str, month_b: str) -> int:
    keys_a = {p.key for p in points if p.month == month_a and p.price > 0 and p.weight > 0}
    keys_b = {p.key for p in points if p.month == month_b and p.price > 0 and p.weight > 0}
    return len(keys_a & keys_b)
