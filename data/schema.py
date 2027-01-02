"""Schema + seeding for the local SQLite database.

This module owns the **schema**, the category seeding and the file backups.

The app is single-user. A ``users`` table and a ``user_id`` column on every
table survive from an earlier multi-user port; they are kept purely as an
internal anchor so the user-scoped queries throughout the app run unchanged
against the one fixed local user (``config.LOCAL_USER_ID``).

Public shape (app.py, routes/, services/ import from here):

- ``db_conn``            — re-exported from :mod:`data.db`.
- ``get_db()``           — a direct connection the caller commits + closes.
- ``init_db()``          — build the full schema idempotently.
- ``seed_categories_for_user(conn, user_id)`` — seed default categories.
- ``seed_local_user()``  — ensure the local user + its categories exist.
- ``backup_db`` / ``list_backups`` — timestamped file copies of the database.

Param style is ``%s`` and rows come back as dicts: the SQL is written
psycopg-flavoured and :mod:`data.sqlite` translates it on the way to sqlite3.
"""

import os
import shutil
from datetime import date, datetime, timedelta

import config
from data import db
from data.db import db_conn  # noqa: F401  re-export: `from data.schema import db_conn`

# Default categories — 28 expense + 6 income = 34 total. Single source of truth
# for per-user seeding on both backends.
EXPENSE_CATEGORIES = [
    "Car charging", "Car maintenance", "Car parking", "Car payment",
    "Clothing", "Condo fees", "Debt", "Dog", "Electronics",
    "Entertainment", "Exercise", "Gas", "Gifts", "Going out",
    "Groceries", "Home maintenance", "Insurance", "Investments",
    "Lunch", "Medical", "Other", "Public transportation", "Rent",
    "Restaurant", "Telecom", "Travel", "Utilities", "Work",
]

INCOME_CATEGORIES = [
    "Job", "Side project", "Kela", "Expense reimbursement",
    "Other", "Investments",
]


# ===========================================================================
# SQLite schema (desktop) — the local single-user build
# ===========================================================================
# Ported 1:1 from the Postgres schema below:
#   BIGINT GENERATED ... AS IDENTITY  -> INTEGER PRIMARY KEY AUTOINCREMENT
#   DOUBLE PRECISION                  -> REAL
#   TIMESTAMPTZ / JSONB               -> TEXT
#   DEFAULT to_char(now()...)         -> DEFAULT (datetime('now'))  (UTC, "YYYY-MM-DD HH:MM:SS")
# user_id columns + the users table are kept so the multi-user query layer runs
# unchanged; desktop just uses one fixed user. FK cascades need PRAGMA
# foreign_keys=ON, which db_sqlite sets on every connection.
_NOW_SQLITE = "(datetime('now'))"

SCHEMA_DDL_SQLITE = f"""
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    google_sub    TEXT NOT NULL UNIQUE,
    email         TEXT NOT NULL,
    name          TEXT,
    picture       TEXT,
    created_at    TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    last_login_at TEXT,
    status        TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','approved','denied')),
    role          TEXT NOT NULL DEFAULT 'user'
                  CHECK (role IN ('user','admin')),
    note          TEXT,
    decided_at    TEXT,
    decided_by    INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS import_preferences (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    default_currency TEXT NOT NULL DEFAULT 'EUR'
);

CREATE TABLE IF NOT EXISTS import_exchange_rates (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    currency TEXT NOT NULL,
    requested_date TEXT NOT NULL,
    rate_date TEXT NOT NULL,
    rate TEXT NOT NULL,
    PRIMARY KEY (user_id, currency, requested_date)
);

CREATE TABLE IF NOT EXISTS categories (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    type       TEXT NOT NULL CHECK (type IN ('expense', 'income')),
    is_default INTEGER NOT NULL DEFAULT 1,
    color      TEXT,
    icon       TEXT,
    created_at TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    updated_at TEXT NOT NULL DEFAULT {_NOW_SQLITE}
);

CREATE TABLE IF NOT EXISTS transactions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    date        TEXT NOT NULL,
    store       TEXT NOT NULL DEFAULT '',
    category_id INTEGER NOT NULL REFERENCES categories(id),
    amount      REAL NOT NULL,
    -- Full pre-split amount when ÷2 Split costs (or a category split) wrote
    -- only the user's share into ``amount``. NULL means the row is not split
    -- — receipt matching then compares against ``amount`` as usual.
    original_amount REAL,
    type        TEXT NOT NULL CHECK (type IN ('expense', 'income')),
    -- Which import created this row, so an import can be taken back whole.
    -- NULL for anything typed in by hand, and for everything imported before
    -- the column existed. Cleared, not cascaded, if the batch record goes.
    import_batch_id INTEGER REFERENCES import_batches(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    updated_at  TEXT NOT NULL DEFAULT {_NOW_SQLITE}
);

CREATE TABLE IF NOT EXISTS import_batches (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    filename    TEXT NOT NULL,
    imported_at TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    status      TEXT NOT NULL DEFAULT 'pending'
);

CREATE TABLE IF NOT EXISTS import_staging (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id            INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    date               TEXT NOT NULL,
    store              TEXT NOT NULL DEFAULT '',
    suggested_category TEXT,
    amount             REAL NOT NULL,
    type               TEXT NOT NULL DEFAULT 'expense',
    confirmed          INTEGER NOT NULL DEFAULT 0,
    final_category_id  INTEGER REFERENCES categories(id),
    import_batch_id    INTEGER NOT NULL REFERENCES import_batches(id)
);

CREATE TABLE IF NOT EXISTS import_formats (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    signature   TEXT NOT NULL,
    delimiter   TEXT NOT NULL,
    date_col    INTEGER NOT NULL,
    amount_col  INTEGER NOT NULL,
    store_col   INTEGER,
    amount_sign TEXT NOT NULL DEFAULT 'neg_expense'
                CHECK (amount_sign IN ('neg_expense','pos_expense')),
    created_at  TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    UNIQUE (user_id, signature)
);

CREATE TABLE IF NOT EXISTS merchant_rules (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    pattern     TEXT NOT NULL,
    category_id INTEGER NOT NULL REFERENCES categories(id),
    match_type  TEXT NOT NULL DEFAULT 'exact' CHECK (match_type IN ('exact', 'contains', 'smart')),
    created_at  TEXT NOT NULL DEFAULT {_NOW_SQLITE}
);

CREATE TABLE IF NOT EXISTS month_notes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    month      TEXT NOT NULL,
    note       TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    UNIQUE (user_id, month)
);

CREATE TABLE IF NOT EXISTS accounts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    type        TEXT NOT NULL CHECK (type IN ('asset', 'liability')),
    sort_order  INTEGER NOT NULL DEFAULT 0,
    is_archived INTEGER NOT NULL DEFAULT 0,
    external_id TEXT,
    group_name  TEXT,
    created_at  TEXT NOT NULL DEFAULT {_NOW_SQLITE}
);

-- holdings — per-product leaf rows for imported investment accounts, snapshotted
-- by as_of so development can be tracked over time. The account total per as_of
-- lives in account_balances (= Σ value_eur). Reachable only via account_id (which
-- is user-scoped through accounts), so no user_id column is needed here.
CREATE TABLE IF NOT EXISTS holdings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    as_of       TEXT NOT NULL,
    name        TEXT NOT NULL,
    isin        TEXT,
    units       REAL,
    value_eur   REAL NOT NULL,
    return_pct  REAL,
    return_eur  REAL,
    currency    TEXT,
    created_at  TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    UNIQUE (account_id, as_of, name)
);

CREATE TABLE IF NOT EXISTS recurring_dismissed (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    signature    TEXT NOT NULL,
    dismissed_at TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    UNIQUE (user_id, signature)
);

CREATE TABLE IF NOT EXISTS recurring_overrides (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    signature  TEXT NOT NULL,
    group_name TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    UNIQUE (user_id, signature)
);

CREATE TABLE IF NOT EXISTS manual_subscriptions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    store      TEXT NOT NULL,
    amount     REAL NOT NULL,
    cadence    TEXT NOT NULL DEFAULT 'monthly'
               CHECK (cadence IN ('monthly', 'quarterly', 'yearly')),
    category   TEXT,
    type       TEXT NOT NULL DEFAULT 'expense' CHECK (type IN ('expense', 'income')),
    created_at TEXT NOT NULL DEFAULT {_NOW_SQLITE}
);

CREATE TABLE IF NOT EXISTS account_balances (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    as_of      TEXT NOT NULL,
    balance    REAL NOT NULL,
    created_at TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    UNIQUE (account_id, as_of)
);

CREATE TABLE IF NOT EXISTS bank_sessions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id    TEXT NOT NULL,
    aspsp_name    TEXT,
    aspsp_country TEXT,
    valid_until   TEXT,
    accounts      TEXT,
    created_at    TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    UNIQUE (user_id)
);

CREATE TABLE IF NOT EXISTS portfolio_settings (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    payload TEXT NOT NULL DEFAULT '{{}}'
);

CREATE TABLE IF NOT EXISTS portfolio_market_cache (
    cache_key TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    refreshed_at TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    status TEXT NOT NULL DEFAULT 'ok'
);

CREATE TABLE IF NOT EXISTS portfolio_flows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    amount REAL NOT NULL
);

-- One planning document per user: scenarios, assumptions and life events.
-- Additive. An older build ignores the table, and init_db creates it on the
-- next launch. Nothing else in the schema points at it.
CREATE TABLE IF NOT EXISTS planning_plans (
    user_id    INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    payload    TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT {_NOW_SQLITE}
);

CREATE INDEX IF NOT EXISTS idx_bank_sessions_user ON bank_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_users_status ON users(status);
CREATE INDEX IF NOT EXISTS idx_categories_user ON categories(user_id);
CREATE INDEX IF NOT EXISTS idx_accounts_user ON accounts(user_id);
CREATE INDEX IF NOT EXISTS idx_transactions_user_date ON transactions(user_id, date);
CREATE INDEX IF NOT EXISTS idx_transactions_user_category ON transactions(user_id, category_id);
CREATE INDEX IF NOT EXISTS idx_transactions_user_type ON transactions(user_id, type);
CREATE INDEX IF NOT EXISTS idx_merchant_rules_user_pattern ON merchant_rules(user_id, pattern);
CREATE INDEX IF NOT EXISTS idx_account_balances_user_asof ON account_balances(user_id, as_of);
CREATE INDEX IF NOT EXISTS idx_account_balances_account ON account_balances(account_id);
CREATE INDEX IF NOT EXISTS idx_manual_subscriptions_user ON manual_subscriptions(user_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_accounts_external_id
    ON accounts(user_id, external_id) WHERE external_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_holdings_account_asof ON holdings(account_id, as_of);
-- Writes made by the local MCP server, and the payload that reverses each one.
-- Additive: an older app build ignores the table, and init_db creates it on
-- the next launch. Nothing else in the schema points at it.
CREATE TABLE IF NOT EXISTS mcp_audit (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at   TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    action       TEXT NOT NULL,
    summary      TEXT NOT NULL,
    undone       INTEGER NOT NULL DEFAULT 0,
    undone_at    TEXT,
    undo_kind    TEXT NOT NULL,
    undo_payload TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_portfolio_flows_user_date ON portfolio_flows(user_id, date);
CREATE INDEX IF NOT EXISTS idx_portfolio_flows_account ON portfolio_flows(account_id);
CREATE INDEX IF NOT EXISTS idx_mcp_audit_user_created ON mcp_audit(user_id, created_at);

-- Receipts: OCR'd paper/PDF/CSV imports with line items, optionally linked to
-- a bank transaction by amount+date. Additive — older builds ignore these
-- tables, and init_db creates them on the next launch.
CREATE TABLE IF NOT EXISTS receipts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    merchant        TEXT,
    receipt_date    TEXT,
    total           REAL,
    currency        TEXT NOT NULL DEFAULT 'EUR',
    ocr_text        TEXT,
    source_filename TEXT,
    source_path     TEXT,
    source_type     TEXT NOT NULL DEFAULT 'image'
                    CHECK (source_type IN ('image','pdf','csv','text')),
    content_hash    TEXT,
    byte_size       INTEGER,
    transaction_id  INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    match_status    TEXT NOT NULL DEFAULT 'unmatched'
                    CHECK (match_status IN ('unmatched','auto','manual','ambiguous')),
    created_at      TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    updated_at      TEXT NOT NULL DEFAULT {_NOW_SQLITE}
);

CREATE TABLE IF NOT EXISTS receipt_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id  INTEGER NOT NULL REFERENCES receipts(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    quantity    REAL,
    unit_price  REAL,
    total_price REAL NOT NULL,
    sort_order  INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_receipts_user ON receipts(user_id);
CREATE INDEX IF NOT EXISTS idx_receipts_user_date ON receipts(user_id, receipt_date);
CREATE INDEX IF NOT EXISTS idx_receipts_transaction ON receipts(transaction_id);
CREATE INDEX IF NOT EXISTS idx_receipt_items_receipt ON receipt_items(receipt_id);
CREATE INDEX IF NOT EXISTS idx_receipt_items_name ON receipt_items(name);

-- iPhone → iCloud Drive inbox. Opt-in; content-hash makes re-sends idempotent.
CREATE TABLE IF NOT EXISTS receipt_inbox_preferences (
    user_id               INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    enabled               INTEGER NOT NULL DEFAULT 0,
    shortcut_url          TEXT,
    -- App version that last auto-retried files left in failed/. Lets a
    -- Quartz / OCR fix pick stuck receipts back up after an update.
    failed_retry_version  TEXT
);

CREATE TABLE IF NOT EXISTS receipt_inbox_seen (
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    content_hash    TEXT NOT NULL,
    source_filename TEXT,
    receipt_id      INTEGER REFERENCES receipts(id) ON DELETE SET NULL,
    status          TEXT NOT NULL
                    CHECK (status IN ('imported','duplicate','failed')),
    error           TEXT,
    seen_at         TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    PRIMARY KEY (user_id, content_hash)
);

CREATE INDEX IF NOT EXISTS idx_receipt_inbox_seen_user_seen
    ON receipt_inbox_seen(user_id, seen_at);

-- Personal CPI: Statistics Finland CPI cache + editable category→COICOP map.
-- Additive — older builds ignore these tables.
CREATE TABLE IF NOT EXISTS cpi_cache (
    cache_key    TEXT PRIMARY KEY,
    payload      TEXT NOT NULL,
    refreshed_at TEXT NOT NULL DEFAULT {_NOW_SQLITE},
    status       TEXT NOT NULL DEFAULT 'ok'
);

CREATE TABLE IF NOT EXISTS cpi_category_map (
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category_name TEXT NOT NULL,
    coicop        TEXT NOT NULL,
    label         TEXT,
    PRIMARY KEY (user_id, category_name)
);
"""


# ---------------------------------------------------------------------------
# Direct (non-pooled) connection — caller commits + closes
# ---------------------------------------------------------------------------
def get_db():
    """Return a direct connection the caller is responsible for committing + closing."""
    return db.get_db()


# ---------------------------------------------------------------------------
# Schema creation
# ---------------------------------------------------------------------------
def init_db():
    """Create the full schema, idempotently.

    Everything is ``IF NOT EXISTS`` so this is safe to run repeatedly. Does NOT
    seed categories — see :func:`seed_categories_for_user` / :func:`seed_local_user`.
    """
    db.run_sql_script(SCHEMA_DDL_SQLITE)
    _ensure_sqlite_columns()


def _ensure_sqlite_columns():
    """Additive column migrations for existing SQLite installs.

    ``CREATE TABLE IF NOT EXISTS`` never alters an existing table, and SQLite
    has no ``ADD COLUMN IF NOT EXISTS`` — so check pragma info and add what's
    missing. Idempotent; runs on every startup.
    """
    with db.db_conn() as conn:
        for table, column in (("import_staging", "import_fx"),
                              ("transactions", "import_fx"),
                              ("import_batches", "import_summary")):
            columns = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if column not in columns:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(categories)").fetchall()}
        if "color" not in cols:
            conn.execute("ALTER TABLE categories ADD COLUMN color TEXT")
        if "icon" not in cols:
            conn.execute("ALTER TABLE categories ADD COLUMN icon TEXT")
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(transactions)").fetchall()}
        if "import_batch_id" not in cols:
            # Rows imported before this column stay NULL: there is no way to
            # work out after the fact which import they came from, and guessing
            # would put an undo button on transactions it might not own.
            conn.execute("ALTER TABLE transactions ADD COLUMN import_batch_id INTEGER "
                         "REFERENCES import_batches(id) ON DELETE SET NULL")
        if "original_amount" not in cols:
            # Additive only — existing halved imports left no trail of the full
            # amount, so there is nothing honest to backfill.
            conn.execute("ALTER TABLE transactions ADD COLUMN original_amount REAL")
        # Receipt originals: content-addressed blob metadata. Older DBs that
        # already have the receipts table get the columns added here; brand-new
        # installs take them from CREATE TABLE above.
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(receipts)").fetchall()}
        if cols:
            if "content_hash" not in cols:
                conn.execute("ALTER TABLE receipts ADD COLUMN content_hash TEXT")
            if "byte_size" not in cols:
                conn.execute("ALTER TABLE receipts ADD COLUMN byte_size INTEGER")
        cols = {r["name"] for r in
                conn.execute("PRAGMA table_info(receipt_inbox_preferences)").fetchall()}
        if cols and "failed_retry_version" not in cols:
            conn.execute(
                "ALTER TABLE receipt_inbox_preferences "
                "ADD COLUMN failed_retry_version TEXT"
            )
    _ensure_closed_accounts_zeroed()


def _ensure_closed_accounts_zeroed():
    """Give every already-closed account a zero balance so it leaves the totals.

    Net worth used to skip archived accounts outright, which rewrote the past:
    an account you closed in July vanished from last January as well. Totals now
    come from balances alone, and closing writes a zero at the closing date. Any
    account archived before that change has no such zero, so add one the day
    after its last recorded balance. Idempotent; runs on every startup.
    """
    with db.db_conn() as conn:
        rows = conn.execute(
            """
            SELECT a.id, a.user_id,
                   (SELECT as_of FROM account_balances
                    WHERE account_id = a.id ORDER BY as_of DESC LIMIT 1) AS last_as_of,
                   (SELECT balance FROM account_balances
                    WHERE account_id = a.id ORDER BY as_of DESC LIMIT 1) AS last_balance
            FROM accounts a
            WHERE a.is_archived = 1
            """
        ).fetchall()
        for r in rows:
            if not r["last_as_of"] or not r["last_balance"]:
                continue  # never had a balance, or already ends at zero
            closed_on = (
                date.fromisoformat(r["last_as_of"]) + timedelta(days=1)
            ).isoformat()
            conn.execute(
                "INSERT INTO account_balances (user_id, account_id, as_of, balance) "
                "VALUES (%s, %s, %s, 0) ON CONFLICT (account_id, as_of) DO NOTHING",
                (r["user_id"], r["id"], closed_on),
            )


# ---------------------------------------------------------------------------
# Per-user category seeding
# ---------------------------------------------------------------------------
def seed_categories_for_user(conn, user_id):
    """Seed the default categories for ``user_id`` if they have none.

    Accepts a live connection so the caller controls the transaction. Idempotent:
    a no-op if the user already has any category. 28 expense + 6 income = 34 rows.
    """
    row = conn.execute(
        "SELECT count(*) AS n FROM categories WHERE user_id = %s",
        (user_id,),
    ).fetchone()
    if row["n"] != 0:
        return

    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO categories (user_id, name, type, is_default) "
            "VALUES (%s, %s, 'expense', 1)",
            [(user_id, name) for name in EXPENSE_CATEGORIES],
        )
        cur.executemany(
            "INSERT INTO categories (user_id, name, type, is_default) "
            "VALUES (%s, %s, 'income', 1)",
            [(user_id, name) for name in INCOME_CATEGORIES],
        )


def seed_categories(conn):
    """Removed: categories are per-user now. Use seed_categories_for_user()."""
    raise NotImplementedError(
        "Global seed_categories() was removed in the multi-user port. "
        "Use seed_categories_for_user(conn, user_id) instead."
    )


# ---------------------------------------------------------------------------
# Single-user bootstrap
# ---------------------------------------------------------------------------
def seed_local_user():
    """Ensure the one local user (``config.LOCAL_USER_ID``) exists.

    Creates that row if absent and seeds its default categories, so every
    user-scoped query has a valid user to attach to on a fresh install.
    Idempotent — safe to call on every launch.
    """
    uid = config.LOCAL_USER_ID
    with db.db_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM users WHERE id = %s", (uid,)
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO users (id, google_sub, email, name, status, role) "
                "VALUES (%s, 'local', 'local@localhost', 'Local User', 'approved', 'admin')",
                (uid,),
            )
        seed_categories_for_user(conn, uid)


# ---------------------------------------------------------------------------
# Backups — timestamped file copies next to the database
# ---------------------------------------------------------------------------
def _backups_dir():
    """Directory that holds timestamped SQLite backups (next to the DB file)."""
    return os.path.join(os.path.dirname(os.path.abspath(config.SQLITE_PATH)), "backups")


def backup_db(reason: str = "manual"):
    """Copy the database to ``backups/expenses-<ts>-<reason>.db``; return its path.

    Returns None when the database file does not exist yet — nothing to copy.
    """
    src = config.SQLITE_PATH
    if not os.path.exists(src):
        return None
    dest_dir = _backups_dir()
    os.makedirs(dest_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_reason = "".join(c if c.isalnum() else "-" for c in reason)[:40] or "manual"
    dest = os.path.join(dest_dir, f"expenses-{ts}-{safe_reason}.db")
    shutil.copy2(src, dest)
    return dest


def list_backups() -> list[dict]:
    """List available backups, newest first."""
    dest_dir = _backups_dir()
    if not os.path.isdir(dest_dir):
        return []
    out = []
    for name in os.listdir(dest_dir):
        if not name.endswith(".db"):
            continue
        path = os.path.join(dest_dir, name)
        st = os.stat(path)
        out.append({
            "name": name,
            "path": path,
            "size": st.st_size,
            "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        })
    out.sort(key=lambda b: b["modified"], reverse=True)
    return out
