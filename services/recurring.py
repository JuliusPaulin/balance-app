"""Recurring transaction detection.

Pure analytics over the ``transactions`` table — no schema changes. Groups
transactions by normalized merchant + type, infers a cadence from the median
gap between occurrences, scores confidence on gap/amount regularity, predicts
the next due date, and flags a status (active / due_soon / overdue / stopped /
price_changed).

See docs/plans/RECURRING_DETECTION_PLAN.md. Phase 2 adds: fuzzy merging of duplicate
merchant variants, separation of transfer/investment series from the expense
total, and filtering of user-dismissed series.
"""
from __future__ import annotations

import copy
import difflib
import re
import statistics
import threading
from collections import Counter
from datetime import date, datetime, timedelta

# Cadence buckets: (label, ideal_interval_days, low, high) on the median gap.
# Subscription-focused: monthly and slower only. Weekly/biweekly cadences are
# almost always shopping patterns, not bills, so they are intentionally omitted.
CADENCES = [
    ("monthly", 30, 26, 35),
    ("quarterly", 91, 80, 100),
    ("yearly", 365, 330, 400),
]

_DUE_SOON_DAYS = 7
# How late an expected charge may be before the series counts as overdue: the
# slack its own cadence bucket allows (monthly 5 days, quarterly 9, yearly 35).
# A charge that merely drifts a few days around its usual date stays active.
_OVERDUE_GRACE = {label: high - ideal for label, ideal, _low, high in CADENCES}
# How many expected charges may go missing before the series counts as stopped
# rather than late. One or two and the bill is merely overdue — a payment date
# that slipped, or a statement not imported yet. Three and the service has
# almost certainly ended, which is a different thing to tell the user: without
# the split every long-dead series shouts "Overdue" alongside the real ones and
# the column stops meaning anything.
_STOPPED_MISSED_CYCLES = 3
_PRICE_CHANGE_PCT = 0.10
_MIN_CONFIDENCE = 0.5
# Subscription gates (see docs/plans/RECURRING_DETECTION_PLAN.md "subscription-focused"):
_MAX_AMOUNT_COV = 0.40     # reject wildly variable amounts (e.g. restaurants)
_FREQ_SLACK = 1.4          # reject merchants firing far more often than 1×/interval
_STABLE_COV = 0.10         # a series this amount-stable can flag a real price change

# Generic / noise merchants that are recurring but not user-actionable.
_SKIP_STORES = {"", "other", "rent", "missing info", "monthly fee", "korko"}

# ── What kind of recurring thing is this? ───────────────────────────────────
# Detection finds every charge that repeats on a schedule. That is not one kind
# of thing, and a page that lists them together answers no question well: on the
# real database the headline read 774 EUR/mo, of which 637 EUR was rent and 73 EUR
# was actual subscriptions. The rent is not news, cannot be cancelled, and buried
# the five services that can be.
#
# So each series is sorted into a group by its category, and the page totals each
# group on its own. The groups are the questions people actually ask:
#
#   subscription  services you pay for and could stop  <- the headline
#   bill          housing and utilities: real, fixed, not a decision
#   spending      a shop you visit on a rhythm; there is nothing to cancel
#   transfer      money moved, not consumed
#   income        a salary is not a subscription
#
# Transfers and investments: real recurring movements, but money moved rather
# than money spent, so they never belonged in "what I spend per month" either.
_TRANSFER_CATEGORIES = {"investments", "debt"}

# Housing, utilities and the other fixed obligations. Recurring, and the largest
# figures on the page — which is exactly why they must not sit in a total whose
# name promises subscriptions.
_BILL_CATEGORIES = {
    "rent", "condo fees", "utilities", "insurance",
    "phone bill", "telecom", "car payment",
}

# Repeated purchases that keep a rhythm without being a service: the weekly shop,
# the Friday takeaway, the commute. Detection is right to find them and the page
# is wrong to call them subscriptions — there is no contract to end.
_SPENDING_CATEGORIES = {
    "groceries", "restaurant", "lunch", "going out", "gas", "car charging",
    "public transportation", "car parking", "travel", "clothing",
}

# The group a series falls in when nothing above claims it. Deliberately the
# permissive end: an unrecognised category (the user's own, or one renamed) shows
# up in the headline group where it can be seen and moved, rather than being
# quietly filed somewhere nobody looks. Hiding is the failure mode that costs
# more here.
GROUP_SUBSCRIPTION = "subscription"
GROUP_BILL = "bill"
GROUP_SPENDING = "spending"
GROUP_TRANSFER = "transfer"
GROUP_INCOME = "income"
GROUPS = (GROUP_SUBSCRIPTION, GROUP_BILL, GROUP_SPENDING,
          GROUP_TRANSFER, GROUP_INCOME)


def classify_group(category: str | None, type_: str) -> str:
    """Which group a series belongs to, from its category and expense/income.

    Income first: a salary repeats monthly, holds a stable amount and clears
    every gate the detector has. It is not a subscription, and sorting the whole
    table by cost once put it in row one of a page called Subscriptions.
    """
    if type_ == "income":
        return GROUP_INCOME
    cat = (category or "").strip().lower()
    if cat in _TRANSFER_CATEGORIES:
        return GROUP_TRANSFER
    if cat in _BILL_CATEGORIES:
        return GROUP_BILL
    if cat in _SPENDING_CATEGORIES:
        return GROUP_SPENDING
    return GROUP_SUBSCRIPTION


# Fuzzy merchant merging: two normalized merchant names are treated as the same
# service when their SequenceMatcher ratio is at least this high, or when one is
# a substring of the other after stripping common payment-processor prefixes.
# Mirrors the merchant_rules "smart" match (0.72); nudged to 0.84 here because a
# false merge silently combines two distinct subscriptions' costs — over-merging
# is worse than under-merging, so we stay conservative.
_MERGE_RATIO = 0.84

# Payment-processor / gateway prefixes that wrap the real merchant name. Stripped
# before fuzzy comparison so "PAYPAL *GOOGLE YOUTUBE" lines up with "Google
# YouTube". Order-independent; applied repeatedly until none remain.
#
# Apple and Amazon marketplace are NOT in this list on purpose. Stripping
# ``apple.com/bill`` left an empty key (and ``apple.com/bill cork`` reduced to
# the city), and stripping ``amzn mktp`` left ``fi*<ref>`` — the random
# reference, not the merchant. Those get stable keys below instead.
_PAYMENT_PREFIXES = (
    "paypal *", "paypal*", "paypal ",
    "google *", "google*",
    "chf*", "chf *",
    "klarna*", "klarna *", "klarna ",
    "sumup *", "sumup*", "sq *", "sq*", "izettle *", "izettle*",
    "apl*",
)

# Trailing city / country tokens bank statements append after a billing
# descriptor (``APPLE.COM/BILL CORK``). Dropped only after a known descriptor
# stem, so a real merchant named after a city is not emptied.
_TRAILING_PLACE_TOKENS = frozenset({
    "cork", "dublin", "london", "helsinki", "oulu", "tampere", "turku",
    "stockholm", "oslo", "copenhagen", "amsterdam", "berlin", "paris",
    "fi", "se", "no", "dk", "de", "fr", "gb", "uk", "ie", "nl", "us", "eu",
})

# Yearly series need only two charges ~a year apart when the amount is tight —
# the default min_occurrences=3 can never fire inside an 18-month lookback.
_YEARLY_MIN_OCCURRENCES = 2
_YEARLY_AMOUNT_COV = 0.05
# How far two amounts may differ and still count as one price point when
# splitting a shared billing descriptor into separate series.
_AMOUNT_CLUSTER_REL = 0.05
_AMOUNT_CLUSTER_ABS = 0.05
# Two amount modes under one merchant only split when they differ by this much;
# otherwise a variable utility (60/70/80) stays one series.
_AMOUNT_MODE_SEP = 0.12
# Always fetch at least this many months so two yearly charges near the edge of
# the window are not cut off. The caller's lookback still applies to monthly
# analysis; this only widens the SQL window.
_YEARLY_LOOKBACK_MONTHS = 26


def _normalize_store(store: str) -> str:
    return re.sub(r"\s+", " ", (store or "").strip().lower())


def _merge_key(norm: str) -> str:
    """Aggressively strip payment-gateway noise from a normalized name so that
    variants of the same service line up for fuzzy comparison.

    Removes known processor prefixes, drops a trailing geo/branch suffix (e.g.
    "ouraring, oulu, fi" -> "ouraring"), strips ``MERCHANT*<ref>`` payment
    references, and collapses non-alphanumerics.

    Apple App Store billing (``apple.com/bill``, with or without a trailing
    city) collapses to a stable ``apple``. Amazon Marketplace
    (``amzn mktp fi*<ref>``) collapses to ``amznmktp``. Without those special
    cases the descriptor either empties or becomes the random reference.
    """
    s = norm
    if s.startswith("apple.com/bill") or s.startswith("apple.com"):
        return "apple"
    if s.startswith("amzn mktp") or s.startswith("amznmktp"):
        return "amznmktp"
    if s.startswith("amazon mktp") or s.startswith("amazon.com") or s.startswith("amazon "):
        return "amznmktp"
    if s == "amazon" or s.startswith("amazon*"):
        return "amznmktp"

    # Repeatedly peel known payment prefixes (e.g. "paypal *google*...").
    changed = True
    while changed:
        changed = False
        for p in _PAYMENT_PREFIXES:
            if s.startswith(p):
                s = s[len(p):].strip()
                changed = True
    # Drop a trailing ", city, country"-style location suffix.
    s = s.split(",", 1)[0].strip()
    # ``SPOTIFY*<ref>`` / ``NETFLIX*<ref>``: the star-separated token is a
    # payment reference, not part of the merchant. Keep the left side.
    if "*" in s:
        left, _right = s.split("*", 1)
        left = left.strip()
        if left:
            s = left
    # Trailing place noise after a billing stem ("… bill cork").
    parts = s.split()
    while len(parts) > 1 and parts[-1] in _TRAILING_PLACE_TOKENS:
        parts.pop()
    s = " ".join(parts)
    # Collapse to alphanumerics only (kills "*", "-", spaces, "fi" separators).
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s


def _similar(a: str, b: str) -> bool:
    """True if two merge-keys denote the same merchant.

    Two signals, both conservative:
      * one key is fully contained in the other (after prefix stripping), which
        catches geo/branch suffixes ("ouraring" in "ouraring oulu fi") and
        "tesla" in "teslafi"; or
      * the overall fuzzy ratio clears ``_MERGE_RATIO``.

    A shared-substring/token heuristic was considered and rejected: a common
    chain word ("store", "k-market", "kauppa") would bridge genuinely distinct
    merchants. Under-merging (e.g. one payment-gateway YouTube variant staying
    separate) is the lesser evil — it never corrupts another series' cost.

    SequenceMatcher's ratio is at most ``2 * min / (min + max)``. When even
    that ceiling sits below ``_MERGE_RATIO``, skip the quadratic matcher —
    same answer, less work on the long tail of unrelated merchants.
    """
    if not a or not b:
        return False
    if a == b:
        return True
    # Substring containment (after prefix stripping). Guard against trivially
    # short keys swallowing unrelated merchants.
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if len(shorter) >= 5 and shorter in longer:
        return True
    # Length band: impossible to clear the merge threshold.
    max_ratio = (2.0 * len(shorter)) / (len(shorter) + len(longer))
    if max_ratio < _MERGE_RATIO:
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= _MERGE_RATIO


def _merge_variants(group_list: list) -> list:
    """Merge groups whose merchants are fuzzy-equivalent into single series.

    Only same-``type`` groups are ever merged (an expense never merges into an
    income). Merging is **transitive** (union-find): if variant A matches B and
    B matches C, all three collapse even when A and C alone look weaker — this
    is what links "YouTubePremium", "Google YouTubePremium" and
    "GOOGLE YOUTUBE SU". Each merged group accumulates the events, categories,
    and store strings of its members; the largest member anchors the cluster.
    """
    # Process largest-first so the dominant variant tends to anchor clusters.
    groups = sorted(group_list, key=lambda x: -len(x["events"]))
    keys = [_merge_key(g["norm"]) for g in groups]
    n = len(groups)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x, y):
        parent[find(x)] = find(y)

    for i in range(n):
        for j in range(i + 1, n):
            if groups[i]["type"] != groups[j]["type"]:
                continue
            if find(i) == find(j):
                continue
            if _similar(keys[i], keys[j]):
                union(i, j)

    clusters: dict = {}
    for i in range(n):
        root = find(i)
        if root not in clusters:
            # Copy the anchor group so we don't mutate the input.
            anchor = groups[i] if i == root else groups[root]
            clusters[root] = {
                "norm": anchor["norm"],
                "type": anchor["type"],
                "stores": Counter(),
                "events": [],
                "categories": [],
            }
        c = clusters[root]
        c["events"].extend(groups[i]["events"])
        c["categories"].extend(groups[i]["categories"])
        c["stores"].update(groups[i]["stores"])
    return list(clusters.values())


def _dismissed_payload(signatures) -> list:
    """Shape hidden signatures for the UI (store + cadence parsed out)."""
    out = []
    for sig in sorted(signatures):
        parts = sig.split("|")
        out.append({
            "signature": sig,
            "store": parts[0] if parts else sig,
            "cadence": parts[1] if len(parts) > 1 else None,
        })
    return out


def _load_dismissed(conn, user_id) -> set:
    """Return the set of dismissed signatures for ``user_id`` (empty on error).

    The ``recurring_dismissed`` table always exists in the Postgres schema, so
    this queries directly; a defensive guard still returns an empty set (treat
    as "nothing dismissed") if the table is somehow missing.
    """
    try:
        rows = conn.execute(
            "SELECT signature FROM recurring_dismissed WHERE user_id = %s",
            (user_id,),
        ).fetchall()
    except Exception:
        return set()
    return {r["signature"] for r in rows}


def _load_overrides(conn, user_id) -> dict:
    """Return ``{signature: group}`` for the series this user has re-filed.

    Grouping by category is a guess, and it will be wrong for somebody: a gym
    under "Exercise" is a subscription, an "Exercise" purchase of running shoes
    that happens to repeat is not. The user gets the last word, and it is stored
    against the same signature a dismissal uses, so it survives the next charge.
    """
    try:
        rows = conn.execute(
            "SELECT signature, group_name FROM recurring_overrides "
            "WHERE user_id = %s",
            (user_id,),
        ).fetchall()
    except Exception:
        return {}
    return {r["signature"]: r["group_name"] for r in rows
            if r["group_name"] in GROUPS}


# Cadence → representative interval in days, for costing manual subscriptions.
_MANUAL_INTERVALS = {"monthly": 30.4, "quarterly": 91.0, "yearly": 365.0}


def _load_manual(conn, user_id, overrides: dict | None = None) -> list:
    """Return user-added subscriptions for ``user_id`` as recurring items.

    Manual subscriptions live in ``manual_subscriptions`` and are shaped to match
    the detected-item dict so the UI renders them in the same table. They carry
    ``is_manual=True`` + ``manual_id`` so the row's remove button deletes the row
    rather than dismissing a detected signature.
    """
    try:
        rows = conn.execute(
            "SELECT id, store, amount, cadence, category, type "
            "FROM manual_subscriptions WHERE user_id = %s",
            (user_id,),
        ).fetchall()
    except Exception:
        return []

    out = []
    for r in rows:
        cadence = r["cadence"] if r["cadence"] in _MANUAL_INTERVALS else "monthly"
        interval = _MANUAL_INTERVALS[cadence]
        amount = float(r["amount"])
        category = r["category"]
        # Grouped by the same rule as everything else — a hand-added row with
        # no category (the common case) lands in `subscription`, which is what
        # the button that added it said. The override is the way to disagree,
        # and one rule for both kinds of row beats an exception for one.
        sig = f"manual:{r['id']}"
        group = (overrides or {}).get(sig) or classify_group(category, r["type"])
        is_transfer = group == GROUP_TRANSFER
        out.append({
            "store": r["store"],
            "type": r["type"],
            "group": group,
            "moved": sig in (overrides or {}),
            "stores": [r["store"]],
            "prev_amount": None,
            "price_change_pct": None,
            "price_changed_on": None,
            "category": category,
            "cadence": cadence,
            "interval_days": int(round(interval)),
            "occurrences": None,
            "avg_amount": round(amount, 2),
            "last_amount": round(amount, 2),
            "last_date": None,
            "next_date": None,
            "monthly_cost": round(amount * (30.4 / interval), 2),
            "annual_cost": round(amount * (365.0 / interval), 2),
            "status": "active",
            "missed_cycles": 0,
            "confidence": 1.0,
            "signature": sig,
            "is_transfer": is_transfer,
            "is_manual": True,
            "manual_id": r["id"],
        })
    return out


def _parse_date(value: str):
    """transactions.date is stored as YYYY-MM-DD."""
    try:
        return datetime.strptime(value[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def _month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    """Shift a calendar month by ``delta`` months (may be negative)."""
    idx = year * 12 + (month - 1) + delta
    return idx // 12, idx % 12 + 1


def latest_imported_date(conn, user_id) -> date | None:
    """Newest transaction date for ``user_id``, or ``None`` if the ledger is empty.

    Status, lookback and the calendar default month all anchor here rather than
    ``date.today()``: Julius imports a whole prior month at once, so "today" in
    December against November data would mark every live series overdue.
    """
    row = conn.execute(
        "SELECT MAX(date) AS d FROM transactions WHERE user_id = %s",
        (user_id,),
    ).fetchone()
    if not row or not row["d"]:
        return None
    return _parse_date(row["d"])


def imported_month_bounds(conn, user_id) -> tuple[str | None, str | None]:
    """``(min_month, max_month)`` as ``YYYY-MM``, or ``(None, None)`` if empty."""
    row = conn.execute(
        "SELECT MIN(substr(date, 1, 7)) AS lo, MAX(substr(date, 1, 7)) AS hi "
        "FROM transactions WHERE user_id = %s",
        (user_id,),
    ).fetchone()
    if not row or not row["lo"]:
        return None, None
    return row["lo"], row["hi"]


def _classify_cadence(median_gap: float):
    """Return (label, ideal_interval_days) for the closest bucket, else (None, None)."""
    for label, ideal, low, high in CADENCES:
        if low <= median_gap <= high:
            return label, ideal
    return None, None


def _cov(values) -> float:
    """Coefficient of variation (stddev / |mean|); 0 for <2 points or zero mean."""
    if len(values) < 2:
        return 0.0
    mean = statistics.fmean(values)
    if mean == 0:
        return 0.0
    return statistics.pstdev(values) / abs(mean)


def _signature_stem(store: str) -> str:
    """Merchant stem used inside :func:`signature`.

    Strips ``MERCHANT*<ref>`` payment references and collapses Apple / Amazon
    marketplace descriptors onto one stem so a dismissal survives the next
    month's random reference — without rewriting unrelated store strings (that
    would invalidate existing ``recurring_dismissed`` rows).
    """
    norm = _normalize_store(store)
    key = _merge_key(norm)
    if key == "apple":
        return "apple.com/bill"
    if key == "amznmktp":
        return "amzn mktp"
    if "*" in norm:
        left = norm.split("*", 1)[0].strip()
        if left:
            return left
    return norm


def signature(store: str, cadence: str, amount: float | None = None) -> str:
    """Stable identifier for a detected series, used for dismiss persistence.

    Merchant stem + cadence. Kept deliberately coarse (cadence, not exact
    amount/date) so a dismissal survives the next month's new charge.

    When one billing descriptor carries two distinct steady subscriptions
    (``APPLE.COM/BILL`` at 2.99 and 10.99), ``amount`` is appended so each
    series has its own signature. Single-amount series keep the old
    ``store|cadence`` form — existing dismissals and overrides still match.
    """
    base = f"{_signature_stem(store)}|{cadence}"
    if amount is None:
        return base
    return f"{base}|{amount:.2f}"


def _cluster_amounts(events: list) -> list:
    """Group ``(date, amount)`` events whose amounts sit within a tight band."""
    if not events:
        return []
    ordered = sorted(events, key=lambda e: e[1])
    clusters: list[list] = []
    for d, a in ordered:
        placed = False
        for cluster in clusters:
            ref = statistics.median(x[1] for x in cluster)
            if abs(a - ref) <= max(_AMOUNT_CLUSTER_ABS, _AMOUNT_CLUSTER_REL * ref):
                cluster.append((d, a))
                placed = True
                break
        if not placed:
            clusters.append([(d, a)])
    return clusters


def _split_amount_modes(events: list, min_occurrences: int) -> list:
    """Split one merchant's events into separate series when amounts form modes.

    ``APPLE.COM/BILL`` often carries two App Store subscriptions at different
    fixed prices. Merged as one series they fail the amount-stability gate and
    vanish. Well-separated amount modes each with enough charges become their
    own series; a variable utility whose amounts drift continuously stays one.
    """
    clusters = _cluster_amounts(events)
    if len(clusters) < 2:
        return [events]

    significant = [c for c in clusters if len(c) >= min_occurrences]
    # Yearly candidates may only have two charges; allow that floor when the
    # caller already lowered min_occurrences for them.
    if len(significant) < 2:
        return [events]

    medians = sorted(statistics.median(a for _, a in c) for c in significant)
    separated = all(
        (medians[i + 1] - medians[i]) / medians[i] >= _AMOUNT_MODE_SEP
        for i in range(len(medians) - 1)
        if medians[i] > 0
    )
    if not separated:
        return [events]

    # Keep leftover sparse amounts out of every mode — they are noise, not a
    # third subscription.
    return significant


def _analyse_series(events, g, today, min_occurrences, dismissed, overrides,
                    amount_tag: float | None = None):
    """Turn one group's ``(date, amount)`` events into a recurring item, or None."""
    events = sorted(events)
    if len(events) < min(_YEARLY_MIN_OCCURRENCES, min_occurrences):
        return None

    dates = [d for d, _ in events]
    amounts = [a for _, a in events]
    gaps = [(dates[i] - dates[i - 1]).days for i in range(1, len(dates))]
    gaps = [gp for gp in gaps if gp > 0]
    if not gaps:
        return None

    median_gap = statistics.median(gaps)
    cadence, ideal = _classify_cadence(median_gap)

    # Yearly with only two charges: default min_occurrences=3 can never see a
    # yearly series inside an 18-month lookback. Accept exactly when the gap is
    # yearly and the two amounts agree tightly — a one-off pair at different
    # prices stays out.
    yearly_relaxed = False
    if cadence == "yearly" and len(dates) >= _YEARLY_MIN_OCCURRENCES:
        if len(dates) < min_occurrences or len(gaps) < min_occurrences - 1:
            if _cov(amounts) <= _YEARLY_AMOUNT_COV:
                yearly_relaxed = True
            else:
                return None
    elif cadence is None:
        return None
    elif len(dates) < min_occurrences or len(gaps) < min_occurrences - 1:
        return None

    if cadence is None:
        return None

    amount_cov = _cov(amounts)
    if amount_cov > _MAX_AMOUNT_COV:
        return None

    span_days = (dates[-1] - dates[0]).days
    expected = span_days / median_gap + 1 if median_gap else len(dates)
    if len(dates) > expected * _FREQ_SLACK:
        return None

    gap_score = max(0.0, 1.0 - _cov(gaps))
    amt_score = max(0.0, 1.0 - amount_cov)
    confidence = round(0.7 * gap_score + 0.3 * amt_score, 2)
    # Two-point yearly has no gap CoV to speak of; amount agreement carries it.
    if yearly_relaxed and confidence < _MIN_CONFIDENCE:
        confidence = round(max(confidence, 0.55 + 0.4 * amt_score), 2)
    if confidence < _MIN_CONFIDENCE:
        return None

    interval = int(round(median_gap))
    avg_amount = round(statistics.fmean(amounts), 2)
    last_amount = round(amounts[-1], 2)
    last_date = dates[-1]
    next_date = last_date + timedelta(days=interval)
    days_to_next = (next_date - today).days

    if len(amounts) >= 2:
        baseline = statistics.median(amounts[:-1])
        baseline_stable = _cov(amounts[:-1]) <= _STABLE_COV
    else:
        baseline = amounts[0]
        baseline_stable = True
    price_changed = (baseline_stable and baseline
                     and abs(last_amount - baseline) / baseline > _PRICE_CHANGE_PCT)
    prev_amount = round(baseline, 2) if price_changed else None
    price_change_pct = (round((last_amount - baseline) / baseline * 100, 1)
                        if price_changed else None)

    missed = 0
    if days_to_next < -_OVERDUE_GRACE.get(cadence, _DUE_SOON_DAYS):
        missed = 1 + (-days_to_next) // interval
        status = "stopped" if missed >= _STOPPED_MISSED_CYCLES else "overdue"
    elif price_changed:
        status = "price_changed"
    elif 0 <= days_to_next <= _DUE_SOON_DAYS:
        status = "due_soon"
    else:
        status = "active"

    category = (Counter(g["categories"]).most_common(1)[0][0]
                if g["categories"] else None)
    display = g["stores"].most_common(1)[0][0]
    sig = signature(display, cadence, amount_tag)
    if sig in dismissed:
        return None

    group = overrides.get(sig) or classify_group(category, g["type"])
    is_transfer = group == GROUP_TRANSFER
    moved = sig in overrides

    return {
        "store": display,
        "type": g["type"],
        "group": group,
        "moved": moved,
        "stores": sorted(g["stores"]),
        "prev_amount": prev_amount,
        "price_change_pct": price_change_pct,
        "price_changed_on": last_date.isoformat() if price_changed else None,
        "category": category,
        "cadence": cadence,
        "interval_days": interval,
        "occurrences": len(dates),
        "avg_amount": avg_amount,
        "last_amount": last_amount,
        "last_date": last_date.isoformat(),
        "next_date": next_date.isoformat(),
        "monthly_cost": round(avg_amount * (30.4 / interval), 2),
        "annual_cost": round(avg_amount * (365.0 / interval), 2),
        "status": status,
        "missed_cycles": missed,
        "confidence": confidence,
        "signature": sig,
        "is_transfer": is_transfer,
        "is_manual": False,
        "manual_id": None,
    }


# ── Shared in-process cache (list + calendar + history) ─────────────────────
# Detection is the expensive part; month projection and the history chart are
# cheap once the series list exists. All three Subscriptions endpoints read
# through get_cached_detection so a tab open (and a month ‹ ›) pays for it once.
# Single-flight: concurrent callers for the same key wait on one compute rather
# than racing into a second full scan (startup warm-up overlapping a click).
_detection_lock = threading.Lock()
_detection_inflight: dict = {}  # key -> threading.Event


def get_cached_detection(user_id, lookback_months: int = 18,
                         min_occurrences: int = 3) -> dict:
    """Return the detection payload for ``user_id``, computing at most once.

    Reads and writes ``core.recurring_cache``, keyed by
    ``(user_id, lookback_months, min_occurrences)`` and pinned to
    ``core.data_version``. Callers receive a **deep copy** so a route cannot
    corrupt the cache by mutating the response body. Opens its own DB
    connection when a compute is needed.
    """
    if min_occurrences < 2:
        raise ValueError("min_occurrences must be at least 2")

    import core
    from data import db

    key = (user_id, lookback_months, min_occurrences)

    while True:
        with _detection_lock:
            cached = core.recurring_cache.get(key)
            if cached and cached[0] == core.data_version:
                return copy.deepcopy(cached[1])

            event = _detection_inflight.get(key)
            if event is None:
                event = threading.Event()
                _detection_inflight[key] = event
                leader = True
                version_at_start = core.data_version
            else:
                leader = False

        if not leader:
            event.wait(timeout=120)
            continue

        try:
            with db.db_conn() as conn:
                result = detect_recurring(
                    conn, user_id,
                    lookback_months=lookback_months,
                    min_occurrences=min_occurrences,
                )
                # Hidden series ride with the list payload; calendar/history
                # ignore the key. Cached together so dismissals stay coherent.
                result["dismissed"] = _dismissed_payload(
                    _load_dismissed(conn, user_id))

            with _detection_lock:
                if core.data_version == version_at_start:
                    core.recurring_cache[key] = (core.data_version, result)
                    return copy.deepcopy(result)
                # A write landed mid-flight — drop the stale result and retry.
        finally:
            with _detection_lock:
                if _detection_inflight.get(key) is event:
                    del _detection_inflight[key]
                event.set()


def warm_recurring_cache(user_id=None, lookback_months: int = 18,
                         min_occurrences: int = 3) -> bool:
    """Populate the shared detection cache. Never raises.

    Used from the desktop launcher on a background thread so the first
    Subscriptions open does not pay for a cold scan. An empty or missing DB is
    an ordinary first-run case — log and return False.
    """
    try:
        if user_id is None:
            import config
            user_id = config.LOCAL_USER_ID
        get_cached_detection(
            user_id,
            lookback_months=lookback_months,
            min_occurrences=min_occurrences,
        )
        return True
    except Exception as exc:
        print(f"[balance] recurring cache warm-up failed: {exc}")
        return False


def warm_recurring_cache_in_background(user_id=None, lookback_months: int = 18,
                                       min_occurrences: int = 3):
    """Fire-and-forget warm-up. Does not start from imports or the test suite."""
    thread = threading.Thread(
        target=warm_recurring_cache,
        kwargs={
            "user_id": user_id,
            "lookback_months": lookback_months,
            "min_occurrences": min_occurrences,
        },
        name="recurring-warm",
        daemon=True,
    )
    thread.start()
    return thread


def detect_recurring(conn, user_id, lookback_months: int = 18,
                     min_occurrences: int = 3,
                     today: date | None = None,
                     dismissed: set | None = None,
                     overrides: dict | None = None) -> dict:
    """Detect recurring transaction series for ``user_id``.

    ``conn`` is an open connection yielding dict rows.
    ``dismissed`` is an optional set of signatures (see :func:`signature`) to
    exclude; if ``None``, the ``recurring_dismissed`` table is queried for this
    user.

    Status and lookback anchor to the newest transaction date when ``today`` is
    omitted (falling back to ``date.today()`` only on an empty ledger), so a
    monthly bank import ending last month is not read as every series overdue.

    Returns ``{"summary", "items", "latest_imported_month", "reference_date"}``
    sorted by monthly cost desc. Transfer / investment series are detected but
    excluded from the summary expense total.
    """
    if min_occurrences < 2:
        raise ValueError("min_occurrences must be at least 2")

    imported = latest_imported_date(conn, user_id)
    latest_month = _month_key(imported) if imported else None
    # Anchor status to the data, not the wall clock — unless the caller pinned
    # a date (tests do).
    if today is None:
        today = imported or date.today()
    reference_date = today.isoformat()

    # Widen the SQL window enough for two yearly charges; the monthly gates
    # still use the caller's lookback via the events that fall inside it, and
    # yearly candidates may reach further back inside the same fetch.
    query_months = max(lookback_months, _YEARLY_LOOKBACK_MONTHS)
    cutoff = today - timedelta(days=int(query_months * 30.4))
    monthly_cutoff = today - timedelta(days=int(lookback_months * 30.4))

    if dismissed is None:
        dismissed = _load_dismissed(conn, user_id)
    if overrides is None:
        overrides = _load_overrides(conn, user_id)

    rows = conn.execute(
        """
        SELECT t.store AS store, t.type AS type, t.amount AS amount,
               t.date AS date, c.name AS category
        FROM transactions t
        LEFT JOIN categories c ON t.category_id = c.id
        WHERE t.date >= %s AND t.user_id = %s
        ORDER BY t.date
        """,
        (cutoff.isoformat(), user_id),
    ).fetchall()

    # Group by (normalized store, type). Keep dates + amounts + categories.
    groups: dict = {}
    for r in rows:
        store = r["store"]
        type_ = r["type"]
        amount = r["amount"]
        date_str = r["date"]
        category = r["category"]
        norm = _normalize_store(store)
        if norm in _SKIP_STORES:
            continue
        d = _parse_date(date_str)
        if d is None:
            continue
        g = groups.setdefault(
            (norm, type_),
            {"norm": norm, "stores": Counter(), "type": type_,
             "events": [], "categories": []},
        )
        g["stores"][store] += 1
        g["events"].append((d, abs(float(amount))))
        if category:
            g["categories"].append(category)

    # Fuzzy-merge variants of the same merchant (e.g. the three YouTube store
    # strings) before cadence analysis, so their charges form one series.
    merged_groups = _merge_variants(list(groups.values()))

    items = []
    for g in merged_groups:
        # Prefer events inside the caller's lookback for monthly/quarterly; keep
        # the wider window available so a yearly pair near the edge still sees
        # both charges.
        all_events = sorted(g["events"])
        recent_events = [e for e in all_events if e[0] >= monthly_cutoff]
        base_events = recent_events if len(recent_events) >= min_occurrences else all_events

        # Try the merchant as one series first. Only when that fails do we split
        # by amount mode — otherwise a variable utility (60/70/80) is carved
        # into useless fragments, while APPLE.COM/BILL at 2.99 + 10.99 still
        # splits after the combined CoV rejects it.
        combined = _analyse_series(
            base_events, g, today, min_occurrences, dismissed, overrides,
        )
        if combined is None and base_events is not all_events:
            combined = _analyse_series(
                all_events, g, today, min_occurrences, dismissed, overrides,
            )
        if combined is not None:
            items.append(combined)
            continue

        for events_pool in (base_events, all_events):
            event_sets = _split_amount_modes(
                events_pool, min(_YEARLY_MIN_OCCURRENCES, min_occurrences)
                if events_pool is all_events else min_occurrences,
            )
            if len(event_sets) < 2:
                continue
            found = False
            for events in event_sets:
                amount_tag = round(statistics.median(a for _, a in events), 2)
                item = _analyse_series(
                    events, g, today, min_occurrences, dismissed, overrides,
                    amount_tag=amount_tag,
                )
                if item is not None:
                    items.append(item)
                    found = True
            if found:
                break

    # Fold in user-added (manual) subscriptions — ones detection missed.
    items.extend(_load_manual(conn, user_id, overrides))

    items.sort(key=lambda x: x["monthly_cost"], reverse=True)

    # Each group totals on its own, and the headline totals only the group the
    # page is named after.
    #
    # The old rule was "every expense that is not a transfer and has not
    # stopped", which on the real database made the headline 774 EUR/mo: 637 EUR
    # of rent, 48 EUR of phone bill, 12 EUR of takeaway, and 73 EUR of the
    # services the page exists to show. Two true numbers making one false
    # sentence. Stopped series still stay out of every total for the older
    # reason — a service that ended is not part of what anyone pays each month —
    # and stay in `items` so the table can list them under Ended.
    def _live(group):
        return [i for i in items
                if i["group"] == group
                and i["type"] == "expense"
                and i["status"] != "stopped"]

    groups = {}
    for name in GROUPS:
        live = _live(name)
        groups[name] = {
            "count": sum(1 for i in items if i["group"] == name),
            "active_count": len(live),
            "monthly_total": round(sum(i["monthly_cost"] for i in live), 2),
            "annual_total": round(sum(i["annual_cost"] for i in live), 2),
        }

    subs = groups[GROUP_SUBSCRIPTION]
    summary = {
        "count": len(items),
        # How many series the totals are actually built from — the table below
        # is longer, because it also lists the bills, the transfers, the
        # everyday spending and the ones that ended.
        "active_count": subs["active_count"],
        "monthly_total": subs["monthly_total"],
        "annual_total": subs["annual_total"],
        "ended_count": sum(1 for i in items if i["status"] == "stopped"),
        "groups": groups,
    }
    return {
        "summary": summary,
        "items": items,
        "latest_imported_month": latest_month,
        "reference_date": reference_date,
    }


def build_recurring_calendar(conn, user_id, month: str | None = None,
                             lookback_months: int = 18,
                             min_occurrences: int = 3,
                             detection: dict | None = None) -> dict:
    """Dated recurring charges for one calendar month, plus month-level summary.

    ``month`` is ``YYYY-MM`` and defaults to ``latest_imported_month``. Charges
    are the real transactions behind each detected subscription-group series
    (every merged store variant), so the calendar and the history chart agree.

    Pass ``detection`` (from :func:`get_cached_detection`) to skip a second
    scan — month switches only need the cheap projection over that result.
    """
    result = detection if detection is not None else detect_recurring(
        conn, user_id, lookback_months=lookback_months,
        min_occurrences=min_occurrences,
    )
    latest_month = result.get("latest_imported_month")
    lo, hi = imported_month_bounds(conn, user_id)

    if month is None:
        month = latest_month
    if month is None:
        # Empty ledger — nothing to show, but the shape stays stable.
        return {
            "month": None,
            "latest_imported_month": None,
            "available_months": {"min": None, "max": None},
            "charges": [],
            "summary": {
                "month_total": 0.0,
                "prev_month_total": 0.0,
                "delta_vs_prev_month": 0.0,
                "charge_count": 0,
                "active_subscriptions_count": 0,
                "annualized_total": 0.0,
                "daily_average": 0.0,
                "top_category": None,
            },
        }

    try:
        year_i, month_i = int(month[:4]), int(month[5:7])
        if not (1 <= month_i <= 12) or month != f"{year_i:04d}-{month_i:02d}":
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("month must be YYYY-MM") from None

    prev_y, prev_m = _shift_month(year_i, month_i, -1)
    prev_month = f"{prev_y:04d}-{prev_m:02d}"

    # Map every original store string of every subscription series onto the
    # series metadata. One descriptor can own several amount-split series, so
    # the value is a list; a charge is matched to the closest avg_amount.
    # Matching on the display name alone would drop the variants merging exists
    # to join.
    series_by_store: dict[str, list] = {}
    for item in result["items"]:
        if item["group"] != GROUP_SUBSCRIPTION or item["type"] != "expense":
            continue
        for store in (item.get("stores") or [item["store"]]):
            series_by_store.setdefault((store or "").strip().lower(), []).append(item)

    def _match_series(store_key: str, amount: float):
        candidates = series_by_store.get(store_key) or []
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        return min(candidates, key=lambda i: abs(float(i["avg_amount"]) - amount))

    # Exclusive end = first day of next month.
    next_y, next_m = _shift_month(year_i, month_i, 1)
    month_end = f"{next_y:04d}-{next_m:02d}-01"
    prev_start = f"{prev_month}-01"

    charges = []
    prev_total = 0.0
    if series_by_store:
        rows = conn.execute(
            "SELECT date, store, amount, category_id FROM transactions "
            "WHERE user_id = %s AND type = 'expense' "
            "AND date >= %s AND date < %s "
            "ORDER BY date, amount DESC",
            (user_id, prev_start, month_end),
        ).fetchall()
        # Category names for the month's charges (one lookup).
        cat_ids = {r["category_id"] for r in rows if r["category_id"]}
        cat_names = {}
        if cat_ids:
            # SQLite/psycopg bridge: build an IN list safely from known ints.
            placeholders = ", ".join(["%s"] * len(cat_ids))
            for crow in conn.execute(
                f"SELECT id, name FROM categories WHERE id IN ({placeholders})",
                tuple(cat_ids),
            ).fetchall():
                cat_names[crow["id"]] = crow["name"]

        for r in rows:
            raw = r["store"] or ""
            key = raw.strip().lower()
            amt = abs(float(r["amount"]))
            item = _match_series(key, amt)
            if item is None:
                continue
            d = _parse_date(r["date"])
            if d is None:
                continue
            row_month = _month_key(d)
            if row_month == prev_month:
                prev_total += amt
                continue
            if row_month != month:
                continue
            cat = item.get("category") or cat_names.get(r["category_id"])
            charges.append({
                "date": d.isoformat(),
                "day": d.day,
                "store": item["store"],
                "raw_store": raw,
                "amount": round(amt, 2),
                "category": cat,
                "group": item["group"],
                "cadence": item["cadence"],
                "signature": item["signature"],
                "annual_cost": item["annual_cost"],
            })

    month_total = round(sum(c["amount"] for c in charges), 2)
    prev_total = round(prev_total, 2)
    for c in charges:
        c["share_pct"] = (round(c["amount"] / month_total * 100, 1)
                          if month_total else 0.0)

    # Days in the requested month (calendar month, not "days with data").
    if month_i == 12:
        days_in_month = 31
    else:
        days_in_month = (date(year_i, month_i + 1, 1) - date(year_i, month_i, 1)).days

    cat_totals: Counter = Counter()
    cat_counts: Counter = Counter()
    for c in charges:
        name = c.get("category") or "Other"
        cat_totals[name] += c["amount"]
        cat_counts[name] += 1
    top_category = None
    if cat_totals:
        top_name, top_amt = cat_totals.most_common(1)[0]
        top_category = {
            "name": top_name,
            "amount": round(top_amt, 2),
            "share_pct": round(top_amt / month_total * 100, 1) if month_total else 0.0,
            "count": cat_counts[top_name],
        }

    active = result["summary"]["active_count"]
    return {
        "month": month,
        "latest_imported_month": latest_month,
        "available_months": {"min": lo, "max": hi},
        "charges": charges,
        "summary": {
            "month_total": month_total,
            "prev_month_total": prev_total,
            "delta_vs_prev_month": round(month_total - prev_total, 2),
            "charge_count": len(charges),
            "active_subscriptions_count": active,
            "annualized_total": result["summary"]["annual_total"],
            "daily_average": round(month_total / days_in_month, 2) if days_in_month else 0.0,
            "top_category": top_category,
        },
    }


if __name__ == "__main__":  # manual smoke run against the live DB
    import sys

    from data import db

    with db.db_conn() as conn:
        row = conn.execute("SELECT min(id) AS uid FROM users").fetchone()
        user_id = row["uid"] if row else None
        if user_id is None:
            print("No users in the database — nothing to detect. "
                  "Create a user first.")
            sys.exit(0)
        result = detect_recurring(conn, user_id)

    s = result["summary"]
    print(f"Detected {s['count']} recurring series — "
          f"monthly recurring expense ≈ {s['monthly_total']:.0f} EUR, "
          f"annual ≈ {s['annual_total']:.0f} EUR\n")
    print(f"{'mo cost':>8}  {'cadence':<9} {'n':>3} {'conf':>4}  "
          f"{'status':<13} {'store':<30} next due")
    for i in result["items"][:30]:
        print(f"{i['monthly_cost']:>8.0f}  {i['cadence']:<9} {i['occurrences']:>3} "
              f"{i['confidence']:>4.2f}  {i['status']:<13} {i['store'][:30]:<30} {i['next_date']}")
