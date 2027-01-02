"""Personal CPI — StatFin parse/cache, category weighting, API, fallback."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import config
from data.schema import db_conn
from services import cpi as cpi_service
from services import cpi_statfin
from tests.helpers import add_tx, cat_id

FIXTURE = Path(__file__).parent / "fixtures" / "statfin_cpi_15b5.json"


class _FakeResp:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _FakeSession:
    def __init__(self, payload):
        self.payload = payload
        self.calls = 0

    def post(self, url, json=None, timeout=None):
        self.calls += 1
        return _FakeResp(self.payload)


def _seed_cache(conn):
    cpi_service.seed_cpi_cache_from_fixture(conn, FIXTURE)


def _add_receipt(conn, uid, *, merchant, receipt_date, total, items, tx_id=None):
    rid = conn.execute(
        """INSERT INTO receipts
               (user_id, merchant, receipt_date, total, source_type, transaction_id,
                match_status)
           VALUES (%s, %s, %s, %s, 'csv', %s, %s) RETURNING id""",
        (uid, merchant, receipt_date, total, tx_id,
         "auto" if tx_id else "unmatched"),
    ).fetchone()["id"]
    for i, it in enumerate(items):
        conn.execute(
            """INSERT INTO receipt_items
                   (receipt_id, name, quantity, unit_price, total_price, sort_order)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (rid, it["name"], it.get("quantity"), it.get("unit_price"),
             it["total_price"], i),
        )
    return rid


def test_parse_statfin_fixture_and_official_yoy():
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    series = cpi_statfin.parse_jsonstat2(payload)
    assert "SSS" in series
    assert series["SSS"]["2026-01"]["annual_pct"] == 1.6
    assert abs(cpi_statfin.official_yoy(series, "2026-01") - 1.6) < 1e-9
    assert cpi_statfin.point_figure(series, "01", "2026-01") > 100


def test_statfin_fetch_uses_session_and_caches(client):
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    session = _FakeSession(payload)
    with db_conn() as conn:
        data = cpi_statfin.get_cached_cpi(
            conn, force=True, session=session, coicops=["SSS", "01"],
        )
        assert session.calls == 1
        assert "SSS" in data["series"]
        # Second call within TTL hits cache — no new POST.
        data2 = cpi_statfin.get_cached_cpi(conn, session=session)
        assert session.calls == 1
        assert data2["series"]["SSS"]["2026-01"]["annual_pct"] == 1.6
        # Offline still works from cache.
        offline = cpi_statfin.get_cached_cpi(conn, offline=True, session=session)
        assert session.calls == 1
        assert offline["series"]["SSS"]


def test_category_weighting_drops_zero_spend(client):
    """Gas with no spend drops out; Utilities maps to electricity sub-index."""
    uid = config.LOCAL_USER_ID
    groceries = cat_id(client, "Groceries")
    utilities = cat_id(client, "Utilities")
    rent = cat_id(client, "Rent")
    # Spend in as_of and the year-before weight month.
    for month, g, u, r in (
        ("2025-01", 100, 50, 800),
        ("2026-01", 110, 55, 820),
    ):
        add_tx(client, f"{month}-10", "Shop", groceries, g)
        add_tx(client, f"{month}-11", "Electric", utilities, u)
        add_tx(client, f"{month}-01", "Landlord", rent, r)
    # Deliberately no Gas transactions.

    with db_conn() as conn:
        _seed_cache(conn)
        result = cpi_service.compute_personal_cpi(
            conn, uid, as_of="2026-01", months=14,
            today=date(2026, 2, 15), offline=True,
        )
    assert result["finland_yoy"] == 1.6
    assert result["personal_yoy"] is not None
    # Thin receipts → category layer only.
    assert result["grocery_layer_active"] is False
    assert "not enough receipt" in result["basis"]
    codes = {c["key"].replace("coicop:", "") for c in result["contributors"]}
    assert "0722" not in codes  # Gas / petrol absent


def test_grocery_layer_and_split_bills(client):
    uid = config.LOCAL_USER_ID
    groceries = cat_id(client, "Groceries")
    utilities = cat_id(client, "Utilities")

    # Enough category spend so the blend has a non-grocery leg.
    for month in ("2025-01", "2025-02", "2025-03", "2026-01", "2026-02", "2026-03"):
        add_tx(client, f"{month}-05", "Shop", groceries, 200)
        add_tx(client, f"{month}-06", "Electric", utilities, 80)

    # Split grocery receipt: half share, unit price stays full.
    tx = client.post("/api/transactions", json={
        "date": "2025-01-15", "store": "K-Market", "category_id": groceries,
        "amount": 5.0, "original_amount": 10.0, "type": "expense",
    }).get_json()

    with db_conn() as conn:
        _seed_cache(conn)
        # 8+ receipts across 3+ months with overlapping products.
        # Five+ overlapping products so sufficiency clears MIN_OVERLAP_PAIRS.
        catalog = [
            ("2025-01-15", "Pirkka Coffee 500g", 5.0, tx["id"]),
            ("2025-02-10", "Pirkka Milk 1l", 1.2, None),
            ("2025-02-20", "Barilla Spaghetti 500g", 1.9, None),
            ("2025-03-05", "Valio Butter 500g", 3.5, None),
            ("2025-03-10", "Rainbow Oats 1kg", 1.5, None),
            ("2025-03-15", "Pirkka Sugar 1kg", 1.1, None),
            ("2025-03-20", "Pirkka Coffee 500g", 5.0, None),
            ("2026-01-15", "Pirkka Coffee 400g", 5.0, None),  # shrinkflation
            ("2026-02-10", "Pirkka Milk 1l", 1.4, None),
            ("2026-02-20", "Barilla Spaghetti 500g", 2.1, None),
            ("2026-03-05", "Valio Butter 500g", 3.8, None),
            ("2026-03-10", "Rainbow Oats 1kg", 1.7, None),
            ("2026-03-15", "Pirkka Sugar 1kg", 1.2, None),
            ("2026-03-20", "Pirkka Coffee 400g", 5.1, None),
        ]
        for d, name, total, tx_id in catalog:
            _add_receipt(
                conn, uid, merchant="K-Market", receipt_date=d, total=total,
                tx_id=tx_id,
                items=[{
                    "name": name, "quantity": 1,
                    "unit_price": total, "total_price": total,
                }],
            )
        result = cpi_service.compute_personal_cpi(
            conn, uid, as_of="2026-03", months=16,
            today=date(2026, 4, 2), offline=True,
        )

    assert result["grocery_layer_active"] is True
    assert result["sufficiency"]["n_receipts"] >= 8
    assert "receipts" in result["basis"]
    assert result["personal_yoy"] is not None
    # Coffee shrinkflation should surface among grocery contributors/products.
    coffee = [p for p in result["products"] if "coffee" in p["key"]]
    assert coffee, result["products"]
    assert coffee[0]["change_pct"] is not None and coffee[0]["change_pct"] > 0
    assert coffee[0]["unit"] == "kg"
    assert coffee[0]["unit_label"] == "€/kg"
    assert coffee[0]["first_date"]
    assert coffee[0]["last_date"]
    # Sparse months: personal_index only on receipt months; chained kept aside.
    obs = [h for h in result["history"] if h.get("observed")]
    assert obs
    for h in result["history"]:
        if not h["observed"]:
            assert h["personal_index"] is None
        elif h["personal_index_chained"] is not None:
            assert h["personal_index"] == h["personal_index_chained"]


def test_api_summary_and_history(client):
    with db_conn() as conn:
        _seed_cache(conn)
    # No spend yet — still returns a shaped payload.
    res = client.get("/api/cpi/summary?as_of=2026-01&offline=1")
    assert res.status_code == 200, res.get_json()
    body = res.get_json()
    assert body["as_of"] == "2026-01"
    assert body["finland_yoy"] == 1.6
    assert body["finland_as_of"] == "2026-01"
    assert "basis" in body

    hist = client.get("/api/cpi/history?as_of=2026-01&offline=1")
    assert hist.status_code == 200
    data = hist.get_json()
    assert isinstance(data["history"], list) and data["history"]
    assert data["method"].startswith("chained Laspeyres")
    assert all("observed" in row for row in data["history"])

    mapping = client.get("/api/cpi/category-map").get_json()
    assert any(i["category"] == "Groceries" and i["coicop"] == "01"
               for i in mapping["items"])

    edited = client.put("/api/cpi/category-map", json={
        "category": "Gas", "coicop": "0722", "label": "Fuels (test)",
    })
    assert edited.status_code == 200
    assert any(i["category"] == "Gas" and i["coicop"] == "0722"
               for i in edited.get_json()["items"])


def test_as_of_is_last_completed_month_not_statfin_lag(client, monkeypatch):
    """Dashboard framing follows the calendar, not StatFin's publish lag."""
    with db_conn() as conn:
        _seed_cache(conn)

    from datetime import date as date_cls
    from services import cpi as cpi_service

    with db_conn() as conn:
        # Fixture has through 2026-12; "today" in Jan 2027 → as_of Dec 2026.
        result = cpi_service.compute_personal_cpi(
            conn, config.LOCAL_USER_ID,
            today=date_cls(2027, 1, 15), offline=True,
        )
    assert result["as_of"] == "2026-12"
    assert result["finland_as_of"] == "2026-12"
    assert result["finland_yoy"] == 1.6


def _drop_cached_month(conn, month: str) -> None:
    row = conn.execute(
        "SELECT payload FROM cpi_cache WHERE cache_key = %s",
        (cpi_statfin.CACHE_KEY,),
    ).fetchone()
    payload = json.loads(row["payload"])
    for months in (payload.get("series") or {}).values():
        months.pop(month, None)
    conn.execute(
        "UPDATE cpi_cache SET payload = %s WHERE cache_key = %s",
        (json.dumps(payload), cpi_statfin.CACHE_KEY),
    )


def test_finland_yoy_falls_back_when_statfin_lags_as_of(client):
    """as_of stays the last completed month; Finland uses the latest print."""
    with db_conn() as conn:
        _seed_cache(conn)
        _drop_cached_month(conn, "2026-12")
        result = cpi_service.compute_personal_cpi(
            conn, config.LOCAL_USER_ID,
            today=date(2027, 1, 2), offline=True,
        )
    assert result["as_of"] == "2026-12"
    assert result["finland_as_of"] == "2026-11"
    assert result["finland_yoy"] == 1.6
    assert result["official"]["error"] is None
    # History stays honest: December has no official print.
    dec = next(h for h in result["history"] if h["month"] == "2026-12")
    assert dec["finland_yoy"] is None

    summary = client.get("/api/cpi/summary?as_of=2026-12&offline=1").get_json()
    assert summary["as_of"] == "2026-12"
    assert summary["finland_as_of"] == "2026-11"
    assert summary["finland_yoy"] == 1.6


def test_schema_has_cpi_tables(client):
    with db_conn() as conn:
        tables = {
            r["name"] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    assert "cpi_cache" in tables
    assert "cpi_category_map" in tables


def test_personal_cpi_ai_tool(client, monkeypatch):
    with db_conn() as conn:
        _seed_cache(conn)

    # Never hit the live PxWeb API from this unit test.
    def _no_network(*args, **kwargs):
        raise cpi_statfin.StatFinError("network disabled in test")

    monkeypatch.setattr(cpi_statfin, "fetch_cpi", _no_network)
    from ai.tools import personal_cpi
    out = personal_cpi(as_of="2026-01")
    assert out["as_of"] == "2026-01"
    assert out["finland_as_of"] == "2026-01"
    assert out["finland_yoy"] == 1.6
    assert out["finland_yoy_pct"]
    assert "basis" in out
