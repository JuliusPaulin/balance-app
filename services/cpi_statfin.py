"""Statistics Finland CPI via PxWeb — fetch, parse, cache.

Table: ``StatFin/khi/15b5.px`` (Consumer Price Index 2025=100).
Offline: any prior cache answers; a failed refresh leaves it untouched.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Iterable

import requests


PXWEB_URL = (
    "https://pxdata.stat.fi/PxWeb/api/v1/en/StatFin/khi/15b5.px"
)
# Headline + the COICOP codes the default category map references.
DEFAULT_COICOPS = (
    "SSS", "01", "03", "0411", "043", "0444", "0451",
    "06", "0711", "0722", "0723", "0724", "073", "0733",
    "081", "0832", "09", "1111", "121", "13",
)
CACHE_KEY = "statfin_cpi_15b5"
TTL_SECONDS = 86400


class StatFinError(RuntimeError):
    """PxWeb refused or returned a shape we cannot read."""


def month_to_px(month: str) -> str:
    """'2026-01' → '2026M01'."""
    return f"{month[:4]}M{month[5:7]}"


def px_to_month(code: str) -> str:
    """'2026M01' → '2026-01'."""
    return f"{code[:4]}-{code[5:7]}"


def build_query(coicops: Iterable[str], *, last_n: int = 36) -> dict:
    codes = list(dict.fromkeys(coicops))  # stable unique
    return {
        "query": [
            {
                "code": "timeperiod_m",
                "selection": {"filter": "top", "values": [str(last_n)]},
            },
            {
                "code": "coicop_46_20231201",
                "selection": {"filter": "item", "values": codes},
            },
            {
                "code": "contentscode",
                "selection": {
                    "filter": "item",
                    "values": ["ip_khi", "vm_khi"],
                },
            },
        ],
        "response": {"format": "json-stat2"},
    }


def parse_jsonstat2(payload: dict) -> dict[str, dict[str, dict]]:
    """Return ``{coicop: {month: {point, annual_pct}}}``.

    Accepts a PxWeb json-stat2 body. Missing cells become absent keys.
    """
    if not isinstance(payload, dict) or "value" not in payload:
        raise StatFinError("PxWeb response missing json-stat2 value array")
    ids = payload.get("id") or []
    size = payload.get("size") or []
    dim = payload.get("dimension") or {}
    values = payload.get("value") or []
    if "timeperiod_m" not in ids or "coicop_46_20231201" not in ids:
        raise StatFinError("PxWeb response missing expected dimensions")
    if "contentscode" not in ids:
        raise StatFinError("PxWeb response missing contentscode dimension")

    indexes = []
    labels = []
    for code in ids:
        cat = dim[code]["category"]
        # index maps code → position; invert to position → code
        inv = {int(v): k for k, v in cat["index"].items()}
        indexes.append(inv)
        labels.append(cat.get("label") or {})

    def at(pos_tuple):
        # row-major flat index
        idx = 0
        for i, p in enumerate(pos_tuple):
            idx = idx * size[i] + p
        if idx >= len(values):
            return None
        return values[idx]

    time_i = ids.index("timeperiod_m")
    coicop_i = ids.index("coicop_46_20231201")
    content_i = ids.index("contentscode")

    out: dict[str, dict[str, dict]] = {}
    # Iterate every combination.
    ranges = [range(n) for n in size]
    # Nested loops via recursive product without importing itertools for clarity
    # of the dimension order — itertools.product is fine and clearer:
    from itertools import product

    content_pos = {code: pos for pos, code in indexes[content_i].items()}
    ip_pos = content_pos.get("ip_khi")
    vm_pos = content_pos.get("vm_khi")

    for coords in product(*ranges):
        # Only walk the point-figure slice; pull annual beside it.
        if ip_pos is None or coords[content_i] != ip_pos:
            continue
        coicop = indexes[coicop_i][coords[coicop_i]]
        month = px_to_month(indexes[time_i][coords[time_i]])
        point = at(coords)
        annual = None
        if vm_pos is not None:
            vm_coords = list(coords)
            vm_coords[content_i] = vm_pos
            annual = at(tuple(vm_coords))
        if point is None:
            continue
        try:
            point_f = float(point)
        except (TypeError, ValueError):
            continue
        entry = {"point": point_f, "annual_pct": None, "label": labels[coicop_i].get(coicop)}
        if annual is not None:
            try:
                entry["annual_pct"] = float(annual)
            except (TypeError, ValueError):
                pass
        out.setdefault(coicop, {})[month] = entry
    return out


def fetch_cpi(
    coicops: Iterable[str] | None = None,
    *,
    last_n: int = 36,
    session=None,
) -> dict:
    """POST to PxWeb and return parsed series plus fetch metadata."""
    codes = list(coicops) if coicops is not None else list(DEFAULT_COICOPS)
    query = build_query(codes, last_n=last_n)
    http = session or requests
    try:
        res = http.post(PXWEB_URL, json=query, timeout=(5, 30))
        res.raise_for_status()
        payload = res.json()
    except (requests.RequestException, ValueError) as exc:
        raise StatFinError(f"Could not fetch Statistics Finland CPI: {exc}") from exc
    series = parse_jsonstat2(payload)
    return {
        "source": "Statistics Finland",
        "table": "StatFin/khi/15b5.px",
        "base": "2025=100",
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "series": series,
    }


def _read_cache(conn) -> dict | None:
    row = conn.execute(
        "SELECT payload, refreshed_at, status FROM cpi_cache "
        "WHERE cache_key = %s",
        (CACHE_KEY,),
    ).fetchone()
    if not row or row["status"] != "ok":
        return None
    try:
        data = json.loads(row["payload"])
    except (TypeError, ValueError):
        return None
    data = dict(data)
    data["cached_at"] = row["refreshed_at"]
    return data


def _write_cache(conn, data: dict) -> None:
    conn.execute(
        "INSERT INTO cpi_cache (cache_key, payload, refreshed_at, status) "
        "VALUES (%s, %s, %s, 'ok') "
        "ON CONFLICT (cache_key) DO UPDATE SET "
        "payload = excluded.payload, refreshed_at = excluded.refreshed_at, "
        "status = 'ok'",
        (CACHE_KEY, json.dumps(data), data.get("fetched_at")
         or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
    )


def _cache_age_seconds(cached_at: str | None) -> float | None:
    if not cached_at:
        return None
    try:
        # Accept both 'Z' and sqlite datetime('now') forms.
        text = cached_at.replace("Z", "+00:00")
        if "T" not in text and " " in text:
            text = text.replace(" ", "T", 1) + "+00:00"
        then = datetime.fromisoformat(text)
        if then.tzinfo is None:
            then = then.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - then).total_seconds()
    except ValueError:
        return None


def get_cached_cpi(conn, *, offline: bool = False, force: bool = False,
                   coicops: Iterable[str] | None = None,
                   session=None) -> dict:
    """Return CPI series, refreshing when stale unless ``offline``.

    Always prefers a usable cache over raising when the network fails.
    """
    cached = _read_cache(conn)
    age = _cache_age_seconds((cached or {}).get("cached_at")
                             or (cached or {}).get("fetched_at"))
    fresh = cached is not None and age is not None and age < TTL_SECONDS
    if cached and (offline or (fresh and not force)):
        return cached
    if offline:
        if cached:
            return cached
        raise StatFinError("No cached Statistics Finland CPI and offline=True")
    try:
        data = fetch_cpi(coicops, session=session)
        _write_cache(conn, data)
        data["cached_at"] = data["fetched_at"]
        return data
    except StatFinError:
        if cached:
            cached = dict(cached)
            cached["stale"] = True
            return cached
        raise


def official_yoy(series: dict, month: str, coicop: str = "SSS") -> float | None:
    """Annual % change from the cached series, preferring StatFin's own vm_khi."""
    entry = (series.get(coicop) or {}).get(month)
    if not entry:
        return None
    if entry.get("annual_pct") is not None:
        return float(entry["annual_pct"])
    prev = (series.get(coicop) or {}).get(
        f"{int(month[:4]) - 1}-{month[5:7]}"
    )
    if not prev or not prev.get("point"):
        return None
    return (float(entry["point"]) / float(prev["point"]) - 1.0) * 100.0


def latest_official_month(series: dict, as_of: str, coicop: str = "SSS") -> str | None:
    """Latest published month on or before ``as_of`` that has a YoY figure.

    StatFin publishes with a lag: on 2 Jan the last completed calendar month
    is December, while table 15b5 may still end in November. The Personal CPI
    card stays on the calendar month; the Finland comparison uses this month
    so it does not go blank while the official series is one print behind.
    """
    months = series.get(coicop) or {}
    for month in sorted((m for m in months if m <= as_of), reverse=True):
        if official_yoy(series, month, coicop) is not None:
            return month
    return None


def point_figure(series: dict, coicop: str, month: str) -> float | None:
    entry = (series.get(coicop) or {}).get(month)
    if not entry or entry.get("point") is None:
        return None
    return float(entry["point"])
