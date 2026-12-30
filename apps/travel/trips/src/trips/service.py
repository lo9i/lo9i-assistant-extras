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
from datetime import UTC, date, datetime, timedelta
from typing import Any

from . import airports, baggage, checkin, places, rates, stays
from .places import ACTIVITIES, BY_LAND

STATUSES = ("idea", "planned", "booked", "done")
# What takes them from one place to another; the rest is where they sleep and what they go to.
RIDES = ("flight", *BY_LAND, "rental")
BOOKING_TYPES = (*RIDES, "hotel", *ACTIVITIES)
# A budget's; what's spent can be in any of rates.CURRENCIES.
BUDGETS = ("ARS", "USD")
SPOT_KINDS = ("food", "sight", "tour", "shop", "other")
TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
# Many countries want a passport that lasts this long after the trip.
DOCUMENT_MARGIN = timedelta(days=183)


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


def _airport(value: Any, field: str) -> str | None:
    text = _text(value)
    if not text:
        return None
    if airports.find(text):
        return text.upper()
    near = [f"{a['code']} ({a['city']})" for a in airports.search(text)]
    raise ValidationError(
        f"{field} must be an airport's IATA code like EZE, got {text!r}; like it: {near}", "bad_airport"
    )


def _country(value: Any) -> str:
    code = _text(value).upper()
    if code and code not in airports.countries():
        raise ValidationError(f"nationality must be a two-letter country code like AR, got {value!r}")
    return code


def _checkin_minutes(row: dict) -> int | None:
    """The flight's own check-in time: `checkin_opens_at`, a local date and time, when it's being changed (None for the
    airline's), else what it had."""
    if "checkin_opens_at" not in row:
        return row.get("checkin_minutes")
    text = _text(row["checkin_opens_at"]).replace(" ", "T")
    if not text:
        return None
    try:
        datetime.strptime(text, "%Y-%m-%dT%H:%M")
    except ValueError:
        raise ValidationError(f"checkin_opens_at must be like 2027-03-14T09:30, got {text!r}", "bad_time") from None
    left = checkin.departure(row)
    if left is None:
        raise ValidationError("checkin_opens_at needs the flight's start_date and start_time", "time_alone")
    return _before(checkin.minutes_before(left, text))


def _airport_minutes(row: dict) -> int | None:
    """How long before departure they want to be at the airport: `airport_hours` when it's being changed (None for the
    settings'), else what it had."""
    if "airport_hours" not in row:
        return row.get("airport_minutes")
    hours = _amount(row["airport_hours"], "airport_hours")
    if hours is not None and hours > 12:
        raise ValidationError("airport_hours must be 12 at most", "bad_amount")
    return None if hours is None else round(60 * hours)


def _before(minutes: int) -> int:
    if not 0 < minutes <= checkin.MOST_MINUTES:
        raise ValidationError("check-in must open before departure, a year before at most", "checkin_after")
    return minutes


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
        **{k: v for k, v in _exactly(row).items() if k != "wikidata"},
    }


def _clean_booking(row: dict) -> dict:
    kind = _choice(row["type"], BOOKING_TYPES, "type")
    start, end = _date(row["start_date"], "start_date"), _date(row["end_date"], "end_date")
    # A flight's times are local to each end: one east over the date line lands the day before it left.
    if kind != "flight":
        _in_order(start, end)
    start_time, end_time = _time(row["start_time"], "start_time"), _time(row["end_time"], "end_time")
    if (start_time and not start) or (end_time and not end):
        raise ValidationError(
            "a time needs its date: give start_date with start_time, end_date with end_time", "time_alone"
        )
    cost = _amount(row["cost"], "cost")
    # Only a flight has these: one changed to something else loses them.
    flight = {"flight_number": "", "from_airport": None, "to_airport": None, "checkin_minutes": None, "checked_in": 0,
              "airport_minutes": None}  # fmt: skip
    if kind == "flight":
        flight = {
            "flight_number": _text(row.get("flight_number")),
            "from_airport": _airport(row.get("from_airport"), "from_airport"),
            "to_airport": _airport(row.get("to_airport"), "to_airport"),
            "checked_in": int(bool(row.get("checked_in"))),
            "airport_minutes": _airport_minutes(row),
            "fare": _text(row.get("fare")),
        }
        times = {"start_date": start, "start_time": start_time, "from_airport": flight["from_airport"]}
        flight["checkin_minutes"] = _checkin_minutes(row | times)
    return flight | {
        "type": kind,
        "provider": _required(row["provider"], "provider"),
        "confirmation_code": _text(row["confirmation_code"]),
        "start_date": start,
        "start_time": start_time,
        "end_date": end,
        "end_time": end_time,
        "cost": cost,
        "currency": None if cost is None else _choice(row["currency"], rates.CURRENCIES, "currency"),
        "priced_on": _priced_on(row, None) if cost is not None else None,
        # One by land has its two ends instead.
        "address": "" if kind in BY_LAND else _text(row.get("address")),
        "from_place": _text(row.get("from_place")) if kind in BY_LAND else "",
        "to_place": _text(row.get("to_place")) if kind in BY_LAND else "",
        "notes": _text(row["notes"]),
    }


def _priced_on(row: dict, day: str | None) -> str:
    """The day whose rate an amount is converted at: its own, or, without one or with one to come, the day it was
    written (kept while the amount is the same: `update_part` leaves it out of a row it changed)."""
    today = date.today().isoformat()
    return min(day, today) if day else row.get("priced_on") or today


def _clean_expense(row: dict) -> dict:
    amount = _amount(row["amount"], "amount")
    if amount is None:
        raise ValidationError("amount is required", "required")
    return {
        "description": _required(row["description"], "description"),
        "date": _date(row["date"], "date"),
        "amount": amount,
        "currency": _choice(row["currency"], rates.CURRENCIES, "currency"),
        "priced_on": _priced_on(row, _date(row["date"], "date")),
    }


def _clean_spot(row: dict) -> dict:
    return {
        "name": _required(row["name"], "name"),
        "kind": _choice(row.get("kind") or "other", SPOT_KINDS, "kind"),
        "address": _text(row.get("address")),
        "notes": _text(row.get("notes")),
        **_exactly(row),
    }


def _exactly(row: dict) -> dict:
    """Its `lat` and `lon`, both or none, and which place that is in OpenStreetMap (`osm`) and Wikidata."""
    lat, lon = row.get("lat"), row.get("lon")
    if lat in (None, "") or lon in (None, ""):
        return {"lat": None, "lon": None, "osm": "", "wikidata": ""}
    try:
        lat, lon = float(lat), float(lon)
    except ValueError:
        raise ValidationError(f"not a place on the map: {lat}, {lon}") from None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValidationError(f"not a place on the map: {lat}, {lon}")
    osm, item = _text(row.get("osm")), _text(row.get("wikidata"))
    return {
        "lat": lat,
        "lon": lon,
        "osm": osm if re.fullmatch(r"[NWR]\d+", osm) else "",
        "wikidata": item if re.fullmatch(r"Q\d+", item) else "",
    }


# What belongs to a trip, by its table: how its fields are checked, the order it's listed in and its name in errors.
_PARTS: dict[str, tuple[Callable[[dict], dict], str, str]] = {
    "itinerary": (_clean_item, "date, time, id", "itinerary item"),
    "bookings": (_clean_booking, "start_date IS NULL, start_date, start_time, id", "booking"),
    "expenses": (_clean_expense, "date IS NULL, date, id", "expense"),
    "spots": (_clean_spot, "kind, name, id", "saved place"),
}
PARTS = tuple(_PARTS)


# --- Trips ---


def list_trips(conn: sqlite3.Connection, status: str | None = None, today: date | None = None) -> list[dict]:
    """Every trip with its budget: the current and coming ones first, the soonest on top, then those without dates,
    then the past ones, the latest first."""
    if status is not None:
        _choice(status, STATUSES, "status")
    ahead, undated, past = [], [], []
    for row in conn.execute("SELECT * FROM trips ORDER BY start_date, name"):
        trip = _trip(conn, row, today)
        if status and trip["status"] != status:
            continue
        {"past": past, "undated": undated}.get(trip["phase"], ahead).append(trip)
    ahead.sort(key=lambda t: t["start_date"] or t["end_date"])
    past.sort(key=lambda t: t["start_date"] or t["end_date"] or "", reverse=True)
    return ahead + undated + past


def get_trip(conn: sqlite3.Connection, id: str) -> dict:
    """One trip with its budget, itinerary, bookings, expenses, its travelers' documents and its `stays`: the nights in
    each place and its time difference (stays.py)."""
    trip = _trip(conn, _trip_row(conn, id))
    trip |= {part: list_parts(conn, part, id) for part in PARTS} | {"documents": _documents(conn, trip)}
    return trip | {"stays": stays.of(trip, places.trip_map(conn, trip))}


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


def _trip(conn: sqlite3.Connection, row: sqlite3.Row, today: date | None = None) -> dict:
    trip = {k: row[k] for k in row.keys() if k not in ("budget_ars", "budget_usd", "created_at", "share")}
    flights = conn.execute("SELECT * FROM bookings WHERE trip_id = ? AND type = 'flight'", (row["id"],))
    return (
        trip
        | {"travelers": json.loads(row["travelers"]), "calendar": bool(row["calendar"])}
        | _money(conn, row)
        | _phase(row, today or date.today())
        | {"checkins_open": sum(_seen(conn, dict(f))["checkin"]["state"] == "open" for f in flights)}
    )


def _phase(row: sqlite3.Row, today: date) -> dict:
    """`phase`: undated, upcoming, ongoing or past (a trip that's done is). `days`: until it starts for an upcoming
    one; for an ongoing one, which of its days today is."""
    start, end = row["start_date"] or row["end_date"], row["end_date"] or row["start_date"]
    if row["status"] == "done" or (end and end < today.isoformat()):
        return {"phase": "past", "days": None}
    if not start:
        return {"phase": "undated", "days": None}
    days = (date.fromisoformat(start) - today).days
    return {"phase": "upcoming", "days": days} if days > 0 else {"phase": "ongoing", "days": 1 - days}


def _amounts(conn: sqlite3.Connection, trip_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT 'bookings' AS part, currency, cost AS amount, priced_on FROM bookings WHERE trip_id = :id AND cost IS NOT NULL
           UNION ALL SELECT 'expenses', currency, amount, priced_on FROM expenses WHERE trip_id = :id""",
        {"id": trip_id},
    ).fetchall()


def _into(row: sqlite3.Row, currency: str) -> str:
    """The currency an amount counts in: its own when the trip has a budget in it, else the budget's (dollars, when it
    has both). Without any budget, pesos and dollars are their own and the rest counts in dollars."""
    budgets = [c for c in BUDGETS if row[f"budget_{c.lower()}"] is not None] or list(BUDGETS)
    return currency if currency in budgets else "USD" if "USD" in budgets else budgets[0]


def _money(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    """`budget`, by currency, those with a budget or something spent: the budget (None without one), what was spent
    (`of_it`: the bookings' costs and the extra expenses, those in another currency converted at their day's rate) and
    what's left, below zero when it's over. `unconverted`: the amounts left out, by currency, while their rate isn't known."""
    parts = {str(c): {"bookings": 0.0, "expenses": 0.0} for c in BUDGETS}
    unconverted = dict[str, float]()
    for a in _amounts(conn, row["id"]):
        into, amount = _into(row, a["currency"]), a["amount"]
        if into != a["currency"]:
            found = rates.convert(conn, amount, a["currency"], into, a["priced_on"])
            if not found:
                unconverted[a["currency"]] = round(unconverted.get(a["currency"], 0) + amount, 2)
                continue
            amount = found["amount"]
        parts[into][a["part"]] = round(parts[into][a["part"]] + amount, 2)
    out = {}
    for currency in BUDGETS:
        budget = row[f"budget_{currency.lower()}"]
        spent = round(sum(parts[currency].values()), 2)
        if budget is not None or spent:
            left = None if budget is None else round(budget - spent, 2)
            out[currency] = {"budget": budget, "spent": spent, "of_it": parts[currency], "left": left}
    return {"budget": out, "unconverted": unconverted}


def _converted(conn: sqlite3.Connection, part: dict) -> dict:
    """An amount's `converted`, in the budget's currency; None when it's in it already, or its rate isn't known."""
    amount, found = part["cost"] if "cost" in part else part["amount"], None
    if amount is not None:
        into = _into(_trip_row(conn, part["trip_id"]), part["currency"])
        if into != part["currency"]:
            found = rates.convert(conn, amount, part["currency"], into, part["priced_on"])
    return {k: v for k, v in part.items() if k != "priced_on"} | {"converted": found}


# --- What belongs to a trip ---


def list_parts(conn: sqlite3.Connection, part: str, trip_id: str) -> list[dict]:
    order = _PARTS[part][1]
    rows = conn.execute(f"SELECT * FROM {part} WHERE trip_id = ? ORDER BY {order}", (trip_id,)).fetchall()
    return [_shown(conn, part, dict(r)) for r in rows]


def _shown(conn: sqlite3.Connection, part: str, row: dict) -> dict:
    if part in ("bookings", "expenses"):
        row = _converted(conn, row)
    return _seen(conn, row) if part == "bookings" else row


def _seen(conn: sqlite3.Connection, booking: dict, now: datetime | None = None) -> dict:
    """A booking as it's shown: a flight with its check-in (checkin.py) and its time in the air, any other without
    a flight's fields; and only one by land with where it goes from and to."""
    if booking["type"] not in BY_LAND:
        booking = {k: v for k, v in booking.items() if k not in ("from_place", "to_place")}
    if booking["type"] != "flight":
        flight_only = (
            "flight_number",
            "from_airport",
            "to_airport",
            "checkin_minutes",
            "checked_in",
            "airport_minutes",
            "fare",
        )
        return {k: v for k, v in booking.items() if k not in flight_only}
    told = conn.execute(
        "SELECT 1 FROM reminders WHERE booking_id = ? AND kind = 'checkin' AND event = ?",
        (booking["id"], departure_key(booking)),
    ).fetchone()
    state = checkin.describe(conn, booking, slugify(booking["provider"]), now or datetime.now(UTC))
    shown = {k: v for k, v in booking.items() if k != "checkin_minutes"} | {"checked_in": bool(booking["checked_in"])}
    return shown | {
        "checkin": state | {"reminder_sent": bool(told)},
        "minutes_in_air": checkin.minutes_in_air(booking),
        "time_difference_minutes": checkin.time_difference(booking),
        "baggage": baggage.of(conn, baggage.key_of(slugify(booking["provider"])), booking["fare"]),
    }


def departure_key(flight: dict) -> str:
    """The departure a check-in reminder is about: a flight that moves is another one."""
    left = checkin.departure(flight)
    return left.astimezone(UTC).isoformat() if left else ""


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
    ).fetchall()
    return [_shown(conn, "bookings", dict(r)) for r in rows]


def add_part(conn: sqlite3.Connection, part: str, trip_id: str, **fields: Any) -> dict:
    _trip_row(conn, trip_id)
    values = _PARTS[part][0](fields)
    with conn:
        id = _insert(conn, part, {"trip_id": trip_id, **values})
    return get_part(conn, part, id)


def get_part(conn: sqlite3.Connection, part: str, id: int, trip_id: str | None = None) -> dict:
    """One by its id; with `trip_id`, only when it's that trip's."""
    return _shown(conn, part, _part_row(conn, part, id, trip_id))


def _part_row(conn: sqlite3.Connection, part: str, id: int, trip_id: str | None = None) -> dict:
    row = conn.execute(f"SELECT * FROM {part} WHERE id = ?", (id,)).fetchone()
    if row is None or (trip_id is not None and row["trip_id"] != trip_id):
        raise NotFound(f"no {_PARTS[part][2]} {id}; get_trip lists each trip's")
    return dict(row)


def plan_spot(conn: sqlite3.Connection, id: int, day: str, trip_id: str | None = None) -> dict:
    """Put a saved place on a day: an itinerary item with its name and address, which is then its own."""
    spot = _part_row(conn, "spots", id, trip_id)
    place = spot["address"] or spot["name"]
    return add_part(
        conn, "itinerary", spot["trip_id"], title=spot["name"], date=day, time=None, place=place, notes=spot["notes"]
    )


def days_to_price(conn: sqlite3.Connection, trip_id: str) -> set[str]:
    """The days whose rates the trip's amounts need."""
    row = _trip_row(conn, trip_id)
    return {a["priced_on"] for a in _amounts(conn, trip_id) if _into(row, a["currency"]) != a["currency"]}


def update_part(conn: sqlite3.Connection, part: str, id: int, **changes: Any) -> dict:
    row = _part_row(conn, part, id)
    changed = {**row, **changes}
    # Where it was is the place's it had.
    if part == "itinerary" and "lat" not in changes and _text(changed["place"]) != row["place"]:
        changed["lat"] = None
    if any(changed.get(k) != row.get(k) for k in ("cost", "amount", "currency")):
        changed["priced_on"] = None
    values = _PARTS[part][0](changed)
    # A flight that moved has its check-in to do again.
    if part == "bookings" and "checked_in" not in changes and departure_key(values) != departure_key(row):
        values["checked_in"] = 0
    with conn:
        _write(conn, part, id, values)
    return get_part(conn, part, id)


def remove_part(conn: sqlite3.Connection, part: str, id: int) -> None:
    _part_row(conn, part, id)
    with conn:
        conn.execute(f"DELETE FROM {part} WHERE id = ?", (id,))


# --- Airlines and travelers ---


def set_airline_checkin(conn: sqlite3.Connection, airline: str, minutes: int | None) -> None:
    """How long before departure an airline opens check-in, for its flights without a time of their own; None for the
    usual one (checkin.DEFAULT_MINUTES)."""
    key = _required(slugify(airline), "airline")
    with conn:
        conn.execute("DELETE FROM airlines WHERE airline = ?", (key,))
        if minutes is not None:
            conn.execute("INSERT INTO airlines VALUES (?, ?)", (key, _before(minutes)))


def set_airline_baggage(
    conn: sqlite3.Connection,
    airline: str,
    source: str,
    bags: dict[str, dict | None],
    fares: list[dict],
    notes: str = "",
    checked_on: str | None = None,
) -> dict | None:
    """What an airline lets on board, for all its flights (baggage.py)."""
    key = baggage.key_of(_required(slugify(airline), "airline"))
    try:
        day = _date(checked_on, "checked_on") or date.today().isoformat()
        baggage.save(conn, key, source, bags, fares, notes, day)
    except ValueError as e:
        raise e if isinstance(e, ValidationError) else ValidationError(str(e)) from None
    return baggage.of(conn, key, "")


def use_for_airline(conn: sqlite3.Connection, id: int) -> None:
    """Make a flight's own check-in time its airline's."""
    row = _part_row(conn, "bookings", id)
    if row["checkin_minutes"] is not None:
        set_airline_checkin(conn, row["provider"], row["checkin_minutes"])
        with conn:
            conn.execute("UPDATE bookings SET checkin_minutes = NULL WHERE id = ?", (id,))


def set_document(
    conn: sqlite3.Connection,
    traveler: str,
    document: str,
    expires: str | None = None,
    notes: str = "",
    nationality: str = "",
) -> dict:
    """A traveler's document for all their trips, by their name as the trips have it. It replaces the one they had."""
    values = (
        _required(traveler, "traveler"),
        _required(document, "document"),
        _date(expires, "expires"),
        _text(notes),
        _country(nationality),
    )
    with conn:
        conn.execute("INSERT OR REPLACE INTO documents VALUES (?, ?, ?, ?, ?)", (_person(traveler), *values[1:]))
    return dict(zip(("traveler", "document", "expires", "notes", "nationality"), values, strict=True))


def remove_document(conn: sqlite3.Connection, traveler: str) -> None:
    with conn:
        if not conn.execute("DELETE FROM documents WHERE traveler = ?", (_person(traveler),)).rowcount:
            raise NotFound(f"no document of {traveler!r}")


def _person(name: str) -> str:
    return slugify(name) or name.strip().lower()


def _documents(conn: sqlite3.Connection, trip: dict) -> list[dict]:
    """Each traveler of the trip with their document, None without one. `problem`: "expired" when it expires before
    the trip ends, "soon" within DOCUMENT_MARGIN after."""
    end = date.fromisoformat(trip["end_date"] or trip["start_date"] or date.today().isoformat())
    out = []
    for name in trip["travelers"]:
        row = conn.execute("SELECT * FROM documents WHERE traveler = ?", (_person(name),)).fetchone()
        found = dict(row) if row else {"document": None, "expires": None, "notes": "", "nationality": ""}
        problem = None
        if found["expires"]:
            expires = date.fromisoformat(found["expires"])
            problem = "expired" if expires < end else "soon" if expires < end + DOCUMENT_MARGIN else None
        out.append(found | {"traveler": name, "problem": problem})
    return out


# Tables and columns come from this module, never from a caller.


def _insert(conn: sqlite3.Connection, table: str, values: dict) -> int:
    names, marks = ", ".join(values), ", ".join(f":{k}" for k in values)
    return conn.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", values).lastrowid or 0


def _write(conn: sqlite3.Connection, table: str, id: str | int, values: dict) -> None:
    sets = ", ".join(f"{k} = :{k}" for k in values)
    conn.execute(f"UPDATE {table} SET {sets} WHERE id = :_id", {**values, "_id": id})
