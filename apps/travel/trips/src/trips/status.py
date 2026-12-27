"""How the flights go: a delay, a cancellation, a gate or a terminal, watched from the day before to landing and told on
the user's chat when it changes. From AeroDataBox (aerodatabox.com) through RapidAPI, whose free plan needs a key of
the user's (TRIPS_FLIGHT_KEY) and allows about 200 looks a month: a flight takes some 30, more of them near departure.
No free service without a key says a flight's delay and gate."""

import json
import os
import re
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from . import checkin, db, service
from .online import OnlineError, keep, known, read
from .words import Words

HOST = "aerodatabox.p.rapidapi.com"
# With its airline's code, which is what the service knows it by.
NUMBER = re.compile(r"([A-Z][A-Z0-9]|[A-Z0-9][A-Z])\s*(\d{1,4}[A-Z]?)")
FROM = timedelta(hours=24)
# Looked at every so often: until this long before departure, then until it leaves, then in the air.
CLOSE = timedelta(hours=6)
EVERY_FAR, EVERY_CLOSE, EVERY_AIR = timedelta(hours=3), timedelta(minutes=20), timedelta(minutes=45)
# Without its arrival, and how long after it's due a flight still says how it goes.
LONGEST, AFTER = timedelta(hours=16), timedelta(hours=3)
# Less than this isn't a delay worth telling.
LATE = 10
OVER = ("Arrived", "Canceled")
_PROBLEM = "flights:problem"

Ask = Callable[[str, str], list[dict]]


def key() -> str:
    return os.environ.get("TRIPS_FLIGHT_KEY", "").strip()


def number(flight: dict) -> str | None:
    """Its number as the service takes it, IB102; None without its airline's code."""
    found = NUMBER.fullmatch(flight["flight_number"].strip().upper().replace("-", " "))
    return f"{found[1]}{found[2]}" if found else None


def ask(number: str, day: str) -> list[dict]:
    headers = {"X-RapidAPI-Key": key(), "X-RapidAPI-Host": HOST}
    answer = read(f"https://{HOST}/flights/number/{number}/{day}", {"dateLocalRole": "Departure"}, headers)
    return answer.json() if answer.content else []


def seen(conn: sqlite3.Connection, flight: dict) -> dict | None:
    """What's known of it now, for the flight as it's booked: one that moved is another."""
    row = conn.execute("SELECT event, state FROM flight_status WHERE booking_id = ?", (flight["id"],)).fetchone()
    return json.loads(row["state"]) if row and row["event"] == service.departure_key(flight) else None


def problem(conn: sqlite3.Connection) -> str | None:
    """Why flights can't be watched: `no_key`, `bad_key` or `used_up` (the month's looks); None when they can."""
    return known(conn, _PROBLEM) if key() else "no_key"


def watch(sender: Callable[[str], bool], asking: Ask = ask, now: datetime | None = None) -> bool:
    """Look at the flights whose turn it is, and tell what changed. False when something couldn't be read or told."""
    if not key():
        return True
    now, fine = now or datetime.now(UTC), True
    conn = db.connect()
    try:
        since = (now - timedelta(days=2)).date().isoformat()
        rows = conn.execute(
            """SELECT b.*, t.name AS trip_name FROM bookings b JOIN trips t ON t.id = b.trip_id
               WHERE b.type = 'flight' AND b.start_date >= ?""",
            (since,),
        ).fetchall()
        for flight in map(dict, rows):
            if _due(conn, flight, now):
                try:
                    _look(conn, flight, asking, now)
                except OnlineError:
                    fine = False
            fine &= _tell(conn, flight, sender)
        return fine
    finally:
        conn.close()


def _due(conn: sqlite3.Connection, flight: dict, now: datetime) -> bool:
    left = checkin.departure(flight)
    if not left or not number(flight) or now < left - FROM:
        return False
    row = conn.execute("SELECT * FROM flight_status WHERE booking_id = ?", (flight["id"],)).fetchone()
    if not row or row["event"] != service.departure_key(flight):
        return now < _landing(flight, left) + AFTER
    state = json.loads(row["state"])
    late = timedelta(minutes=max(0, state.get("delay") or 0))
    if state.get("status") in OVER or now > _landing(flight, left) + late + AFTER:
        return False
    every = EVERY_FAR if now < left - CLOSE else EVERY_CLOSE if now < left + late else EVERY_AIR
    return now - datetime.fromisoformat(row["checked_at"]) >= every


def _landing(flight: dict, left: datetime) -> datetime:
    minutes = checkin.minutes_in_air(flight)
    return left + (timedelta(minutes=minutes) if minutes else LONGEST)


def _look(conn: sqlite3.Connection, flight: dict, asking: Ask, now: datetime) -> None:
    try:
        found = asking(number(flight) or "", flight["start_date"])
    except OnlineError as e:
        keep(conn, _PROBLEM, {401: "bad_key", 403: "bad_key", 429: "used_up"}.get(e.status or 0))
        raise
    keep(conn, _PROBLEM, None)
    # A number may fly several legs that day.
    legs = [f for f in found if (f["departure"]["airport"].get("iata") or "") == (flight["from_airport"] or "")]
    leg = (legs or (found if not flight["from_airport"] else []) or [None])[0]
    event, state = service.departure_key(flight), _state(leg, flight) if leg else {}
    with conn:
        old = conn.execute("SELECT event FROM flight_status WHERE booking_id = ?", (flight["id"],)).fetchone()
        if not old or old["event"] != event:
            conn.execute("DELETE FROM flight_status WHERE booking_id = ?", (flight["id"],))
        conn.execute(
            """INSERT INTO flight_status (booking_id, event, state, checked_at)
               SELECT id, ?, ?, ? FROM bookings WHERE id = ?
               ON CONFLICT (booking_id) DO UPDATE SET state = excluded.state, checked_at = excluded.checked_at""",
            (event, json.dumps(state), now.isoformat(), flight["id"]),
        )


def _state(leg: dict, flight: dict) -> dict:
    """`delay` in minutes against the booking's time, `departs` and `arrives` local, the terminal and gate it leaves
    from and the ones it gets to."""
    out, back = leg["departure"], leg["arrival"]
    departs, arrives = _local(out), _local(back)
    delay = None
    if departs and flight["start_time"]:
        booked = datetime.fromisoformat(f"{flight['start_date']}T{flight['start_time']}")
        delay = round((datetime.fromisoformat(departs) - booked).total_seconds() / 60)
    return {
        "status": leg.get("status") or "Unknown", "departs": departs, "arrives": arrives, "delay": delay,
        "terminal": out.get("terminal"), "gate": out.get("gate"),
        "to_terminal": back.get("terminal"), "belt": back.get("baggageBelt"),
    }  # fmt: skip


def _local(end: dict) -> str | None:
    """2027-01-06T20:25, of "2027-01-06 20:25-03:00"."""
    said = end.get("revisedTime") or end.get("scheduledTime") or {}
    return said["local"][:16].replace(" ", "T") if said.get("local") else None


def _tell(conn: sqlite3.Connection, flight: dict, sender: Callable[[str], bool]) -> bool:
    row = conn.execute("SELECT * FROM flight_status WHERE booking_id = ?", (flight["id"],)).fetchone()
    if not row or row["event"] != service.departure_key(flight):
        return True
    state, told = json.loads(row["state"]), json.loads(row["told"] or "{}")
    if state == told:
        return True
    changes = news(state, told)
    if changes and not sender(Words(db.setting(conn, "language")).flight_notice(flight, state, changes)):
        return False
    # A little later than was told isn't news, but it adds up: it stays compared with what was told.
    kept = state if changes or not told else state | {"delay": told.get("delay"), "departs": told.get("departs")}
    with conn:
        conn.execute("UPDATE flight_status SET told = ? WHERE booking_id = ?", (json.dumps(kept), flight["id"]))
    return True


def news(state: dict, told: dict) -> list[str]:
    """What changed that's worth telling: canceled, diverted, delay, gate, terminal."""
    if not state:
        return []
    out = [s.lower() for s in ("Canceled", "Diverted") if state["status"] == s != told.get("status")]
    if out == ["canceled"]:
        return out
    if state["delay"] is not None and abs(state["delay"] - (told.get("delay") or 0)) >= LATE:
        # Once it has left, when it did isn't news.
        out += ["delay"] if state["status"] not in ("Departed", "EnRoute", "Approaching", "Arrived") else []
    if state["gate"] and state["gate"] != told.get("gate"):
        out.append("gate")
    if state["terminal"] and told.get("terminal") and state["terminal"] != told["terminal"]:
        out.append("terminal")
    return out
