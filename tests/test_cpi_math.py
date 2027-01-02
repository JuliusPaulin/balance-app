"""Personal CPI pure maths — chaining, entry/exit, shrinkflation, splits, fallback."""

from datetime import date

from services.cpi_math import (
    PricePoint,
    combine_layer_links,
    grocery_sufficient,
    index_levels_for_months,
    laspeyres_link,
    last_completed_month,
    month_add,
    month_range_ending,
    top_contributors,
    yoy_from_levels,
)
from services.cpi_products import (
    count_overlap_pairs,
    names_match,
    normalize_product_name,
    observations_from_rows,
    parse_size_token,
    unit_price_from_item,
)


def test_last_completed_month_and_range():
    assert last_completed_month(date(2026, 3, 15)) == "2026-02"
    assert last_completed_month(date(2026, 1, 1)) == "2025-12"
    assert month_range_ending("2026-02", 3) == ["2025-12", "2026-01", "2026-02"]


def test_laspeyres_link_basic_and_weights():
    prev = {
        "a": PricePoint("a", "2025-01", price=1.0, weight=80),
        "b": PricePoint("b", "2025-01", price=2.0, weight=20),
    }
    curr = {
        "a": PricePoint("a", "2025-02", price=1.1, weight=80),  # +10%
        "b": PricePoint("b", "2025-02", price=2.0, weight=20),  # flat
    }
    link = laspeyres_link(prev, curr)
    # 0.8*1.1 + 0.2*1.0 = 1.08
    assert abs(link.relative - 1.08) < 1e-9
    assert link.n_items == 2
    assert abs(sum(link.contributions.values()) - (link.relative - 1.0)) < 1e-9


def test_items_entering_and_leaving_are_skipped():
    prev = {
        "stay": PricePoint("stay", "2025-01", 10.0, 50),
        "gone": PricePoint("gone", "2025-01", 5.0, 50),
    }
    curr = {
        "stay": PricePoint("stay", "2025-02", 12.0, 50),  # +20%
        "new": PricePoint("new", "2025-02", 3.0, 50),
    }
    link = laspeyres_link(prev, curr)
    assert link.n_items == 1
    assert abs(link.relative - 1.20) < 1e-9
    assert "gone" not in link.contributions
    assert "new" not in link.contributions


def test_chain_and_yoy():
    from services.cpi_math import direct_yoy

    points = [
        PricePoint("x", "2025-01", 1.0, 100),
        PricePoint("x", "2025-02", 1.0, 100),
        PricePoint("x", "2026-01", 1.1, 100),  # +10% vs year ago via chain
        PricePoint("x", "2026-02", 1.1, 100),
    ]
    # Sparse months: carry-forward keeps the chain honest across gaps.
    months = month_range_ending("2026-02", 14)
    levels = index_levels_for_months(points, months)
    yoy = yoy_from_levels(levels, "2026-01")
    assert yoy is not None
    assert abs(yoy - 10.0) < 1e-6
    direct, link = direct_yoy(points, "2026-01")
    assert link.n_items == 1
    assert abs(direct - 10.0) < 1e-6


def test_shrinkflation_via_unit_price():
    # Same shelf total, smaller pack → higher €/kg.
    p0, u0 = unit_price_from_item(
        name="Pirkka Coffee 500g", quantity=1, unit_price=5.0, total_price=5.0
    )
    p1, u1 = unit_price_from_item(
        name="Pirkka Coffee 400g", quantity=1, unit_price=5.0, total_price=5.0
    )
    assert u0 == "kg" and u1 == "kg"
    assert abs(p0 - 10.0) < 1e-9
    assert abs(p1 - 12.5) < 1e-9

    rows = [
        {"name": "Pirkka Coffee 500g", "quantity": 1, "unit_price": 5.0,
         "total_price": 5.0, "receipt_date": "2025-01-10", "share": 1.0},
        {"name": "Pirkka Coffee 400g", "quantity": 1, "unit_price": 5.0,
         "total_price": 5.0, "receipt_date": "2026-01-10", "share": 1.0},
    ]
    points = observations_from_rows(rows)
    by = {(p.key, p.month): p for p in points}
    # Fuzzy match should join the two names onto one key.
    keys = {p.key for p in points}
    assert len(keys) == 1
    key = next(iter(keys))
    link = laspeyres_link(
        {key: by[(key, "2025-01")]},
        {key: by[(key, "2026-01")]},
    )
    assert abs(link.relative - 1.25) < 1e-9


def test_split_bill_scales_weight_not_unit_price():
    rows = [
        {"name": "Milk 1l", "quantity": 1, "unit_price": 1.2, "total_price": 1.2,
         "receipt_date": "2025-06-01", "share": 0.5},
        {"name": "Milk 1l", "quantity": 1, "unit_price": 1.4, "total_price": 1.4,
         "receipt_date": "2026-06-01", "share": 0.5},
    ]
    points = observations_from_rows(rows)
    assert len(points) == 2
    for p in points:
        # Unit price stays the till price (1.2 / 1.4), weight is halved.
        if p.month == "2025-06":
            assert abs(p.price - 1.2) < 1e-9
            assert abs(p.weight - 0.6) < 1e-9
        else:
            assert abs(p.price - 1.4) < 1e-9
            assert abs(p.weight - 0.7) < 1e-9


def test_fuzzy_product_matching_and_normalize():
    assert normalize_product_name("Barilla Spaghetti 500g") == "barilla spaghetti"
    assert names_match("Barilla Spaghetti 500g", "BARILLA SPAGHETTI 400G")
    assert not names_match("Barilla Spaghetti", "Valio Milk 1l")
    assert parse_size_token("Juice 750ml") == (0.75, "l")


def test_category_weighting_blend_and_fallback():
    # Grocery share 40%, grocery +10%, category +2% → 0.4*1.1 + 0.6*1.02
    blended = combine_layer_links(1.10, 1.02, 0.40)
    assert abs(blended - (0.4 * 1.10 + 0.6 * 1.02)) < 1e-9
    # Thin receipts → grocery_link None → category only.
    assert combine_layer_links(None, 1.02, 0.40) == 1.02
    assert grocery_sufficient(n_receipts=20, n_months=6, n_overlap_pairs=10)
    assert not grocery_sufficient(n_receipts=3, n_months=6, n_overlap_pairs=10)
    assert not grocery_sufficient(n_receipts=20, n_months=2, n_overlap_pairs=10)
    assert not grocery_sufficient(n_receipts=20, n_months=6, n_overlap_pairs=2)


def test_overlap_pairs_and_contributors():
    points = [
        PricePoint("a", "2025-01", 1, 10),
        PricePoint("b", "2025-01", 1, 10),
        PricePoint("a", "2026-01", 1.2, 10),
        PricePoint("c", "2026-01", 1, 10),
    ]
    assert count_overlap_pairs(points, "2025-01", "2026-01") == 1
    tops = top_contributors({"rent": 0.05, "milk": -0.01, "noise": 0.0}, limit=5)
    assert tops[0]["key"] == "rent" and tops[0]["direction"] == "up"
    assert tops[1]["key"] == "milk" and tops[1]["direction"] == "down"


def test_month_add_wraps_year():
    assert month_add("2025-12", 1) == "2026-01"
    assert month_add("2026-01", -1) == "2025-12"


def test_new_item_entering_basket_does_not_jump_index():
    """A product that appears only in the new month must not move the link.

    Chained Laspeyres uses previous-period weights; an entrant has none, so
    even a huge new price leaves the relative at 1.0 when overlap is flat.
    """
    prev = {
        "milk": PricePoint("milk", "2025-06", price=1.20, weight=50, unit="l"),
        "oats": PricePoint("oats", "2025-06", price=1.50, weight=50, unit="kg"),
    }
    curr = {
        "milk": PricePoint("milk", "2026-06", price=1.20, weight=50, unit="l"),
        "oats": PricePoint("oats", "2026-06", price=1.50, weight=50, unit="kg"),
        # Brand-new luxury item: must be ignored for the link.
        "caviar": PricePoint("caviar", "2026-06", price=80.0, weight=500, unit="kg"),
    }
    link = laspeyres_link(prev, curr)
    assert link.n_items == 2
    assert abs(link.relative - 1.0) < 1e-12
    assert "caviar" not in link.contributions

    months = month_range_ending("2026-06", 13)
    points = list(prev.values()) + list(curr.values())
    levels = index_levels_for_months(points, months)
    # Flat overlapping prices → flat chain despite the entrant.
    assert abs(levels["2026-06"] - levels["2025-06"]) < 1e-9
