"""SQLite connection and schema."""

import os
import re
import sqlite3

from . import airports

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


# What came after the first version, by PRAGMA user_version: each step runs once, on a new database too.
MIGRATIONS = (
    # 1: flights with their airports and check-in, addresses, what the map found, and travelers' documents.
    """
    ALTER TABLE bookings ADD COLUMN flight_number TEXT NOT NULL DEFAULT '';
    -- IATA codes (airports.py).
    ALTER TABLE bookings ADD COLUMN from_airport TEXT;
    ALTER TABLE bookings ADD COLUMN to_airport TEXT;
    ALTER TABLE bookings ADD COLUMN address TEXT NOT NULL DEFAULT '';
    -- How long before departure web check-in opens, when it isn't the airline's (checkin.py).
    ALTER TABLE bookings ADD COLUMN checkin_minutes INTEGER;
    ALTER TABLE bookings ADD COLUMN checked_in INTEGER NOT NULL DEFAULT 0;
    -- An airline's own time, by its name's slug.
    CREATE TABLE airlines (airline TEXT PRIMARY KEY, checkin_minutes INTEGER NOT NULL);
    -- What the user was told (reminders.py): `event` is the departure or the stay's day it was about.
    CREATE TABLE reminders (
        booking_id INTEGER NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        event TEXT NOT NULL,
        sent_at TEXT NOT NULL,
        PRIMARY KEY (booking_id, kind, event)
    );
    -- Where OpenStreetMap says a place is; without lat, it doesn't know it (places.py).
    CREATE TABLE places (query TEXT PRIMARY KEY, lat REAL, lon REAL, looked_at TEXT NOT NULL);
    -- One per traveler, by the name's slug, for all their trips.
    CREATE TABLE documents (
        traveler TEXT PRIMARY KEY,
        document TEXT NOT NULL,
        expires TEXT,
        notes TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    """,
)
_ROUTE = re.compile(r"\b([A-Z]{3})\s*(?:→|->|–|-|>)\s*([A-Z]{3})\b")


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
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    if conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS):
        return
    # The server and the page may open a database at once: the second waits here, and finds it done.
    conn.execute("BEGIN IMMEDIATE")
    with conn:
        done = conn.execute("PRAGMA user_version").fetchone()[0]
        for step in MIGRATIONS[done:]:
            # Not executescript, which would commit first.
            for statement in re.sub(r"--.*", "", step).split(";"):
                conn.execute(statement)
        if done < 1:
            _airports_from_notes(conn)
        conn.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")


def _airports_from_notes(conn: sqlite3.Connection) -> None:
    """The first version kept a flight's route in its notes ("AEP → SCL"): the airports it names are the flight's,
    and notes that said nothing else are emptied."""
    for row in conn.execute("SELECT id, notes FROM bookings WHERE type = 'flight'").fetchall():
        found = _ROUTE.search(row["notes"])
        if found and airports.find(found[1]) and airports.find(found[2]):
            rest = "" if found[0] == row["notes"].strip() else row["notes"]
            conn.execute(
                "UPDATE bookings SET from_airport = ?, to_airport = ?, notes = ? WHERE id = ?",
                (found[1], found[2], rest, row["id"]),
            )


def setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    if setting(conn, key) != value:
        with conn:
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
