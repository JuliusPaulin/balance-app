"""Match receipts to bank transactions by amount and date only.

Merchant names disagree between a paper receipt and a bank row (``K-Market
Kamppi`` vs ``K MARKET 1234 HELSINKI``), so they are never used. A candidate
must:

* be an expense
* match the receipt total to the cent against ``original_amount`` when the
  row is a ÷2 / category split (else against ``amount``)
* fall within ``day_window`` calendar days of the receipt date

Exactly one candidate → auto link. Several or none → the UI asks the user.
"""

from __future__ import annotations

from datetime import date, timedelta

import config


def _cents(amount) -> int | None:
    try:
        return int(round(float(amount) * 100))
    except (TypeError, ValueError):
        return None


def find_candidates(conn, user_id, receipt_date, total,
                    day_window=None, exclude_linked=True):
    """Transactions that could belong to this receipt.

    ``exclude_linked`` drops rows already claimed by another receipt, so two
    receipts for the same 12,50 € day do not both auto-attach to one charge.
    """
    if not receipt_date or total is None:
        return []
    window = config.RECEIPT_MATCH_DAY_WINDOW if day_window is None else day_window
    try:
        centre = date.fromisoformat(receipt_date)
    except ValueError:
        return []
    start = (centre - timedelta(days=window)).isoformat()
    end = (centre + timedelta(days=window)).isoformat()
    target = _cents(total)
    if target is None:
        return []

    rows = conn.execute(
        """
        SELECT t.id, t.date, t.store, t.amount, t.original_amount, t.type,
               c.name AS category
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE t.user_id = %s AND t.type = 'expense'
          AND t.date >= %s AND t.date <= %s
        ORDER BY t.date ASC, t.id ASC
        """,
        (user_id, start, end),
    ).fetchall()

    linked = set()
    if exclude_linked:
        linked = {
            r["transaction_id"]
            for r in conn.execute(
                "SELECT transaction_id FROM receipts "
                "WHERE user_id = %s AND transaction_id IS NOT NULL",
                (user_id,),
            ).fetchall()
            if r["transaction_id"] is not None
        }

    out = []
    for row in rows:
        if exclude_linked and row["id"] in linked:
            continue
        # ÷2 split costs: the bank/import row holds the user's share, while the
        # receipt still shows the full till total. Match against the original
        # (pre-split) amount when we have it.
        match_amount = row["original_amount"]
        if match_amount is None:
            match_amount = row["amount"]
        if _cents(match_amount) != target:
            continue
        out.append({
            "id": row["id"],
            "date": row["date"],
            "store": row["store"],
            "amount": float(row["amount"]),
            "original_amount": (
                float(row["original_amount"])
                if row["original_amount"] is not None else None
            ),
            "category": row["category"],
        })
    return out


def decide_match(candidates):
    """Return (transaction_id|None, match_status)."""
    if len(candidates) == 1:
        return candidates[0]["id"], "auto"
    if len(candidates) > 1:
        return None, "ambiguous"
    return None, "unmatched"


def match_receipt(conn, user_id, receipt_date, total, day_window=None):
    """Candidates plus the auto/ambiguous/unmatched decision."""
    candidates = find_candidates(
        conn, user_id, receipt_date, total, day_window=day_window
    )
    tx_id, status = decide_match(candidates)
    return {"candidates": candidates, "transaction_id": tx_id,
            "match_status": status}


def release_dangling_links(conn, user_id) -> int:
    """Mark receipts unmatched when their transaction is gone.

    ``receipts.transaction_id`` is ON DELETE SET NULL, but ``match_status``
    stayed ``auto`` / ``manual``. The list then said Linked, the detail view
    offered no candidates, and the sidebar badge ignored the row.
    """
    cursor = conn.execute(
        """
        UPDATE receipts
           SET match_status = 'unmatched',
               updated_at = datetime('now')
         WHERE user_id = %s
           AND transaction_id IS NULL
           AND match_status IN ('auto', 'manual')
        """,
        (user_id,),
    )
    return int(cursor.rowcount or 0)
