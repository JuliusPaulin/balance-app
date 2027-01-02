"""Pure Personal CPI maths — no I/O.

Chained Laspeyres over unit-price (or official sub-index) observations.
See ``docs/research/personal-cpi-methods.md``.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence


# Receipt layer is usable only past these floors. Below them the category
# layer alone answers, and the UI says so.
MIN_RECEIPTS = 8
MIN_RECEIPT_MONTHS = 3
MIN_OVERLAP_PAIRS = 5


@dataclass(frozen=True)
class PricePoint:
    """One product (or COICOP code) in one month."""

    key: str
    month: str          # YYYY-MM
    price: float        # unit price or index point figure (> 0)
    weight: float       # expenditure in this month (≥ 0)
    unit: str = "pcs"   # kg | l | pcs — grocery only; ignored for COICOP


@dataclass(frozen=True)
class LinkResult:
    relative: float           # L_{t-1,t}; 1.0 = flat
    n_items: int
    contributions: dict       # key → approximate additive contribution to (L-1)


def month_add(month: str, delta: int) -> str:
    index = int(month[:4]) * 12 + int(month[5:7]) - 1 + delta
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def last_completed_month(today) -> str:
    """The latest full calendar month as of ``today`` (a date)."""
    return month_add(today.strftime("%Y-%m"), -1)


def laspeyres_link(
    prev: Mapping[str, PricePoint],
    curr: Mapping[str, PricePoint],
) -> LinkResult:
    """One-period Laspeyres link using previous-period expenditure weights.

    Items that appear in only one side are skipped (enter/leave). Zero or
    non-positive prices are skipped. A link with no overlapping weight is 1.0.
    """
    numer = 0.0
    denom = 0.0
    contrib = {}
    for key, p0 in prev.items():
        p1 = curr.get(key)
        if p1 is None:
            continue
        if p0.price <= 0 or p1.price <= 0 or p0.weight <= 0:
            continue
        rel = p1.price / p0.price
        numer += p0.weight * rel
        denom += p0.weight
        contrib[key] = p0.weight * (rel - 1.0)
    if denom <= 0:
        return LinkResult(relative=1.0, n_items=0, contributions={})
    # Scale contributions so they sum to (L - 1).
    link = numer / denom
    scale = 1.0 / denom
    contrib = {k: v * scale for k, v in contrib.items()}
    return LinkResult(relative=link, n_items=len(contrib), contributions=contrib)


def chain_links(links: Sequence[float], *, base: float = 100.0) -> list[float]:
    """Turn successive link relatives into a chained index level series.

    ``links[i]`` moves the index from month i to month i+1, so the returned
    series has ``len(links) + 1`` levels starting at ``base``.
    """
    levels = [float(base)]
    for rel in links:
        levels.append(levels[-1] * float(rel))
    return levels


def yoy_from_levels(levels_by_month: Mapping[str, float], month: str) -> float | None:
    """Year-on-year percent change of a chained index at ``month``."""
    now = levels_by_month.get(month)
    prev = levels_by_month.get(month_add(month, -12))
    if now is None or prev is None or prev == 0:
        return None
    return (now / prev - 1.0) * 100.0


def _carry_forward_baskets(
    by_month: Mapping[str, Mapping[str, PricePoint]],
    months: Sequence[str],
) -> dict[str, dict[str, PricePoint]]:
    """Fill empty months with the last seen price and weight per item.

    Receipt coverage is patchy. Carrying the last observation forward lets a
    chained Laspeyres still register a price change when the purchase months
    are not adjacent. A later native row replaces the carried one.

    Observations *before* ``months[0]`` seed the initial carry state so a
    product bought just outside the window still anchors the first link.
    """
    filled: dict[str, dict[str, PricePoint]] = {}
    last: dict[str, PricePoint] = {}
    if months:
        start = months[0]
        earlier = sorted(m for m in by_month if m < start)
        for m in earlier:
            for key, pt in by_month[m].items():
                last[key] = pt
    for month in months:
        native = dict(by_month.get(month) or {})
        for key, pt in native.items():
            last[key] = pt
        basket: dict[str, PricePoint] = {}
        for key, pt in last.items():
            if key in native:
                basket[key] = native[key]
            else:
                basket[key] = PricePoint(
                    key=key, month=month, price=pt.price, weight=pt.weight,
                    unit=pt.unit,
                )
        filled[month] = basket
    return filled


def index_levels_for_months(
    points: Iterable[PricePoint],
    months: Sequence[str],
    *,
    base: float = 100.0,
    carry_forward: bool = True,
) -> dict[str, float]:
    """Build a chained Laspeyres index over an ordered month list.

    Months with no overlapping weighted items keep the previous level
    (link = 1). ``carry_forward`` (default) persists the last price and weight
    so sparse personal receipts still chain.
    """
    by_month: dict[str, dict[str, PricePoint]] = defaultdict(dict)
    for p in points:
        by_month[p.month][p.key] = p

    if not months:
        return {}
    baskets = (
        _carry_forward_baskets(by_month, months) if carry_forward
        else {m: dict(by_month.get(m) or {}) for m in months}
    )
    levels = {months[0]: float(base)}
    for i in range(1, len(months)):
        link = laspeyres_link(
            baskets.get(months[i - 1], {}),
            baskets.get(months[i], {}),
        )
        levels[months[i]] = levels[months[i - 1]] * link.relative
    return levels


def direct_yoy(
    points: Iterable[PricePoint],
    month: str,
) -> tuple[float | None, LinkResult]:
    """Laspeyres relative of ``month`` against ``month-12`` (headline YoY)."""
    by_month: dict[str, dict[str, PricePoint]] = defaultdict(dict)
    for p in points:
        by_month[p.month][p.key] = p
    span = month_range_ending(month, 13)
    filled = _carry_forward_baskets(by_month, span)
    prev_m = month_add(month, -12)
    link = laspeyres_link(filled.get(prev_m, {}), filled.get(month, {}))
    if link.n_items == 0:
        return None, link
    return (link.relative - 1.0) * 100.0, link


def combine_layer_links(
    grocery_link: float | None,
    category_link: float,
    grocery_share: float,
) -> float:
    """Blend grocery and category links by grocery's spend share.

    ``grocery_link is None`` means the receipt layer is inactive → category only.
    ``grocery_share`` is clipped to [0, 1].
    """
    share = max(0.0, min(1.0, float(grocery_share or 0.0)))
    if grocery_link is None:
        return float(category_link)
    return share * float(grocery_link) + (1.0 - share) * float(category_link)


def grocery_sufficient(
    *,
    n_receipts: int,
    n_months: int,
    n_overlap_pairs: int,
) -> bool:
    return (
        n_receipts >= MIN_RECEIPTS
        and n_months >= MIN_RECEIPT_MONTHS
        and n_overlap_pairs >= MIN_OVERLAP_PAIRS
    )


def top_contributors(
    contributions: Mapping[str, float],
    *,
    limit: int = 8,
) -> list[dict]:
    """Largest absolute contributors, each as {key, contribution, direction}."""
    ranked = sorted(contributions.items(), key=lambda kv: abs(kv[1]), reverse=True)
    out = []
    for key, value in ranked[:limit]:
        if abs(value) < 1e-12:
            continue
        out.append({
            "key": key,
            "contribution": value,
            "contribution_pct_pts": round(value * 100.0, 3),
            "direction": "up" if value > 0 else "down",
        })
    return out


def month_range_ending(end_month: str, n: int) -> list[str]:
    """``n`` months ending at ``end_month``, oldest first."""
    if n <= 0:
        return []
    return [month_add(end_month, i - n + 1) for i in range(n)]
