"""SQLite connection and schema."""

import os
import sqlite3

from . import icons

DEFAULT_CATEGORIES = ("utilities", "tax", "insurance", "transport", "housing", "other")
DEFAULT_ASSET_KINDS = ("house", "car", "other")

# The categories and asset_kinds tables, the lists the user manages, are made in _add_list.
SCHEMA = """
-- One row per setting, such as the currency (currency.py).
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL REFERENCES asset_kinds(name) ON UPDATE CASCADE,
    notes TEXT NOT NULL DEFAULT '',
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS obligations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id TEXT REFERENCES assets(id),
    name TEXT NOT NULL,
    category TEXT NOT NULL REFERENCES categories(name),
    notes TEXT NOT NULL DEFAULT '',
    metadata TEXT NOT NULL DEFAULT '{}',
    due_day INTEGER CHECK (due_day BETWEEN 1 AND 31),
    every_months INTEGER NOT NULL DEFAULT 1 CHECK (every_months IN (1, 2, 3, 6, 12)),
    anchor_month INTEGER CHECK (anchor_month BETWEEN 1 AND 12),
    expected_amount REAL,
    -- ISO 4217, its bills' too. NULL only while no main currency is known (currency.py's set fills it).
    currency TEXT,
    created_at TEXT NOT NULL
);

-- One name per asset, and one per "no asset".
CREATE UNIQUE INDEX IF NOT EXISTS idx_obligations_name
    ON obligations (COALESCE(asset_id, ''), name COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS bills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    obligation_id INTEGER REFERENCES obligations(id),
    -- Set only on bills without an obligation. Obligation bills take both
    -- from the obligation (see bills_v).
    asset_id TEXT REFERENCES assets(id),
    category TEXT REFERENCES categories(name),
    -- Billing month, YYYY-MM. Obligation bills only.
    period TEXT,
    estimated INTEGER NOT NULL DEFAULT 0,
    provider TEXT NOT NULL DEFAULT '',
    amount REAL NOT NULL,
    -- As an obligation's.
    currency TEXT,
    due_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'paid')),
    paid_at TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (
        (obligation_id IS NULL AND category IS NOT NULL AND period IS NULL)
        OR (obligation_id IS NOT NULL AND asset_id IS NULL AND category IS NULL
            AND period IS NOT NULL)
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_bills_obligation_period
    ON bills (obligation_id, period) WHERE obligation_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_bills_due ON bills (due_date);
"""

# In one transaction: the page and the MCP server open the database at any time, and neither must find it without its view.
VIEW = """
BEGIN IMMEDIATE;
-- Bills with their effective asset and category.
DROP VIEW IF EXISTS bills_v;
CREATE VIEW bills_v AS
SELECT
    b.id, b.obligation_id,
    CASE WHEN b.obligation_id IS NULL THEN b.asset_id ELSE o.asset_id END AS asset_id,
    CASE WHEN b.obligation_id IS NULL THEN b.category ELSE o.category END AS category,
    b.period, b.estimated, b.provider, b.amount, b.currency, b.due_date, b.status, b.paid_at,
    b.notes, b.created_at, b.updated_at
FROM bills b
LEFT JOIN obligations o ON o.id = b.obligation_id;
COMMIT;
"""


class MissingDatabaseError(RuntimeError):
    """EXPENSES_DB isn't set."""


def connect(path: str | None = None) -> sqlite3.Connection:
    """Open the database (`path`, or EXPENSES_DB) and make sure the schema
    exists, with the default categories and asset kinds in a new one. The path
    has no default: lo9i points EXPENSES_DB at the server's data folder,
    outside its code, which updates replace."""
    path = path or os.environ.get("EXPENSES_DB")
    if not path:
        raise MissingDatabaseError("EXPENSES_DB must point at the database file")
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    _add_list(conn, "categories", DEFAULT_CATEGORIES)
    _add_list(conn, "asset_kinds", DEFAULT_ASSET_KINDS)
    _add_kind_icons(conn)
    conn.executescript(SCHEMA)
    _add_currencies(conn)
    _free_asset_kinds(conn)
    conn.executescript(VIEW)
    return conn


def _add_list(conn: sqlite3.Connection, table: str, defaults: tuple[str, ...]) -> None:
    """A list of names the user manages. The defaults go in only when it's made, so one removed or renamed stays so."""
    if _table_sql(conn, table):
        return
    with conn:
        # The page and the MCP server may both get here: the second waits, then finds it done.
        conn.execute("BEGIN IMMEDIATE")
        if not _table_sql(conn, table):
            conn.execute(f"CREATE TABLE {table} (name TEXT PRIMARY KEY, created_at TEXT NOT NULL)")
            conn.executemany(
                f"INSERT INTO {table} (name, created_at) VALUES (?, datetime('now'))", [(d,) for d in defaults]
            )


def _add_kind_icons(conn: sqlite3.Connection) -> None:
    """Each asset kind's icon: its name's, for those from before they had one."""
    if _has_column(conn, "asset_kinds", "icon"):
        return
    with conn:
        # As in _add_list: the second one waits.
        conn.execute("BEGIN IMMEDIATE")
        if not _has_column(conn, "asset_kinds", "icon"):
            conn.execute(f"ALTER TABLE asset_kinds ADD COLUMN icon TEXT NOT NULL DEFAULT '{icons.DEFAULT}'")
            conn.executemany("UPDATE asset_kinds SET icon = ? WHERE name = ?", [(i, k) for k, i in icons.BY_KIND.items()])


def _free_asset_kinds(conn: sqlite3.Connection) -> None:
    """An assets table from before the kinds were a list only takes the three first ones: made again with its
    rows, as SQLite can't drop a CHECK."""
    if "CHECK (kind IN" not in _table_sql(conn, "assets"):
        return
    # Obligations and bills point at assets while it's replaced. Has no effect inside a transaction.
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            old = _table_sql(conn, "assets")
            if "CHECK (kind IN" in old:
                conn.execute(
                    "CREATE TABLE assets_new (id TEXT PRIMARY KEY, name TEXT NOT NULL,"
                    " kind TEXT NOT NULL REFERENCES asset_kinds(name) ON UPDATE CASCADE,"
                    " notes TEXT NOT NULL DEFAULT '', metadata TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL)"
                )
                columns = "id, name, kind, notes, metadata, created_at"
                conn.execute(f"INSERT INTO assets_new ({columns}) SELECT {columns} FROM assets")
                conn.execute("DROP TABLE assets")
                conn.execute("ALTER TABLE assets_new RENAME TO assets")
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _table_sql(conn: sqlite3.Connection, table: str) -> str:
    """The statement that made the table, "" when there's none."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
    return row["sql"] if row else ""


def _add_currencies(conn: sqlite3.Connection) -> None:
    """Bills and obligations from before each had a currency of its own were in the main one."""
    if _has_column(conn, "bills", "currency") and _has_column(conn, "obligations", "currency"):
        return
    with conn:
        # The page and the MCP server may both get here: the second waits, then finds it done.
        conn.execute("BEGIN IMMEDIATE")
        for table in ("bills", "obligations"):
            if not _has_column(conn, table, "currency"):
                conn.execute(f"ALTER TABLE {table} ADD COLUMN currency TEXT")
                conn.execute(f"UPDATE {table} SET currency = (SELECT value FROM settings WHERE key = 'currency')")


def _has_column(conn: sqlite3.Connection, table: str, name: str) -> bool:
    return any(column["name"] == name for column in conn.execute(f"PRAGMA table_info({table})"))
