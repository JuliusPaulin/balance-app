"""Personal CPI orchestration — grocery receipts + category×StatFin layers."""

from __future__ import annotations

import calendar
import json
from datetime import date
from pathlib import Path

from services.cpi_math import (
    PricePoint,
    combine_layer_links,
    direct_yoy,
    grocery_sufficient,
    index_levels_for_months,
    last_completed_month,
    month_add,
    month_range_ending,
    top_contributors,
    yoy_from_levels,
)
from services.cpi_products import (
    count_overlap_pairs,
    observations_and_meta,
)
from services import cpi_statfin

_MAPPING_PATH = Path(__file__).with_name("cpi_mapping.json")


def default_category_map() -> dict[str, dict]:
    raw = json.loads(_MAPPING_PATH.read_text(encoding="utf-8"))
    return {k: v for k, v in raw.items() if not k.startswith("_")}


def load_category_map(conn, uid: int) -> dict[str, dict]:
    """Defaults overlaid with per-user edits from ``cpi_category_map``."""
    mapping = default_category_map()
    rows = conn.execute(
        "SELECT category_name, coicop, label FROM cpi_category_map "
        "WHERE user_id = %s",
        (uid,),
    ).fetchall()
    for r in rows:
        mapping[r["category_name"]] = {
            "coicop": r["coicop"],
            "label": r["label"] or mapping.get(r["category_name"], {}).get("label"),
        }
    return mapping


def save_category_map_entry(conn, uid: int, category_name: str, coicop: str,
                            label: str | None = None) -> None:
    conn.execute(
        "INSERT INTO cpi_category_map (user_id, category_name, coicop, label) "
        "VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (user_id, category_name) DO UPDATE SET "
        "coicop = excluded.coicop, label = excluded.label",
        (uid, category_name, coicop, label),
    )


def _receipt_rows(conn, uid: int, date_from: str, date_to: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT i.name, i.quantity, i.unit_price, i.total_price,
               r.receipt_date, r.merchant,
               t.amount AS tx_amount, t.original_amount AS tx_original_amount
        FROM receipt_items i
        JOIN receipts r ON r.id = i.receipt_id
        LEFT JOIN transactions t ON t.id = r.transaction_id
        WHERE r.user_id = %s
          AND r.receipt_date >= %s AND r.receipt_date <= %s
        ORDER BY r.receipt_date, i.sort_order, i.id
        """,
        (uid, date_from, date_to),
    ).fetchall()
    out = []
    for r in rows:
        share = 1.0
        amt, orig = r["tx_amount"], r["tx_original_amount"]
        if amt is not None and orig is not None and float(orig) > 0:
            share = float(amt) / float(orig)
        out.append({
            "name": r["name"],
            "quantity": r["quantity"],
            "unit_price": r["unit_price"],
            "total_price": float(r["total_price"] or 0),
            "receipt_date": r["receipt_date"],
            "merchant": r["merchant"],
            "share": share,
        })
    return out


def _receipt_stats(conn, uid: int, date_from: str, date_to: str) -> dict:
    row = conn.execute(
        """
        SELECT COUNT(*) AS n_receipts,
               COUNT(DISTINCT substr(receipt_date, 1, 7)) AS n_months
        FROM receipts
        WHERE user_id = %s
          AND receipt_date >= %s AND receipt_date <= %s
        """,
        (uid, date_from, date_to),
    ).fetchone()
    return {
        "n_receipts": int(row["n_receipts"] or 0),
        "n_months": int(row["n_months"] or 0),
    }


def _category_spend_by_month(conn, uid: int, months: list[str]) -> dict[str, dict[str, float]]:
    """``{month: {category_name: spend}}`` for expense rows in ``months``."""
    if not months:
        return {}
    placeholders = ",".join(["%s"] * len(months))
    rows = conn.execute(
        f"""
        SELECT substr(t.date, 1, 7) AS month, c.name AS category, SUM(t.amount) AS total
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE t.user_id = %s AND t.type = 'expense'
          AND substr(t.date, 1, 7) IN ({placeholders})
        GROUP BY month, c.name
        """,
        (uid, *months),
    ).fetchall()
    out: dict[str, dict[str, float]] = {}
    for r in rows:
        out.setdefault(r["month"], {})[r["category"]] = float(r["total"] or 0)
    return out


def _category_points(
    spend_by_month: dict[str, dict[str, float]],
    mapping: dict[str, dict],
    official: dict,
    months: list[str],
    *,
    exclude_groceries: bool,
) -> list[PricePoint]:
    points: list[PricePoint] = []
    for month in months:
        spend = spend_by_month.get(month) or {}
        # Aggregate spend by COICOP (several Balance categories may share one).
        by_coicop: dict[str, float] = {}
        for cat, amount in spend.items():
            if exclude_groceries and cat == "Groceries":
                continue
            meta = mapping.get(cat)
            if not meta:
                continue
            if amount <= 0:
                continue
            code = meta["coicop"]
            by_coicop[code] = by_coicop.get(code, 0.0) + amount
        for code, weight in by_coicop.items():
            price = cpi_statfin.point_figure(official, code, month)
            if price is None:
                # Fall back to headline if a fine code is missing from cache.
                price = cpi_statfin.point_figure(official, "SSS", month)
            if price is None or price <= 0:
                continue
            points.append(PricePoint(key=code, month=month, price=price, weight=weight))
    return points


def _fmt_pct(value: float | None) -> str | None:
    if value is None:
        return None
    return f"{value:+.1f}".replace(".", ",") + " %"


def compute_personal_cpi(
    conn,
    uid: int,
    *,
    as_of: str | None = None,
    months: int = 12,
    today: date | None = None,
    offline: bool = False,
    force_refresh: bool = False,
    session=None,
) -> dict:
    """Full Personal CPI payload for the Dashboard card and Trends section."""
    today = today or date.today()
    # Always the latest completed calendar month unless the caller pins one —
    # StatFin lag must not pull the card onto a different month.
    as_of = as_of or last_completed_month(today)
    n = max(int(months), 13)  # need ≥13 for YoY on the window start
    window = month_range_ending(as_of, n)
    date_from = f"{window[0]}-01"
    y, m = int(as_of[:4]), int(as_of[5:7])
    date_to = f"{as_of}-{calendar.monthrange(y, m)[1]:02d}"

    mapping = load_category_map(conn, uid)
    coicops = sorted({m["coicop"] for m in mapping.values()} | {"SSS"})
    try:
        cache = cpi_statfin.get_cached_cpi(
            conn, offline=offline, force=force_refresh,
            coicops=coicops, session=session,
        )
        official = cache.get("series") or {}
        official_error = None
    except cpi_statfin.StatFinError as exc:
        cache = {}
        official = {}
        official_error = str(exc)

    # Headline Finland YoY: last completed calendar month when StatFin has
    # published it, otherwise the latest official month on or before as_of.
    # as_of itself stays the calendar month (see last_completed_month above).
    finland_as_of = (
        cpi_statfin.latest_official_month(official, as_of, "SSS") if official else None
    )
    finland_yoy = (
        cpi_statfin.official_yoy(official, finland_as_of, "SSS")
        if finland_as_of else None
    )

    # ── Grocery layer ────────────────────────────────────────────────
    receipt_rows = _receipt_rows(conn, uid, date_from, date_to)
    stats = _receipt_stats(conn, uid, date_from, date_to)
    grocery_points, product_meta = observations_and_meta(receipt_rows)
    overlap = count_overlap_pairs(grocery_points, month_add(as_of, -12), as_of)
    # Also count overlaps across the carried window for sufficiency.
    if overlap < 5:
        # Fall back to any pairs that direct_yoy would use after carry-forward.
        yoy_tmp, link_tmp = direct_yoy(grocery_points, as_of)
        overlap = max(overlap, link_tmp.n_items)

    use_grocery = grocery_sufficient(
        n_receipts=stats["n_receipts"],
        n_months=stats["n_months"],
        n_overlap_pairs=overlap,
    )
    grocery_yoy = None
    grocery_link = None
    grocery_contrib = {}
    if use_grocery and grocery_points:
        grocery_yoy, g_link = direct_yoy(grocery_points, as_of)
        grocery_link = g_link.relative if g_link.n_items else None
        grocery_contrib = g_link.contributions

    # ── Category layer ───────────────────────────────────────────────
    spend = _category_spend_by_month(conn, uid, window)
    cat_points = _category_points(
        spend, mapping, official, window, exclude_groceries=use_grocery,
    )
    cat_yoy, c_link = direct_yoy(cat_points, as_of) if cat_points else (None, None)
    category_link = c_link.relative if c_link and c_link.n_items else None

    weight_month = month_add(as_of, -12)
    # Grocery share of expense in the Laspeyres base month (or as_of if empty).
    base_spend = spend.get(weight_month) or spend.get(as_of) or {}
    total_spend = sum(base_spend.values()) or 0.0
    grocery_spend = float(base_spend.get("Groceries") or 0.0)
    grocery_share = (grocery_spend / total_spend) if total_spend > 0 else 0.0

    if use_grocery and grocery_link is not None and category_link is not None:
        personal_link = combine_layer_links(grocery_link, category_link, grocery_share)
    elif use_grocery and grocery_link is not None and category_link is None:
        personal_link = grocery_link
    elif category_link is not None:
        personal_link = category_link
    else:
        personal_link = None

    personal_yoy = (
        (personal_link - 1.0) * 100.0 if personal_link is not None else None
    )

    # Index history (chained) for the chart — personal + Finland headline.
    personal_levels = {}
    if use_grocery and grocery_points:
        g_levels = index_levels_for_months(grocery_points, window)
        c_levels = index_levels_for_months(cat_points, window) if cat_points else {}
        # Rebuild month-to-month personal links along the window.
        personal_levels[window[0]] = 100.0
        for i in range(1, len(window)):
            m0, m1 = window[i - 1], window[i]
            g_rel = (g_levels.get(m1, 100) / g_levels.get(m0, 100)) if g_levels else None
            c_rel = (c_levels.get(m1, 100) / c_levels.get(m0, 100)) if c_levels else 1.0
            share_m = 0.0
            sp = spend.get(m0) or {}
            tot = sum(sp.values()) or 0.0
            if tot > 0 and use_grocery:
                share_m = float(sp.get("Groceries") or 0.0) / tot
            if g_rel is None:
                rel = c_rel
            else:
                rel = combine_layer_links(g_rel, c_rel, share_m)
            personal_levels[m1] = personal_levels[m0] * rel
    elif cat_points:
        personal_levels = index_levels_for_months(cat_points, window)

    finland_levels = {}
    sss = official.get("SSS") or {}
    base_pt = (sss.get(window[0]) or {}).get("point")
    if base_pt:
        for m in window:
            pt = (sss.get(m) or {}).get("point")
            if pt:
                finland_levels[m] = 100.0 * float(pt) / float(base_pt)

    # Contributors: grocery products + category COICOPs, scaled by share.
    contrib = {}
    if use_grocery and grocery_contrib:
        for k, v in grocery_contrib.items():
            contrib[f"grocery:{k}"] = v * grocery_share
    if c_link and c_link.contributions:
        scale = (1.0 - grocery_share) if use_grocery else 1.0
        for k, v in c_link.contributions.items():
            contrib[f"coicop:{k}"] = v * scale

    # Product price history (for Trends drill-down): last price per key by month.
    products = []
    by_key: dict[str, list] = {}
    for p in grocery_points:
        by_key.setdefault(p.key, []).append(p)
    grocery_months = {p.month for p in grocery_points}
    for key, pts in sorted(by_key.items(), key=lambda kv: -sum(p.weight for p in kv[1])):
        pts_sorted = sorted(pts, key=lambda p: p.month)
        if len(pts_sorted) < 2:
            continue
        first, last = pts_sorted[0], pts_sorted[-1]
        change = (last.price / first.price - 1.0) * 100.0 if first.price else None
        meta = product_meta.get(key) or {}
        unit = meta.get("unit") or last.unit or "pcs"
        products.append({
            "key": key,
            "label": meta.get("label") or key,
            "unit": unit,
            "unit_label": f"€/{unit}",
            "first_month": first.month,
            "last_month": last.month,
            "first_date": meta.get("first_date") or f"{first.month}-01",
            "last_date": meta.get("last_date") or f"{last.month}-01",
            "first_price": round(first.price, 4),
            "last_price": round(last.price, 4),
            "change_pct": round(change, 2) if change is not None else None,
            "spend": round(sum(p.weight for p in pts_sorted), 2),
            "history": [
                {"month": p.month, "price": round(p.price, 4),
                 "spend": round(p.weight, 2), "unit": p.unit}
                for p in pts_sorted
            ],
        })

    basis = (
        f"based on {stats['n_receipts']} receipts over {stats['n_months']} months"
        if use_grocery else
        "category prices only — not enough receipt history yet"
    )

    # Chart honesty: only emit a personal index at months that actually have
    # a native observation (receipts when the grocery layer is on; category
    # spend otherwise). Levels are still chained through gaps — the value at
    # the next observation includes the carried price change — but empty
    # months are null so the line does not invent a monthly path.
    history = []
    for m in window:
        if use_grocery:
            observed = m in grocery_months
        else:
            observed = bool(spend.get(m))
        level = personal_levels.get(m)
        history.append({
            "month": m,
            "observed": observed,
            "personal_index": (
                round(level, 2) if (level is not None and observed) else None
            ),
            # Full chained level kept for tooltips / debugging; UI charts the
            # observation-only series above.
            "personal_index_chained": (
                round(level, 2) if level is not None else None
            ),
            "finland_index": (
                round(finland_levels[m], 2) if m in finland_levels else None
            ),
            "personal_yoy": (
                round(yoy_from_levels(personal_levels, m), 2)
                if yoy_from_levels(personal_levels, m) is not None else None
            ),
            "finland_yoy": cpi_statfin.official_yoy(official, m, "SSS"),
        })

    return {
        "as_of": as_of,
        "personal_yoy": round(personal_yoy, 2) if personal_yoy is not None else None,
        "personal_yoy_pct": _fmt_pct(personal_yoy),
        "finland_as_of": finland_as_of,
        "finland_yoy": round(finland_yoy, 2) if finland_yoy is not None else None,
        "finland_yoy_pct": _fmt_pct(finland_yoy),
        "grocery_yoy": round(grocery_yoy, 2) if grocery_yoy is not None else None,
        "category_yoy": round(cat_yoy, 2) if cat_yoy is not None else None,
        "grocery_share": round(grocery_share, 4),
        "grocery_layer_active": use_grocery,
        "basis": basis,
        "sufficiency": {
            "n_receipts": stats["n_receipts"],
            "n_months": stats["n_months"],
            "n_overlap_pairs": overlap,
            "sufficient": use_grocery,
        },
        "history": history,
        "contributors": top_contributors(contrib, limit=10),
        "products": products[:40],
        "category_map": [
            {"category": k, "coicop": v["coicop"], "label": v.get("label")}
            for k, v in sorted(mapping.items())
        ],
        "official": {
            "source": cache.get("source") or "Statistics Finland",
            "table": cache.get("table") or "StatFin/khi/15b5.px",
            "base": cache.get("base") or "2025=100",
            "cached_at": cache.get("cached_at") or cache.get("fetched_at"),
            "stale": bool(cache.get("stale")),
            "error": official_error,
        },
        "method": "chained Laspeyres (previous-period weights); see docs/research/personal-cpi-methods.md",
    }


def seed_cpi_cache_from_fixture(conn, fixture_path: str | Path) -> None:
    """Test helper: load a recorded/synthetic PxWeb body into ``cpi_cache``."""
    from datetime import datetime, timezone

    payload = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
    series = cpi_statfin.parse_jsonstat2(payload)
    data = {
        "source": "Synthetic fixture",
        "table": "StatFin/khi/15b5.px",
        "base": "2025=100",
        # Stamp "now" so TTL treats the fixture as fresh and tests stay offline.
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "series": series,
    }
    cpi_statfin._write_cache(conn, data)
