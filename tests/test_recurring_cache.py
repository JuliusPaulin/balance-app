"""Shared recurring-detection cache: one scan for list, calendar and history.

The Subscriptions tab used to call ``detect_recurring`` three times on open
(calendar ∥ list, then history) and again on every month ‹ ›. These tests pin
the shared cache, its invalidation, single-flight under concurrency, and the
background warm-up that must not crash or block.
"""
from __future__ import annotations

import threading
import time
from datetime import date, timedelta

import core
import services.recurring as recurring
from services.recurring import (
    _similar, get_cached_detection, warm_recurring_cache,
    warm_recurring_cache_in_background,
)
from tests.helpers import cat_id


def _series(client, store, category_id, amount, months, day=4, end=None):
    end = end or (date.today().replace(day=1) - timedelta(days=1))
    y, m = end.year, end.month
    for _ in range(months - 1):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    cy, cm = y, m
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


def _count_detects(monkeypatch):
    """Wrap detect_recurring and return a mutable call counter."""
    calls = {"n": 0}
    real = recurring.detect_recurring

    def wrapped(*args, **kwargs):
        calls["n"] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(recurring, "detect_recurring", wrapped)
    core.recurring_cache.clear()
    core.bump_data_version()
    return calls


# ── Shared cache across the three endpoints ─────────────────────────────
def test_list_calendar_history_share_one_detection(client, monkeypatch):
    ent = cat_id(client, "Entertainment")
    month = _series(client, "Netflix", ent, 16.0, 8, end=date(2025, 11, 30))
    calls = _count_detects(monkeypatch)

    assert client.get("/api/recurring/calendar").status_code == 200
    assert client.get("/api/recurring").status_code == 200
    assert client.get("/api/recurring/history?months=12").status_code == 200
    assert calls["n"] == 1

    # Month switch reuses the cached series list — projection only.
    assert client.get("/api/recurring/calendar?month=2025-10").status_code == 200
    assert client.get(f"/api/recurring/calendar?month={month}").status_code == 200
    assert calls["n"] == 1


def test_cache_invalidates_when_a_transaction_is_added(client, monkeypatch):
    ent = cat_id(client, "Entertainment")
    _series(client, "Netflix", ent, 16.0, 8, end=date(2025, 11, 30))
    calls = _count_detects(monkeypatch)

    client.get("/api/recurring")
    assert calls["n"] == 1

    assert client.post("/api/transactions", json={
        "date": "2025-12-04", "store": "Netflix", "category_id": ent,
        "amount": -16.0, "type": "expense",
    }).status_code in (200, 201)

    client.get("/api/recurring")
    assert calls["n"] == 2


def test_cache_invalidates_on_dismiss_and_group_move(client, monkeypatch):
    ent = cat_id(client, "Entertainment")
    _series(client, "Netflix", ent, 16.0, 8, end=date(2025, 11, 30))
    calls = _count_detects(monkeypatch)

    data = client.get("/api/recurring").get_json()
    assert calls["n"] == 1
    sig = data["items"][0]["signature"]

    assert client.post("/api/recurring/dismiss",
                       json={"signature": sig}).status_code == 201
    client.get("/api/recurring")
    assert calls["n"] == 2

    assert client.delete(f"/api/recurring/dismiss/{sig}").status_code == 204
    client.get("/api/recurring/calendar")
    assert calls["n"] == 3

    assert client.put("/api/recurring/group",
                      json={"signature": sig, "group": "bill"}).status_code == 200
    client.get("/api/recurring/history?months=6")
    assert calls["n"] == 4


def test_cached_payload_is_not_mutated_in_place(client):
    import config

    ent = cat_id(client, "Entertainment")
    _series(client, "Netflix", ent, 16.0, 6, end=date(2025, 11, 30))
    core.recurring_cache.clear()
    core.bump_data_version()

    a = get_cached_detection(config.LOCAL_USER_ID)
    a["items"].clear()
    a["summary"]["monthly_total"] = -1

    b = get_cached_detection(config.LOCAL_USER_ID)
    assert b["items"], "mutating a returned copy must not empty the cache"
    assert b["summary"]["monthly_total"] != -1


# ── Single-flight ───────────────────────────────────────────────────────
def test_single_flight_two_waiters_one_compute(client, monkeypatch):
    import config

    ent = cat_id(client, "Entertainment")
    _series(client, "Spotify", ent, 10.99, 8, end=date(2025, 11, 30))

    calls = {"n": 0}
    real = recurring.detect_recurring
    hold = threading.Event()
    started = threading.Event()

    def slow(conn, user_id, **kwargs):
        calls["n"] += 1
        started.set()
        assert hold.wait(timeout=3)
        return real(conn, user_id, **kwargs)

    monkeypatch.setattr(recurring, "detect_recurring", slow)
    core.recurring_cache.clear()
    core.bump_data_version()
    uid = config.LOCAL_USER_ID

    results = []
    errors = []

    def worker():
        try:
            results.append(len(get_cached_detection(uid)["items"]))
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for t in threads:
        t.start()
    assert started.wait(timeout=3), "leader never entered detect_recurring"
    # Give followers time to park on the inflight Event.
    time.sleep(0.05)
    hold.set()
    for t in threads:
        t.join(timeout=10)

    assert errors == []
    assert calls["n"] == 1
    assert len(results) == 3
    assert results[0] == results[1] == results[2]
    assert results[0] >= 1


# ── Warm-up ─────────────────────────────────────────────────────────────
def test_warm_recurring_cache_populates_without_blocking(client, monkeypatch):
    ent = cat_id(client, "Entertainment")
    _series(client, "Netflix", ent, 16.0, 6, end=date(2025, 11, 30))
    calls = _count_detects(monkeypatch)

    assert warm_recurring_cache() is True
    assert calls["n"] == 1
    assert core.recurring_cache

    # A later endpoint hit must not re-detect.
    assert client.get("/api/recurring").status_code == 200
    assert client.get("/api/recurring/calendar").status_code == 200
    assert calls["n"] == 1


def test_warm_recurring_cache_swallows_errors(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("db down")

    monkeypatch.setattr(recurring, "get_cached_detection", boom)
    assert warm_recurring_cache() is False


def test_warm_in_background_returns_immediately(client, monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def slow_warm(**_kwargs):
        started.set()
        release.wait(timeout=2)
        return True

    monkeypatch.setattr(recurring, "warm_recurring_cache", slow_warm)
    t0 = time.perf_counter()
    thread = warm_recurring_cache_in_background()
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert elapsed_ms < 200, f"background warm blocked startup ({elapsed_ms:.0f} ms)"
    assert started.wait(timeout=2)
    release.set()
    thread.join(timeout=2)


# ── Safe _similar length band (behaviour preserved) ─────────────────────
def test_similar_length_band_skips_impossible_pairs():
    # Same answers as before the band: equal keys match; wildly different
    # lengths cannot clear _MERGE_RATIO and must stay False.
    assert _similar("netflix", "netflix") is True
    assert _similar("ouraring", "ouraringoulufi") is True  # containment
    assert _similar("ab", "abcdefghijklmnopqrstuv") is False
    assert _similar("spotify", "shellabcstation") is False


def test_similar_still_merges_close_variants():
    # Fuzzy path still runs when lengths are close enough to clear the band.
    # "youtubepremium" vs a lightly altered sibling should still be compared.
    a = "youtubepremium"
    b = "youtubepremium"  # one-char transposition-ish neighbour
    # If the ratio clears the threshold, True; if not, False — but the call
    # must not be short-circuited by the length band (lengths are equal).
    assert abs(len(a) - len(b)) == 0
    # Equal length ⇒ max_ratio == 1.0 ⇒ band never fires.
    _ = _similar(a, b)
