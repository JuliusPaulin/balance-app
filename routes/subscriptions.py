"""Recurring charges: what was detected, what was dismissed, what was added by hand."""

from flask import Blueprint, request, jsonify
from data.schema import db_conn
from services.recurring import (detect_recurring, build_recurring_calendar,
                       latest_imported_date, GROUPS, GROUP_SUBSCRIPTION,
                       _load_dismissed, _month_key, _shift_month)
import core
from core import current_user_id, bump_data_version

bp = Blueprint("subscriptions", __name__)


def _dismissed_payload(signatures):
    """Shape hidden signatures for the UI.

    A signature is ``store|cadence`` or ``store|cadence|amount`` when one
    descriptor was split into amount-stable series. The store is everything
    before the first ``|``; the cadence is the second segment.
    """
    out = []
    for sig in sorted(signatures):
        parts = sig.split("|")
        out.append({
            "signature": sig,
            "store": parts[0] if parts else sig,
            "cadence": parts[1] if len(parts) > 1 else None,
        })
    return out


@bp.route("/api/recurring")
def recurring():
    """Detected recurring charges & subscriptions (see services/recurring.py)."""
    uid = current_user_id()

    def _int_arg(name, default):
        try:
            return int(request.args.get(name, default))
        except (TypeError, ValueError):
            return default

    lookback = _int_arg("lookback_months", 18)
    min_occ = _int_arg("min_occurrences", 3)
    if min_occ < 2:
        return jsonify({"error": "min_occurrences must be at least 2"}), 400

    key = (uid, lookback, min_occ)
    cached = core.recurring_cache.get(key)
    if cached and cached[0] == core.data_version:
        return jsonify(cached[1])

    with db_conn() as conn:
        result = detect_recurring(conn, uid, lookback_months=lookback,
                                  min_occurrences=min_occ)
        # What the user has hidden rides along with what they have not. The ✕
        # on a row wrote to `recurring_dismissed` and detection then dropped the
        # series without a word, so a series hidden by a misclick left no trace
        # anywhere in the app and took its cost out of the headline with it.
        result["dismissed"] = _dismissed_payload(_load_dismissed(conn, uid))
    core.recurring_cache[key] = (core.data_version, result)
    return jsonify(result)


@bp.route("/api/recurring/dismiss", methods=["POST"])
def dismiss_recurring():
    """Hide a recurring series. Body: {"signature": "<normalized>|<cadence>"}."""
    uid = current_user_id()
    data = request.json or {}
    sig = (data.get("signature") or "").strip()
    if not sig:
        return jsonify({"error": "signature is required"}), 400
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO recurring_dismissed (user_id, signature) VALUES (%s, %s) "
            "ON CONFLICT (user_id, signature) DO NOTHING",
            (uid, sig),
        )
    bump_data_version()
    return jsonify({"dismissed": sig}), 201


@bp.route("/api/recurring/dismiss/<path:sig>", methods=["DELETE"])
def undismiss_recurring(sig):
    """Un-hide a previously dismissed recurring series."""
    uid = current_user_id()
    with db_conn() as conn:
        conn.execute(
            "DELETE FROM recurring_dismissed WHERE user_id = %s AND signature = %s",
            (uid, sig),
        )
    bump_data_version()
    return "", 204


@bp.route("/api/recurring/group", methods=["PUT"])
def set_recurring_group():
    """Re-file one series into another group. Body: {signature, group}.

    Grouping is inferred from the category, which is a good guess and will be
    wrong for somebody: the gym filed under "Exercise" is a subscription, and a
    repeat purchase of running shoes under the same category is not. Sending
    ``group: null`` clears the override and hands the row back to the guess.
    """
    uid = current_user_id()
    data = request.json or {}
    sig = (data.get("signature") or "").strip()
    group = data.get("group")
    if not sig:
        return jsonify({"error": "signature is required"}), 400
    if group is not None and group not in GROUPS:
        return jsonify({"error": f"group must be one of {', '.join(GROUPS)}"}), 400

    with db_conn() as conn:
        if group is None:
            conn.execute(
                "DELETE FROM recurring_overrides "
                "WHERE user_id = %s AND signature = %s",
                (uid, sig),
            )
        else:
            conn.execute(
                "INSERT INTO recurring_overrides (user_id, signature, group_name) "
                "VALUES (%s, %s, %s) "
                "ON CONFLICT (user_id, signature) DO UPDATE SET group_name = %s",
                (uid, sig, group, group),
            )
    bump_data_version()
    return jsonify({"signature": sig, "group": group})


@bp.route("/api/recurring/history")
def recurring_history():
    """What the subscriptions actually cost, month by month. ``?months=12``.

    Not a projection of the current list backwards: each month is the sum of the
    real transactions behind the series in the subscription group, so a service
    that ended shows in the months it charged and then stops, and one that put
    its price up steps up on the month it did. That is the only way the number
    can answer "is this creeping?" rather than restating today's total twelve
    times.

    The window ends on the latest imported month, not the wall-clock month —
    otherwise a December check of a ledger that ends in November pads a blank
    current month onto every chart.

    Stopped series are included for the same reason — they are what the money
    went on at the time. Only the group is filtered.
    """
    uid = current_user_id()
    try:
        months = max(1, min(36, int(request.args.get("months", 12))))
    except (TypeError, ValueError):
        months = 12

    with db_conn() as conn:
        imported = latest_imported_date(conn, uid)
        # Empty ledger: still return a zero-filled window so callers get a
        # stable shape; anchor on today only when there is nothing to import.
        from datetime import date as _date
        anchor = imported or _date.today()
        end_month = _month_key(imported) if imported else None
        y, m = _shift_month(anchor.year, anchor.month, -(months - 1))
        start = f"{y:04d}-{m:02d}-01"

        result = detect_recurring(conn, uid)
        # Every original store string of every subscription series, including
        # the merged variants — matching on the display name alone would drop
        # the "GOOGLE *YouTubePremium" half of a series merging exists to join.
        stores = {s.strip().lower()
                  for i in result["items"] if i["group"] == GROUP_SUBSCRIPTION
                  for s in (i.get("stores") or [i["store"]])}
        buckets = {}
        if stores:
            rows = conn.execute(
                "SELECT substr(date, 1, 7) AS month, store, amount "
                "FROM transactions "
                "WHERE user_id = %s AND type = 'expense' AND date >= %s",
                (uid, start),
            ).fetchall()
            for r in rows:
                if (r["store"] or "").strip().lower() in stores:
                    buckets[r["month"]] = buckets.get(r["month"], 0.0) + abs(float(r["amount"]))

    out = []
    cy, cm = y, m
    for _ in range(months):
        key = f"{cy:04d}-{cm:02d}"
        out.append({"month": key, "total": round(buckets.get(key, 0.0), 2)})
        cy, cm = _shift_month(cy, cm, 1)
    return jsonify({
        "months": out,
        "latest_imported_month": end_month,
    })


@bp.route("/api/recurring/calendar")
def recurring_calendar():
    """Dated recurring charges for one month. ``?month=YYYY-MM``.

    Defaults to the latest imported month. Built for the upcoming calendar-style
    Subscriptions screen; ``/api/recurring`` is unchanged for existing callers.
    """
    uid = current_user_id()
    month = request.args.get("month")
    if month is not None:
        month = month.strip() or None

    def _int_arg(name, default):
        try:
            return int(request.args.get(name, default))
        except (TypeError, ValueError):
            return default

    lookback = _int_arg("lookback_months", 18)
    min_occ = _int_arg("min_occurrences", 3)
    if min_occ < 2:
        return jsonify({"error": "min_occurrences must be at least 2"}), 400

    with db_conn() as conn:
        try:
            payload = build_recurring_calendar(
                conn, uid, month=month,
                lookback_months=lookback, min_occurrences=min_occ,
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
    return jsonify(payload)


_SUB_CADENCES = ("monthly", "quarterly", "yearly")


@bp.route("/api/subscriptions", methods=["POST"])
def add_subscription():
    """Add a manual subscription (one detection missed).

    Body: {store, amount, cadence, category?, type?}. Stored in
    manual_subscriptions and folded into /api/recurring on the next load.
    """
    uid = current_user_id()
    data = request.json or {}
    store = (data.get("store") or "").strip()
    cadence = (data.get("cadence") or "monthly").strip().lower()
    sub_type = (data.get("type") or "expense").strip().lower()
    category = (data.get("category") or "").strip() or None
    try:
        amount = abs(float(data.get("amount")))
    except (TypeError, ValueError):
        return jsonify({"error": "amount must be a number"}), 400
    if not store:
        return jsonify({"error": "store is required"}), 400
    if amount <= 0:
        return jsonify({"error": "amount must be greater than 0"}), 400
    if cadence not in _SUB_CADENCES:
        return jsonify({"error": "cadence must be monthly, quarterly or yearly"}), 400
    if sub_type not in ("expense", "income"):
        return jsonify({"error": "type must be expense or income"}), 400

    with db_conn() as conn:
        row = conn.execute(
            "INSERT INTO manual_subscriptions (user_id, store, amount, cadence, "
            "category, type) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (uid, store, amount, cadence, category, sub_type),
        ).fetchone()
    bump_data_version()
    return jsonify({"id": row["id"]}), 201


@bp.route("/api/subscriptions/<int:sub_id>", methods=["DELETE"])
def delete_subscription(sub_id):
    """Delete a manual subscription owned by the current user."""
    uid = current_user_id()
    with db_conn() as conn:
        conn.execute(
            "DELETE FROM manual_subscriptions WHERE id = %s AND user_id = %s",
            (sub_id, uid),
        )
    bump_data_version()
    return "", 204
