"""SQLite connection and schema."""

import os
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS trips (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    destination TEXT NOT NULL DEFAULT '',
    start_date TEXT,
    end_date TEXT,
    -- A JSON list of names.
    travelers TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'idea' CHECK (status IN ('idea', 'planned', 'booked', 'done')),
    notes TEXT NOT NULL DEFAULT '',
    -- A budget per currency: nothing is converted.
    budget_ars REAL,
    budget_usd REAL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS itinerary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    date TEXT NOT NULL,
    time TEXT,
    place TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    type TEXT NOT NULL CHECK (type IN ('flight', 'hotel', 'rental', 'other')),
    provider TEXT NOT NULL,
    confirmation_code TEXT NOT NULL DEFAULT '',
    start_date TEXT,
    start_time TEXT,
    end_date TEXT,
    end_time TEXT,
    cost REAL,
    currency TEXT CHECK (currency IN ('ARS', 'USD')),
    notes TEXT NOT NULL DEFAULT '',
    CHECK (cost IS NULL OR currency IS NOT NULL)
);

-- What was spent besides the bookings.
CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    description TEXT NOT NULL,
    date TEXT,
    amount REAL NOT NULL,
    currency TEXT NOT NULL CHECK (currency IN ('ARS', 'USD'))
);

CREATE INDEX IF NOT EXISTS idx_itinerary_trip ON itinerary (trip_id);
CREATE INDEX IF NOT EXISTS idx_bookings_trip ON bookings (trip_id);
CREATE INDEX IF NOT EXISTS idx_expenses_trip ON expenses (trip_id);
"""


class MissingDatabaseError(RuntimeError):
    """TRIPS_DB isn't set."""


def connect(path: str | None = None) -> sqlite3.Connection:
    """Open the database (`path`, or TRIPS_DB) and make sure the schema exists. There's no default: lo9i points
    TRIPS_DB at the server's data folder, outside its code, which updates replace."""
    path = path or os.environ.get("TRIPS_DB")
    if not path:
        raise MissingDatabaseError("TRIPS_DB must point at the database file")
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    return conn
