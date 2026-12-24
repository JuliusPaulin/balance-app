"""The Subscriptions page's endpoints, driven over HTTP.

Three of these cover a door that only opened one way. `recurring_dismissed` was
written by a ✕ on every row and read by nothing the user could reach: detection
dropped the series without a word and took its cost out of the headline with it,
so a misclick removed a real charge from the app's own count of what is paid
each month, invisibly and for good. The un-hide endpoint had existed all along
with nothing calling it.
"""
from datetime import date, timedelta

import pytest

from services.recurring import GROUP_BILL, GROUP_SUBSCRIPTION, signature
from tests.helpers import cat_id


def _series(client, store, category_id, amount, months, day=4):
    """Post `months` monthly charges ending last month, so the series is live."""
    start = date.today().replace(day=1) - timedelta(days=30 * months)
    for k in range(months):
        d = start + timedelta(days=30 * k)
        r = client.post("/api/transactions", json={
            "date": d.isoformat(), "store": store, "category_id": category_id,
            "amount": -abs(amount), "type": "expense"})
        assert r.status_code in (200, 201), r.data


# ── What the page reads ─────────────────────────────────────────────────
def test_recurring_reports_groups_and_a_subscription_only_headline(client):
    _series(client, "Netflix", cat_id(client, "Entertainment"), 16.0, 10)
    _series(client, "Vuokra Oy", cat_id(client, "Rent"), 1250.0, 10)

    data = client.get("/api/recurring").get_json()
    by_store = {i["store"]: i for i in data["items"]}
    assert by_store["Netflix"]["group"] == GROUP_SUBSCRIPTION
    assert by_store["Vuokra Oy"]["group"] == GROUP_BILL

    s = data["summary"]
    assert s["monthly_total"] < 100          # the rent is not in it
    assert s["groups"][GROUP_BILL]["monthly_total"] > 1000
    assert s["active_count"] == 1


def test_recurring_reports_what_is_hidden(client):
    """Hidden series ride along with the visible ones, or nothing names them."""
    _series(client, "Netflix", cat_id(client, "Entertainment"), 16.0, 10)
    sig = signature("Netflix", "monthly")

    before = client.get("/api/recurring").get_json()
    assert before["dismissed"] == []

    assert client.post("/api/recurring/dismiss",
                       json={"signature": sig}).status_code == 201
    after = client.get("/api/recurring").get_json()
    assert [i["store"] for i in after["items"]] == []      # gone from the table
    assert len(after["dismissed"]) == 1                    # and named as hidden
    assert after["dismissed"][0]["signature"] == sig
    assert after["dismissed"][0]["store"] == "netflix"
    assert after["dismissed"][0]["cadence"] == "monthly"


def test_a_hidden_series_can_come_back(client):
    _series(client, "Netflix", cat_id(client, "Entertainment"), 16.0, 10)
    sig = signature("Netflix", "monthly")
    client.post("/api/recurring/dismiss", json={"signature": sig})
    assert client.get("/api/recurring").get_json()["summary"]["monthly_total"] == 0

    assert client.delete(f"/api/recurring/dismiss/{sig}").status_code == 204
    back = client.get("/api/recurring").get_json()
    assert [i["store"] for i in back["items"]] == ["Netflix"]
    assert back["dismissed"] == []
    assert back["summary"]["monthly_total"] > 0


# ── Moving a series between groups ──────────────────────────────────────
def test_group_override_round_trip(client):
    _series(client, "Kuntokeskus", cat_id(client, "Exercise"), 34.0, 10)
    sig = signature("Kuntokeskus", "monthly")

    assert client.get("/api/recurring").get_json()["summary"]["monthly_total"] > 30

    r = client.put("/api/recurring/group",
                   json={"signature": sig, "group": GROUP_BILL})
    assert r.status_code == 200
    moved = client.get("/api/recurring").get_json()
    item = moved["items"][0]
    assert item["group"] == GROUP_BILL and item["moved"] is True
    assert moved["summary"]["monthly_total"] == 0
    assert moved["summary"]["groups"][GROUP_BILL]["monthly_total"] > 30

    # Clearing hands the row back to the category's own answer.
    assert client.put("/api/recurring/group",
                      json={"signature": sig, "group": None}).status_code == 200
    back = client.get("/api/recurring").get_json()
    assert back["items"][0]["group"] == GROUP_SUBSCRIPTION
    assert back["items"][0]["moved"] is False
    assert back["summary"]["monthly_total"] > 30


def test_group_override_rejects_an_invented_group(client):
    r = client.put("/api/recurring/group",
                   json={"signature": "x|monthly", "group": "whatever"})
    assert r.status_code == 400
    assert "group must be one of" in r.get_json()["error"]


def test_group_override_needs_a_signature(client):
    assert client.put("/api/recurring/group",
                      json={"group": GROUP_BILL}).status_code == 400


# ── What subscriptions cost, month by month ─────────────────────────────
def test_history_sums_the_real_charges_not_todays_total(client):
    """The point of the chart: a price rise has to step, not flatten.

    Projecting the current monthly cost backwards would draw twelve identical
    bars and answer nothing. Each month is the transactions that actually landed
    in it.
    """
    ent = cat_id(client, "Entertainment")
    start = date.today().replace(day=1) - timedelta(days=30 * 10)
    for k in range(10):
        d = start + timedelta(days=30 * k)
        client.post("/api/transactions", json={
            "date": d.isoformat(), "store": "Netflix", "category_id": ent,
            "amount": -(10.0 if k < 5 else 20.0), "type": "expense"})

    data = client.get("/api/recurring/history?months=12").get_json()
    assert len(data["months"]) == 12
    assert [m["month"] for m in data["months"]] == sorted(m["month"] for m in data["months"])
    charged = [m["total"] for m in data["months"] if m["total"] > 0]
    assert charged, "the series should show up in the months it charged"
    assert min(charged) < 15 < max(charged), "the price rise must step"


def test_history_ignores_bills_and_income(client):
    """The chart is named after the subscriptions, so it counts only those."""
    _series(client, "Vuokra Oy", cat_id(client, "Rent"), 1250.0, 10)
    data = client.get("/api/recurring/history?months=12").get_json()
    assert all(m["total"] == 0 for m in data["months"])


def test_history_months_are_clamped(client):
    assert len(client.get("/api/recurring/history?months=0").get_json()["months"]) == 1
    assert len(client.get("/api/recurring/history?months=999").get_json()["months"]) == 36
    assert len(client.get("/api/recurring/history?months=nope").get_json()["months"]) == 12


def test_recurring_rejects_minimum_occurrences_below_two(client):
    for minimum in (0, 1):
        res = client.get(f"/api/recurring?min_occurrences={minimum}")
        assert res.status_code == 400
        assert "at least 2" in res.get_json()["error"]


def test_recurring_exposes_import_anchor_metadata(client):
    ent = cat_id(client, "Entertainment")
    for k in range(8):
        d = date(2025, 3, 1) + timedelta(days=30 * k)
        client.post("/api/transactions", json={
            "date": d.isoformat(), "store": "Netflix", "category_id": ent,
            "amount": -16.0, "type": "expense"})
    # Statement closed out through the end of the last month.
    last = date(2025, 3, 1) + timedelta(days=30 * 7)
    client.post("/api/transactions", json={
        "date": f"{last.year:04d}-{last.month:02d}-28", "store": "Corner Shop",
        "category_id": cat_id(client, "Groceries"), "amount": -5.0,
        "type": "expense"})

    data = client.get("/api/recurring").get_json()
    assert data["latest_imported_month"] == f"{last.year:04d}-{last.month:02d}"
    assert data["reference_date"].startswith(data["latest_imported_month"])
    assert "summary" in data and "items" in data


# ── Per-month calendar ──────────────────────────────────────────────────
def _post_monthly(client, store, category_id, amount, months, day=4,
                  end=None):
    """Post `months` charges ending on `end` (default: last month)."""
    end = end or (date.today().replace(day=1) - timedelta(days=1))
    # Walk back so the last charge lands in end's month on `day`.
    y, m = end.year, end.month
    for k in range(months - 1, -1, -1):
        # k=0 → oldest
        pass
    start_y, start_m = y, m
    for _ in range(months - 1):
        start_m -= 1
        if start_m == 0:
            start_y, start_m = start_y - 1, 12
    cy, cm = start_y, start_m
    for _ in range(months):
        d = date(cy, cm, min(day, 28))
        r = client.post("/api/transactions", json={
            "date": d.isoformat(), "store": store, "category_id": category_id,
            "amount": -abs(amount), "type": "expense"})
        assert r.status_code in (200, 201), r.data
        cm += 1
        if cm == 13:
            cy, cm = cy + 1, 1
    return f"{end.year:04d}-{end.month:02d}"


def test_calendar_defaults_to_latest_imported_month(client):
    ent = cat_id(client, "Entertainment")
    end = date(2025, 11, 30)
    _post_monthly(client, "Netflix", ent, 16.0, 8, day=4, end=end)
    # Push latest import through Nov 30 with a non-subscription row.
    client.post("/api/transactions", json={
        "date": "2025-11-30", "store": "Corner Shop",
        "category_id": cat_id(client, "Groceries"), "amount": -9.0,
        "type": "expense"})

    data = client.get("/api/recurring/calendar").get_json()
    assert data["month"] == "2025-11"
    assert data["latest_imported_month"] == "2025-11"
    assert data["available_months"]["min"] is not None
    assert data["available_months"]["max"] == "2025-11"
    assert any(c["store"] == "Netflix" for c in data["charges"])
    assert data["summary"]["month_total"] == pytest.approx(16.0)
    assert data["summary"]["charge_count"] == 1
    assert data["summary"]["active_subscriptions_count"] >= 1
    assert data["summary"]["top_category"]["name"] == "Entertainment"


def test_calendar_historical_month_and_prev_delta(client):
    ent = cat_id(client, "Entertainment")
    end = date(2025, 11, 30)
    _post_monthly(client, "Netflix", ent, 16.0, 6, day=4, end=end)
    # October had an extra charge under a second subscription.
    client.post("/api/transactions", json={
        "date": "2025-10-12", "store": "Spotify", "category_id": ent,
        "amount": -10.99, "type": "expense"})
    for k in range(5):
        d = date(2025, 6, 12) + timedelta(days=30 * k)
        if d.month == 10 and d.year == 2025:
            continue  # already posted
        client.post("/api/transactions", json={
            "date": d.isoformat(), "store": "Spotify", "category_id": ent,
            "amount": -10.99, "type": "expense"})

    nov = client.get("/api/recurring/calendar?month=2025-11").get_json()
    oct_ = client.get("/api/recurring/calendar?month=2025-10").get_json()
    assert nov["month"] == "2025-11"
    assert oct_["month"] == "2025-10"
    assert oct_["summary"]["month_total"] > nov["summary"]["month_total"]
    assert nov["summary"]["prev_month_total"] == oct_["summary"]["month_total"]
    assert nov["summary"]["delta_vs_prev_month"] == pytest.approx(
        nov["summary"]["month_total"] - nov["summary"]["prev_month_total"])


def test_calendar_merges_merchant_variants_into_charges(client):
    ent = cat_id(client, "Entertainment")
    end = date(2025, 11, 20)
    # Build a Spotify series under rotating *ref descriptors.
    y, m = 2025, 4
    for k in range(8):
        d = date(y, m, 6)
        store = f"SPOTIFY*{k:04X}REF"
        client.post("/api/transactions", json={
            "date": d.isoformat(), "store": store, "category_id": ent,
            "amount": -10.99, "type": "expense"})
        m += 1
        if m == 13:
            y, m = y + 1, 1
    client.post("/api/transactions", json={
        "date": "2025-11-30", "store": "Corner Shop",
        "category_id": cat_id(client, "Groceries"), "amount": -3.0,
        "type": "expense"})

    data = client.get("/api/recurring/calendar?month=2025-11").get_json()
    spot = [c for c in data["charges"] if "spotify" in c["raw_store"].lower()]
    assert len(spot) == 1
    assert spot[0]["share_pct"] == pytest.approx(100.0)
    assert spot[0]["signature"] == "spotify|monthly"
    assert "raw_store" in spot[0] and spot[0]["raw_store"].startswith("SPOTIFY*")


def test_calendar_empty_month(client):
    ent = cat_id(client, "Entertainment")
    _post_monthly(client, "Netflix", ent, 16.0, 6, day=4, end=date(2025, 11, 30))
    data = client.get("/api/recurring/calendar?month=2024-01").get_json()
    assert data["month"] == "2024-01"
    assert data["charges"] == []
    assert data["summary"]["month_total"] == 0.0
    assert data["summary"]["charge_count"] == 0
    assert data["summary"]["top_category"] is None
    assert data["summary"]["daily_average"] == 0.0


def test_calendar_rejects_bad_month(client):
    assert client.get("/api/recurring/calendar?month=2025-13").status_code == 400
    assert client.get("/api/recurring/calendar?month=nope").status_code == 400


def test_history_anchors_to_latest_imported_month(client):
    ent = cat_id(client, "Entertainment")
    _post_monthly(client, "Netflix", ent, 16.0, 6, day=4, end=date(2025, 11, 30))
    data = client.get("/api/recurring/history?months=6").get_json()
    assert data["latest_imported_month"] == "2025-11"
    assert data["months"][-1]["month"] == "2025-11"
    assert len(data["months"]) == 6
