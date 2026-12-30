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
    # 2: amounts in any currency, with the day whose rate they're converted at; saved places, packing lists, what's read
    # outside (online.py), how the flights go, the calendar's events and sharing.
    """
    CREATE TABLE bookings_new (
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
        currency TEXT,
        notes TEXT NOT NULL DEFAULT '',
        flight_number TEXT NOT NULL DEFAULT '',
        from_airport TEXT,
        to_airport TEXT,
        address TEXT NOT NULL DEFAULT '',
        checkin_minutes INTEGER,
        checked_in INTEGER NOT NULL DEFAULT 0,
        -- How long before departure they want to be at the airport, when it isn't the settings' (leave.py).
        airport_minutes INTEGER,
        priced_on TEXT,
        CHECK (cost IS NULL OR currency IS NOT NULL)
    );
    INSERT INTO bookings_new SELECT id, trip_id, type, provider, confirmation_code, start_date, start_time, end_date,
        end_time, cost, currency, notes, flight_number, from_airport, to_airport, address, checkin_minutes, checked_in,
        NULL, CASE WHEN cost IS NULL THEN NULL ELSE date('now') END FROM bookings;
    DROP TABLE bookings;
    ALTER TABLE bookings_new RENAME TO bookings;
    CREATE INDEX idx_bookings_trip ON bookings (trip_id);
    CREATE TABLE expenses_new (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
        description TEXT NOT NULL,
        date TEXT,
        amount REAL NOT NULL,
        currency TEXT NOT NULL,
        priced_on TEXT
    );
    INSERT INTO expenses_new SELECT id, trip_id, description, date, amount, currency,
        MIN(COALESCE(date, date('now')), date('now')) FROM expenses;
    DROP TABLE expenses;
    ALTER TABLE expenses_new RENAME TO expenses;
    CREATE INDEX idx_expenses_trip ON expenses (trip_id);
    -- Restaurants and sights they may go to; one put on a day is an itinerary item too.
    CREATE TABLE spots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        kind TEXT NOT NULL,
        address TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE packing (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
        item TEXT NOT NULL,
        done INTEGER NOT NULL DEFAULT 0
    );
    -- `items`: a JSON list.
    CREATE TABLE packing_templates (name TEXT PRIMARY KEY, items TEXT NOT NULL);
    CREATE TABLE kept (key TEXT PRIMARY KEY, value TEXT NOT NULL, read_at TEXT NOT NULL, tried_at TEXT);
    -- `event`: the departure it's of. `state` and what of it was told: JSON.
    CREATE TABLE flight_status (
        booking_id INTEGER PRIMARY KEY REFERENCES bookings(id) ON DELETE CASCADE,
        event TEXT NOT NULL,
        state TEXT NOT NULL,
        told TEXT,
        checked_at TEXT NOT NULL
    );
    -- The calendar's events made for each trip. They outlive it: a removed trip's are still to be taken out there.
    CREATE TABLE events (
        trip_id TEXT NOT NULL,
        key TEXT NOT NULL,
        event_id TEXT NOT NULL,
        content TEXT NOT NULL,
        PRIMARY KEY (trip_id, key)
    );
    ALTER TABLE trips ADD COLUMN calendar INTEGER NOT NULL DEFAULT 0;
    -- The shared page's token (share.py).
    ALTER TABLE trips ADD COLUMN share TEXT;
    -- ISO country code, for what they need to get in (entry.py).
    ALTER TABLE documents ADD COLUMN nationality TEXT NOT NULL DEFAULT '';
    """,
    # 3: what each airline lets on board (baggage.py), `rules` in JSON, and the fare a flight was bought in.
    """
    CREATE TABLE baggage (
        airline TEXT PRIMARY KEY, rules TEXT NOT NULL, source TEXT NOT NULL, checked_on TEXT NOT NULL
    );
    ALTER TABLE bookings ADD COLUMN fare TEXT NOT NULL DEFAULT '';
    """,
    # 4: what the user said a trip doesn't need (todos.py).
    """
    CREATE TABLE dismissed (
        trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE, key TEXT NOT NULL, PRIMARY KEY (trip_id, key)
    );
    """,
    # 5: the calendar each event is in (calendar_sync.py); '' for one put before the user picked it.
    """
    ALTER TABLE events ADD COLUMN calendar TEXT NOT NULL DEFAULT '';
    """,
    # 6: exactly where a saved place is, when it was picked from those suggested (suggestions.py).
    """
    ALTER TABLE spots ADD COLUMN lat REAL;
    ALTER TABLE spots ADD COLUMN lon REAL;
    """,
    # 7: which place it is there (N123, W123, R123) and in Wikidata, for what's told about it (about.py, sights.py).
    """
    ALTER TABLE spots ADD COLUMN osm TEXT NOT NULL DEFAULT '';
    ALTER TABLE spots ADD COLUMN wikidata TEXT NOT NULL DEFAULT '';
    """,
    # 8: bookings of more types (service.BOOKING_TYPES, checked there), and where a bus, a train or a transfer goes from
    # and to. Their numbers go on from the last one given: the calendar's events (`events`) outlive theirs.
    """
    CREATE TABLE bookings_new (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
        type TEXT NOT NULL,
        provider TEXT NOT NULL,
        confirmation_code TEXT NOT NULL DEFAULT '',
        start_date TEXT,
        start_time TEXT,
        end_date TEXT,
        end_time TEXT,
        cost REAL,
        currency TEXT,
        notes TEXT NOT NULL DEFAULT '',
        flight_number TEXT NOT NULL DEFAULT '',
        from_airport TEXT,
        to_airport TEXT,
        address TEXT NOT NULL DEFAULT '',
        checkin_minutes INTEGER,
        checked_in INTEGER NOT NULL DEFAULT 0,
        airport_minutes INTEGER,
        priced_on TEXT,
        fare TEXT NOT NULL DEFAULT '',
        from_place TEXT NOT NULL DEFAULT '',
        to_place TEXT NOT NULL DEFAULT '',
        CHECK (cost IS NULL OR currency IS NOT NULL)
    );
    INSERT INTO bookings_new SELECT id, trip_id, type, provider, confirmation_code, start_date, start_time, end_date,
        end_time, cost, currency, notes, flight_number, from_airport, to_airport, address, checkin_minutes, checked_in,
        airport_minutes, priced_on, fare, '', '' FROM bookings;
    DELETE FROM sqlite_sequence WHERE name = 'bookings_new';
    INSERT INTO sqlite_sequence SELECT 'bookings_new', seq FROM sqlite_sequence WHERE name = 'bookings';
    DROP TABLE bookings;
    ALTER TABLE bookings_new RENAME TO bookings;
    CREATE INDEX idx_bookings_trip ON bookings (trip_id);
    """,
    # 9: exactly where an itinerary item is, and which place that is in OpenStreetMap, as a saved place's (6 and 7).
    """
    ALTER TABLE itinerary ADD COLUMN lat REAL;
    ALTER TABLE itinerary ADD COLUMN lon REAL;
    ALTER TABLE itinerary ADD COLUMN osm TEXT NOT NULL DEFAULT '';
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
    # Off while a table is made again, or dropping the old one would take what refers to it; it can't change later.
    conn.execute("PRAGMA foreign_keys = OFF")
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
    conn.execute("PRAGMA foreign_keys = ON")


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
