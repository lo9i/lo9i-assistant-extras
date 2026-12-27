"""When a flight's web check-in opens: some time before departure, counted in real time from the departure airport's
own clock. It's the flight's own time when it has one, else its airline's, else DEFAULT_MINUTES. It's kept as minutes
before departure, not as a date, so it moves with the flight.

Without a departure airport, the flight's times are taken as this computer's."""

import sqlite3
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from . import airports

DEFAULT_MINUTES = 48 * 60
# The longest an airline opens it before a flight, generously.
MOST_MINUTES = 365 * 24 * 60


def at_airport(day: str, time: str, code: str | None) -> datetime:
    """A local date and time as the moment it is."""
    local = datetime.fromisoformat(f"{day}T{time}")
    airport = airports.find(code)
    return local.replace(tzinfo=ZoneInfo(airport["tz"])) if airport else local.astimezone()


def departure(flight: dict) -> datetime | None:
    if not (flight["start_date"] and flight["start_time"]):
        return None
    return at_airport(flight["start_date"], flight["start_time"], flight["from_airport"])


def minutes_in_air(flight: dict) -> int | None:
    """From one airport's clock to the other's; None when a time or an airport is missing."""
    left = departure(flight)
    if not (left and flight["end_date"] and flight["end_time"] and flight["from_airport"] and flight["to_airport"]):
        return None
    landed = at_airport(flight["end_date"], flight["end_time"], flight["to_airport"])
    minutes = round((landed.astimezone(UTC) - left.astimezone(UTC)).total_seconds() / 60)
    return minutes if minutes > 0 else None


def time_difference(flight: dict) -> int | None:
    """How many minutes the clock goes forward on arrival (back, below zero); None when an airport or the day is
    missing."""
    if not (flight["start_date"] and flight["from_airport"] and flight["to_airport"]):
        return None
    left = at_airport(flight["start_date"], flight["start_time"] or "12:00", flight["from_airport"])
    day = flight["end_date"] or flight["start_date"]
    landed = at_airport(day, flight["end_time"] or "12:00", flight["to_airport"])
    return round(((landed.utcoffset() or timedelta()) - (left.utcoffset() or timedelta())).total_seconds() / 60)


def minutes_before(left: datetime, opens: str) -> int:
    """How long before departure `opens` is, a local date and time at the departure airport."""
    moment = datetime.fromisoformat(opens).replace(tzinfo=left.tzinfo)
    return round((left.astimezone(UTC) - moment.astimezone(UTC)).total_seconds() / 60)


def before(left: datetime, minutes: int) -> datetime:
    """That long before departure in real time, on the same clock."""
    return (left.astimezone(UTC) - timedelta(minutes=minutes)).astimezone(left.tzinfo)


def opening(conn: sqlite3.Connection, flight: dict, airline: str) -> datetime | None:
    """`airline` is its name's slug."""
    left = departure(flight)
    if left is None:
        return None
    minutes = flight["checkin_minutes"]
    if minutes is None:
        row = conn.execute("SELECT checkin_minutes FROM airlines WHERE airline = ?", (airline,)).fetchone()
        minutes = row["checkin_minutes"] if row else DEFAULT_MINUTES
    return before(left, minutes)


def describe(conn: sqlite3.Connection, flight: dict, airline: str, now: datetime) -> dict:
    """`state`: unknown (no departure time yet), scheduled, open, checked_in or departed. `opens_at` is local to the
    departure airport."""
    left, opens = departure(flight), opening(conn, flight, airline)
    if left is None or opens is None:
        return {"state": "checked_in" if flight["checked_in"] else "unknown", "opens_at": None, "timezone": None}
    if now >= left:
        state = "departed"
    elif flight["checked_in"]:
        state = "checked_in"
    else:
        state = "open" if now >= opens else "scheduled"
    airport = airports.find(flight["from_airport"])
    return {
        "state": state,
        "opens_at": opens.strftime("%Y-%m-%dT%H:%M"),
        "timezone": airport["tz"] if airport else None,
        "hours_before": round((left.astimezone(UTC) - opens.astimezone(UTC)).total_seconds() / 3600, 2),
    }
