"""What the Dashboard and the annual report read.

Two things here are worth more than the rest. The breakdown card answers over
whichever period it is asked for, and the annual report holds every
year-on-year figure to the months the chosen year actually has — a year seven
months in, measured against a full twelve, reports a collapse that never
happened.
"""

from helpers import add_tx, cat_id


def test_monthly_summary_groups_by_month_and_type(client, login, make_user):
    make_user()
    groceries = cat_id(client, "Groceries")
    job       = cat_id(client, "Job", "income")
    add_tx(client, "2026-01-10", "Lidl",     groceries,   20.0)
    add_tx(client, "2026-01-20", "K-Market", groceries,   30.0)
    add_tx(client, "2026-02-01", "Employer", job,       3000.0, "income")

    rows = client.get("/api/dashboard/monthly-summary").get_json()
    got = {(r["month"], r["type"]): r["total"] for r in rows}
    assert got[("2026-01", "expense")] == 50.0
    assert got[("2026-02", "income")] == 3000.0


def test_monthly_summary_counts_investing_separately(client, login, make_user):
    """Money moved into investments is spending in the ledger and saving in
    life, so the summary reports it under both."""
    make_user()
    investments = cat_id(client, "Investments")
    add_tx(client, "2026-01-15", "Nordnet", investments, 500.0)

    rows = client.get("/api/dashboard/monthly-summary").get_json()
    got = {(r["month"], r["type"]): r["total"] for r in rows}
    assert got[("2026-01", "expense")] == 500.0
    assert got[("2026-01", "investment")] == 500.0


# ── Category breakdown ──────────────────────────────────────────────
def _breakdown(client, query=""):
    got = client.get("/api/dashboard/category-breakdown" + query).get_json()
    return got, {i["name"]: i["total"] for i in got["items"]}


def _seed_two_months(client):
    groceries = cat_id(client, "Groceries")
    lunch     = cat_id(client, "Lunch")
    job       = cat_id(client, "Job", "income")
    add_tx(client, "2026-01-10", "Lidl",     groceries,   20.0)
    add_tx(client, "2026-02-10", "K-Market", groceries,   30.0)
    add_tx(client, "2026-02-11", "Fafa's",   lunch,       10.0)
    add_tx(client, "2026-02-25", "Employer", job,       3000.0, "income")


def test_breakdown_defaults_to_the_latest_month_of_expenses(client, login, make_user):
    make_user()
    _seed_two_months(client)
    got, totals = _breakdown(client)
    assert got["month"] == "2026-02"
    assert totals == {"Groceries": 30.0, "Lunch": 10.0}


def test_breakdown_over_named_months(client, login, make_user):
    make_user()
    _seed_two_months(client)
    got, totals = _breakdown(client, "?months=2026-01,2026-02")
    assert got["months"] == ["2026-01", "2026-02"]
    assert totals["Groceries"] == 50.0


def test_breakdown_over_a_year(client, login, make_user):
    make_user()
    _seed_two_months(client)
    _, totals = _breakdown(client, "?year=2026")
    assert totals["Groceries"] == 50.0


def test_breakdown_answers_for_income_too(client, login, make_user):
    """Both cards come from this one endpoint, so income is not a special case."""
    make_user()
    _seed_two_months(client)
    got, totals = _breakdown(client, "?type=income&month=2026-02")
    assert got["type"] == "income"
    assert totals == {"Job": 3000.0}


def test_breakdown_falls_back_to_expense_on_a_type_it_cannot_read(client, login, make_user):
    make_user()
    _seed_two_months(client)
    got, _ = _breakdown(client, "?type=nonsense&month=2026-02")
    assert got["type"] == "expense"


def test_breakdown_of_an_empty_ledger(client, login, make_user):
    make_user()
    got, totals = _breakdown(client)
    assert got["month"] is None and totals == {}


# ── Top expenses and trends ─────────────────────────────────────────
def test_top_expenses_reads_the_latest_month(client, login, make_user):
    make_user()
    groceries = cat_id(client, "Groceries")
    lunch     = cat_id(client, "Lunch")
    add_tx(client, "2026-01-10", "Lidl",   groceries, 20.0)
    add_tx(client, "2026-02-10", "Lidl",   groceries, 30.0)
    add_tx(client, "2026-02-11", "Fafa's", lunch,     50.0)

    got = client.get("/api/dashboard/top-expenses").get_json()
    assert got["latest_month"] == "2026-02"
    assert [c["name"] for c in got["categories"]] == ["Lunch", "Groceries"]
    # The trend runs over every month those categories appear in, not just the
    # latest one — that is what makes it a trend.
    assert {t["month"] for t in got["trends"]} == {"2026-01", "2026-02"}


def test_category_trends_needs_ids_and_wants_integers(client, login, make_user):
    make_user()
    assert client.get("/api/dashboard/category-trends").get_json() == \
        {"categories": [], "trends": []}
    assert client.get(
        "/api/dashboard/category-trends?ids=abc").status_code == 400


# ── Heatmap ─────────────────────────────────────────────────────────
def test_heatmap_totals_a_day_and_lists_the_years(client, login, make_user):
    make_user()
    groceries = cat_id(client, "Groceries")
    job       = cat_id(client, "Job", "income")
    add_tx(client, "2026-03-04", "Lidl",     groceries,  20.0)
    add_tx(client, "2026-03-04", "K-Market", groceries,  15.0)
    add_tx(client, "2026-03-04", "Employer", job,      3000.0, "income")
    add_tx(client, "2025-07-01", "Lidl",     groceries,  10.0)

    got = client.get("/api/dashboard/heatmap?year=2026").get_json()
    days = {r["date"]: r["total"] for r in got["items"]}
    # Income is not spending, so it stays out of the day's square.
    assert days == {"2026-03-04": 35.0}
    assert got["available_years"] == [2026, 2025]


# ── Annual report ───────────────────────────────────────────────────
def test_annual_report_compares_only_the_months_the_year_has(client, login, make_user):
    """A part-finished year against a full one is not a comparison.

    2026 here holds January and February. 2025 held those two months and a
    fat December besides. Measuring against the whole of 2025 would report
    income falling through the floor; against the same two months it rose.
    """
    make_user()
    job = cat_id(client, "Job", "income")
    add_tx(client, "2025-01-25", "Employer", job, 2000.0, "income")
    add_tx(client, "2025-02-25", "Employer", job, 2000.0, "income")
    add_tx(client, "2025-12-25", "Employer", job, 9000.0, "income")
    add_tx(client, "2026-01-25", "Employer", job, 2500.0, "income")
    add_tx(client, "2026-02-25", "Employer", job, 2500.0, "income")

    got = client.get("/api/reports/annual?year=2026").get_json()
    assert got["compare_months"] == ["01", "02"]
    assert got["totals"]["income"] == 5000.0
    assert got["prev_totals"]["income"] == 4000.0   # not 13000


def test_annual_report_holds_category_deltas_to_the_same_months(client, login, make_user):
    make_user()
    groceries = cat_id(client, "Groceries")
    add_tx(client, "2025-01-10", "Lidl", groceries, 100.0)
    add_tx(client, "2025-11-10", "Lidl", groceries, 900.0)
    add_tx(client, "2026-01-10", "Lidl", groceries, 120.0)

    got = client.get("/api/reports/annual?year=2026").get_json()
    assert got["prev_categories"]["Groceries"] == 100.0


def test_annual_report_of_a_year_with_nothing_in_it(client, login, make_user):
    """No months means nothing to compare against — and no SQL built from an
    empty list of placeholders."""
    make_user()
    got = client.get("/api/reports/annual?year=2026").get_json()
    assert got["compare_months"] == []
    assert got["prev_totals"] == {}
    assert got["categories"] == []


# ── The baseline beside each category ───────────────────────────────
# The breakdown says what a category cost this month; the baseline says what
# it usually costs. The rules worth pinning down: the judged month stays out
# of its own baseline, an empty month counts as zero rather than dropping out,
# and a period longer than one month gets no baseline at all.
def _seed_baseline(client, amounts, category="Groceries"):
    """One expense per month, oldest first, ending 2026-07."""
    cid = cat_id(client, category)
    for offset, amount in enumerate(amounts):
        month = 1 + offset
        add_tx(client, f"2026-{month:02d}-10", "Lidl", cid, amount)
    return cid


def test_baseline_is_the_median_of_the_six_months_before(client, login, make_user):
    make_user()
    # Jan–Jun all 100, then July spends 200.
    _seed_baseline(client, [100.0] * 6 + [200.0])
    got, _ = _breakdown(client, "?month=2026-07")
    item = next(i for i in got["items"] if i["name"] == "Groceries")
    assert item["total"] == 200.0
    assert item["median"] == 100.0      # July is not in its own baseline
    assert item["fixed"] is False


def test_baseline_counts_an_empty_month_as_zero(client, login, make_user):
    """A thing you buy twice a year is unusual every time. Dropping the months
    with no spending would take its median from the months it did happen and
    report it as routine."""
    make_user()
    groceries = cat_id(client, "Groceries")
    for month in range(1, 7):                       # six months of history
        add_tx(client, f"2026-{month:02d}-10", "Lidl", groceries, 100.0)
    electronics = cat_id(client, "Electronics")
    add_tx(client, "2026-02-05", "Verkkokauppa", electronics, 600.0)
    add_tx(client, "2026-07-05", "Verkkokauppa", electronics, 600.0)

    got, _ = _breakdown(client, "?month=2026-07")
    item = next(i for i in got["items"] if i["name"] == "Electronics")
    assert item["median"] == 0.0        # five empty months out of six


def test_a_category_that_never_moves_is_marked_fixed(client, login, make_user):
    make_user()
    _seed_baseline(client, [100.0] * 7)
    got, _ = _breakdown(client, "?month=2026-07")
    item = next(i for i in got["items"] if i["name"] == "Groceries")
    assert item["fixed"] is True


def test_no_baseline_without_enough_history(client, login, make_user):
    """Two months in, there is no honest normal to compare against."""
    make_user()
    _seed_baseline(client, [100.0, 300.0])
    got, _ = _breakdown(client, "?month=2026-02")
    item = next(i for i in got["items"] if i["name"] == "Groceries")
    assert item["median"] is None


def test_a_single_month_asked_for_as_a_list_still_gets_its_baseline(client, login, make_user):
    """The dashboard's "Latest month" scope sends ?months=<one month>."""
    make_user()
    _seed_baseline(client, [100.0] * 6 + [200.0])
    got, _ = _breakdown(client, "?months=2026-07")
    item = next(i for i in got["items"] if i["name"] == "Groceries")
    assert item["median"] == 100.0


def test_several_months_get_no_baseline(client, login, make_user):
    """A sum over a period has no monthly normal to stand beside."""
    make_user()
    _seed_baseline(client, [100.0] * 6 + [200.0])
    got, _ = _breakdown(client, "?months=2026-06,2026-07")
    item = next(i for i in got["items"] if i["name"] == "Groceries")
    assert "median" not in item


# ── Trends: All spending, and the Categories overview card ───────────

def _ym(delta):
    """YYYY-MM for `delta` months from now (negative = past)."""
    from datetime import datetime
    now = datetime.now()
    index = now.year * 12 + now.month - 1 + delta
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def test_trends_all_expense_sums_every_expense_category(client, login, make_user):
    make_user()
    groceries = cat_id(client, "Groceries")
    rent      = cat_id(client, "Rent")
    job       = cat_id(client, "Job", "income")
    add_tx(client, f"{_ym(-1)}-10", "Lidl",   groceries, 40.0)
    add_tx(client, f"{_ym(-1)}-11", "Landlord", rent,    600.0)
    add_tx(client, f"{_ym(-1)}-12", "Employer", job,    3000.0, "income")

    body = client.get("/api/trends/category?all=expense&months=12").get_json()
    assert body["category"]["name"] == "All spending"
    assert body["category"]["type"] == "expense"
    assert body["stats"]["total"] == 640.0   # the salary is not spending
    assert body["stats"]["tx_count"] == 2


def test_trends_categories_ranks_totals_and_compares_equal_ranges(
        client, login, make_user):
    make_user()
    groceries = cat_id(client, "Groceries")
    rent      = cat_id(client, "Rent")
    job       = cat_id(client, "Job", "income")
    # 6M range = this month and the six before; the previous range is the
    # seven months before that.
    add_tx(client, f"{_ym(-1)}-05", "Lidl",     groceries, 100.0)
    add_tx(client, f"{_ym(-2)}-05", "Lidl",     groceries, 100.0)
    add_tx(client, f"{_ym(-9)}-05", "Lidl",     groceries, 100.0)   # previous range
    add_tx(client, f"{_ym(-1)}-01", "Landlord", rent,      600.0)
    add_tx(client, f"{_ym(-1)}-02", "Employer", job,      3000.0, "income")

    body = client.get("/api/trends/categories?months=6").get_json()
    names = [i["name"] for i in body["items"]]
    assert names == ["Rent", "Groceries"]            # income never listed
    by_name = {i["name"]: i for i in body["items"]}

    assert by_name["Groceries"]["total"] == 200.0
    assert by_name["Groceries"]["previous_total"] == 100.0
    assert by_name["Groceries"]["change_pct"] == 100.0
    assert by_name["Rent"]["change_pct"] is None     # nothing before it

    # The sparkline ends at the last complete month, never the current one.
    assert body["spark_months"][-1] == _ym(-1)
    assert _ym(0) not in body["spark_months"]
    spark = by_name["Groceries"]["sparkline"]
    assert len(spark) == 12 and len(body["spark_months"]) == 12
    assert spark[-1] == 100.0 and spark[-2] == 100.0 and spark[-3] == 0.0


def test_trends_categories_sparkline_leaves_out_the_current_month(
        client, login, make_user):
    make_user()
    groceries = cat_id(client, "Groceries")
    add_tx(client, f"{_ym(-1)}-05", "Lidl", groceries, 50.0)
    add_tx(client, f"{_ym(0)}-01", "Lidl", groceries, 999.0)

    item = client.get("/api/trends/categories?months=6").get_json()["items"][0]
    assert item["total"] == 1049.0          # the total still counts this month
    assert item["sparkline"][-1] == 50.0
    assert 999.0 not in item["sparkline"]


def test_trends_categories_all_time_has_no_comparison_and_honours_limit(
        client, login, make_user):
    make_user()
    for i, name in enumerate(["Groceries", "Rent", "Lunch"]):
        add_tx(client, f"{_ym(-1)}-0{i + 1}", "Shop", cat_id(client, name), 10.0 * (i + 1))

    body = client.get("/api/trends/categories?months=0&limit=2").get_json()
    assert [i["name"] for i in body["items"]] == ["Lunch", "Rent"]
    assert all(i["change_pct"] is None for i in body["items"])


def test_trends_categories_change_uses_complete_months_only(
        client, login, make_user):
    make_user()
    groceries = cat_id(client, "Groceries")
    # 3M: recent = the 3 complete months before this one (300), previous = the
    # 3 before those (200). A 1 EUR purchase this month must not move the change.
    for delta in (-1, -2, -3):
        add_tx(client, f"{_ym(delta)}-05", "Lidl", groceries, 100.0)
    for delta in (-4, -5):
        add_tx(client, f"{_ym(delta)}-05", "Lidl", groceries, 100.0)
    add_tx(client, f"{_ym(0)}-01", "Lidl", groceries, 1.0)

    item = client.get("/api/trends/categories?months=3").get_json()["items"][0]
    assert item["previous_total"] == 200.0
    assert item["change_pct"] == 50.0        # (300 - 200) / 200, not diluted
    assert item["total"] == 301.0            # the total still counts this month
