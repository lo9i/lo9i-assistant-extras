"""Trips and what belongs to one: its itinerary, bookings and extra expenses.

Every rule lives here, so the MCP server and the web page behave the same. Errors name the valid choices, so a
caller that guessed wrong can fix it without a second lookup.

A change is given as the fields to change; the row it would leave is checked whole, so rules across fields (an end
after its start, a cost with its currency) hold however it's changed. None clears a field that can be empty.
"""

import json
import math
import re
import sqlite3
import unicodedata
from collections.abc import Callable
from datetime import date
from typing import Any

STATUSES = ("idea", "planned", "booked", "done")
BOOKING_TYPES = ("flight", "hotel", "rental", "other")
CURRENCIES = ("ARS", "USD")
TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


class TripsError(Exception):
    pass


class ValidationError(TripsError):
    """`key` names the mistakes a person makes in a form, for the page to say in its language (web/texts.py)."""

    def __init__(self, message: str, key: str = "") -> None:
        super().__init__(message)
        self.key = key


class NotFound(TripsError):
    pass


# --- Input checks ---


def slugify(s: str) -> str:
    """Lowercase ASCII slug, e.g. "Semana en Córdoba" -> "semana-en-cordoba"."""
    ascii_ = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return "-".join(p for p in re.split(r"[^a-z0-9]+", ascii_.lower()) if p)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _required(value: Any, field: str) -> str:
    text = _text(value)
    if not text:
        raise ValidationError(f"{field} is required", "required")
    return text


def _choice(value: Any, choices: tuple[str, ...], field: str) -> str:
    if value not in choices:
        raise ValidationError(f"{field} must be one of {list(choices)}, got {value!r}")
    return value


def _amount(value: Any, field: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value < 0:
        raise ValidationError(f"{field} must be a non-negative number, got {value!r}", "bad_amount")
    return round(float(value), 2)


def _date(value: Any, field: str) -> str | None:
    """Only YYYY-MM-DD: fromisoformat also takes 20261008 and week dates (2026-W41-3)."""
    text = _text(value)
    if not text:
        return None
    try:
        valid = date.fromisoformat(text).isoformat() == text
    except ValueError:
        valid = False
    if not valid:
        raise ValidationError(f"{field} must be a date like 2027-03-14, got {text!r}", "bad_date")
    return text


def _time(value: Any, field: str) -> str | None:
    text = _text(value)
    if text and not TIME.fullmatch(text):
        raise ValidationError(f"{field} must be a 24-hour time like 09:30, got {text!r}", "bad_time")
    return text or None


def _in_order(start: str | None, end: str | None) -> None:
    if start and end and end < start:
        raise ValidationError(f"end_date {end} is before start_date {start}", "end_before_start")


def _clean_trip(row: dict) -> dict:
    travelers = row["travelers"] or []
    if isinstance(travelers, str) or not all(isinstance(t, str) for t in travelers):
        raise ValidationError("travelers must be a list of names")
    start, end = _date(row["start_date"], "start_date"), _date(row["end_date"], "end_date")
    _in_order(start, end)
    return {
        "name": _required(row["name"], "name"),
        "destination": _text(row["destination"]),
        "start_date": start,
        "end_date": end,
        "travelers": json.dumps([t.strip() for t in travelers if t.strip()], ensure_ascii=False),
        "status": _choice(row["status"], STATUSES, "status"),
        "notes": _text(row["notes"]),
        "budget_ars": _amount(row["budget_ars"], "budget_ars"),
        "budget_usd": _amount(row["budget_usd"], "budget_usd"),
    }


def _clean_item(row: dict) -> dict:
    return {
        "title": _required(row["title"], "title"),
        "date": _required(_date(row["date"], "date"), "date"),
        "time": _time(row["time"], "time"),
        "place": _text(row["place"]),
        "notes": _text(row["notes"]),
    }


def _clean_booking(row: dict) -> dict:
    kind = _choice(row["type"], BOOKING_TYPES, "type")
    start, end = _date(row["start_date"], "start_date"), _date(row["end_date"], "end_date")
    # A flight's times are local to each end: one east over the date line lands the day before it left.
    if kind != "flight":
        _in_order(start, end)
    start_time, end_time = _time(row["start_time"], "start_time"), _time(row["end_time"], "end_time")
    if (start_time and not start) or (end_time and not end):
        raise ValidationError("a time needs its date: give start_date with start_time, end_date with end_time", "time_alone")
    cost = _amount(row["cost"], "cost")
    return {
        "type": kind,
        "provider": _required(row["provider"], "provider"),
        "confirmation_code": _text(row["confirmation_code"]),
        "start_date": start,
        "start_time": start_time,
        "end_date": end,
        "end_time": end_time,
        "cost": cost,
        "currency": None if cost is None else _choice(row["currency"], CURRENCIES, "currency"),
        "notes": _text(row["notes"]),
    }


def _clean_expense(row: dict) -> dict:
    amount = _amount(row["amount"], "amount")
    if amount is None:
        raise ValidationError("amount is required", "required")
    return {
        "description": _required(row["description"], "description"),
        "date": _date(row["date"], "date"),
        "amount": amount,
        "currency": _choice(row["currency"], CURRENCIES, "currency"),
    }


# What belongs to a trip, by its table: how its fields are checked, the order it's listed in and its name in errors.
_PARTS: dict[str, tuple[Callable[[dict], dict], str, str]] = {
    "itinerary": (_clean_item, "date, time, id", "itinerary item"),
    "bookings": (_clean_booking, "start_date IS NULL, start_date, start_time, id", "booking"),
    "expenses": (_clean_expense, "date IS NULL, date, id", "expense"),
}
PARTS = tuple(_PARTS)


# --- Trips ---


def list_trips(conn: sqlite3.Connection, status: str | None = None, today: date | None = None) -> list[dict]:
    """Every trip with its budget: the current and coming ones first, the soonest on top, then those without dates,
    then the past ones, the latest first."""
    if status is not None:
        _choice(status, STATUSES, "status")
    now = (today or date.today()).isoformat()
    ahead, undated, past = [], [], []
    for row in conn.execute("SELECT * FROM trips ORDER BY start_date, name"):
        trip = _trip(conn, row)
        if status and trip["status"] != status:
            continue
        last = trip["end_date"] or trip["start_date"]
        if trip["status"] == "done" or (last and last < now):
            past.append(trip)
        else:
            (ahead if last else undated).append(trip)
    ahead.sort(key=lambda t: t["start_date"] or t["end_date"])
    past.sort(key=lambda t: t["start_date"] or t["end_date"] or "", reverse=True)
    return ahead + undated + past


def get_trip(conn: sqlite3.Connection, id: str) -> dict:
    """One trip with its budget, itinerary, bookings and expenses."""
    row = _trip_row(conn, id)
    return _trip(conn, row) | {part: list_parts(conn, part, id) for part in PARTS}


def add_trip(conn: sqlite3.Connection, **fields: Any) -> dict:
    empty = dict.fromkeys(("destination", "start_date", "end_date", "travelers", "notes", "budget_ars", "budget_usd"))
    values = _clean_trip({**empty, "status": "idea", **fields})
    base = slugify(values["name"]) or "trip"
    taken = {r["id"] for r in conn.execute("SELECT id FROM trips")}
    id, n = base, 2
    while id in taken:
        id, n = f"{base}-{n}", n + 1
    with conn:
        _insert(conn, "trips", {"id": id, **values})
    return get_trip(conn, id)


def update_trip(conn: sqlite3.Connection, id: str, **changes: Any) -> dict:
    row = dict(_trip_row(conn, id))
    row["travelers"] = json.loads(row["travelers"])
    with conn:
        _write(conn, "trips", id, _clean_trip({**row, **changes}))
    return get_trip(conn, id)


def remove_trip(conn: sqlite3.Connection, id: str) -> None:
    """Delete a trip with its itinerary, bookings and expenses."""
    _trip_row(conn, id)
    with conn:
        conn.execute("DELETE FROM trips WHERE id = ?", (id,))


def _trip_row(conn: sqlite3.Connection, id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM trips WHERE id = ?", (id,)).fetchone()
    if row is None:
        ids = [r["id"] for r in conn.execute("SELECT id FROM trips ORDER BY id")]
        raise NotFound(f"no trip {id!r}, trips: {ids}")
    return row


def _trip(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    trip = {k: row[k] for k in row.keys() if k not in ("budget_ars", "budget_usd", "created_at")}
    return trip | {"travelers": json.loads(row["travelers"]), "budget": _budget(conn, row)}


def _budget(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, dict]:
    """By currency, those with a budget or something spent: the budget (None without one), what was spent (the
    bookings' costs and the extra expenses) and what's left of the budget, below zero when it's over."""
    spent = dict.fromkeys(CURRENCIES, 0.0)
    amounts = conn.execute(
        """SELECT currency, cost AS amount FROM bookings WHERE trip_id = :id AND cost IS NOT NULL
           UNION ALL SELECT currency, amount FROM expenses WHERE trip_id = :id""",
        {"id": row["id"]},
    )
    for currency, amount in amounts:
        spent[currency] = round(spent[currency] + amount, 2)
    out = {}
    for currency in CURRENCIES:
        budget = row[f"budget_{currency.lower()}"]
        if budget is not None or spent[currency]:
            left = None if budget is None else round(budget - spent[currency], 2)
            out[currency] = {"budget": budget, "spent": spent[currency], "left": left}
    return out


# --- What belongs to a trip ---


def list_parts(conn: sqlite3.Connection, part: str, trip_id: str) -> list[dict]:
    order = _PARTS[part][1]
    return [dict(r) for r in conn.execute(f"SELECT * FROM {part} WHERE trip_id = ? ORDER BY {order}", (trip_id,))]


def list_bookings(
    conn: sqlite3.Connection, trip_id: str | None = None, type: str | None = None, from_date: str | None = None
) -> list[dict]:
    """Bookings of every trip, or of one, by date, each with its trip's name. `from_date` leaves out those that ended
    before it, and keeps those without dates."""
    if trip_id is not None:
        _trip_row(conn, trip_id)
    if type is not None:
        _choice(type, BOOKING_TYPES, "type")
    rows = conn.execute(
        """SELECT b.*, t.name AS trip_name FROM bookings b JOIN trips t ON t.id = b.trip_id
           WHERE (:trip IS NULL OR b.trip_id = :trip) AND (:type IS NULL OR b.type = :type)
             AND (:day IS NULL OR COALESCE(b.end_date, b.start_date, :day) >= :day)
           ORDER BY b.start_date IS NULL, b.start_date, b.start_time, b.id""",
        {"trip": trip_id, "type": type, "day": _date(from_date, "from_date")},
    )
    return [dict(r) for r in rows]


def add_part(conn: sqlite3.Connection, part: str, trip_id: str, **fields: Any) -> dict:
    _trip_row(conn, trip_id)
    values = _PARTS[part][0](fields)
    with conn:
        id = _insert(conn, part, {"trip_id": trip_id, **values})
    return get_part(conn, part, id)


def get_part(conn: sqlite3.Connection, part: str, id: int, trip_id: str | None = None) -> dict:
    """One by its id; with `trip_id`, only when it's that trip's."""
    row = conn.execute(f"SELECT * FROM {part} WHERE id = ?", (id,)).fetchone()
    if row is None or (trip_id is not None and row["trip_id"] != trip_id):
        raise NotFound(f"no {_PARTS[part][2]} {id}; get_trip lists each trip's")
    return dict(row)


def update_part(conn: sqlite3.Connection, part: str, id: int, **changes: Any) -> dict:
    values = _PARTS[part][0]({**get_part(conn, part, id), **changes})
    with conn:
        _write(conn, part, id, values)
    return get_part(conn, part, id)


def remove_part(conn: sqlite3.Connection, part: str, id: int) -> None:
    get_part(conn, part, id)
    with conn:
        conn.execute(f"DELETE FROM {part} WHERE id = ?", (id,))


# Tables and columns come from this module, never from a caller.


def _insert(conn: sqlite3.Connection, table: str, values: dict) -> int:
    names, marks = ", ".join(values), ", ".join(f":{k}" for k in values)
    return conn.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", values).lastrowid or 0


def _write(conn: sqlite3.Connection, table: str, id: str | int, values: dict) -> None:
    sets = ", ".join(f"{k} = :{k}" for k in values)
    conn.execute(f"UPDATE {table} SET {sets} WHERE id = :_id", {**values, "_id": id})
