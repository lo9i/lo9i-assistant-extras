"""When to leave for the airport: a flight's departure less the time wanted there (longer for an international one) and
the drive, from home when the airport is home's, else from the hotel of the night before.

The drive comes from the maps plugin (its `route`, through lo9i), or the same open server it asks when it's off. It
knows no traffic, so TRAFFIC is added to it."""

import math
import os
import re
import sqlite3
from datetime import datetime, timedelta

from . import airports, checkin, places
from .online import OnlineError, call, known, read, refresh

OSRM = "https://routing.openstreetmap.de/routed-car/route/v1/driving"
DOMESTIC, INTERNATIONAL = 1.5, 2.5
TRAFFIC = 1.5
LASTS = timedelta(days=30)
# An airport this near home is one they leave home for.
HOME_KM = 150
_TIME = re.compile(r"about (?:(\d+) h )?(\d+) min")


def home() -> str:
    return os.environ.get("TRIPS_HOME", "").strip()


def minutes_there(flight: dict) -> int:
    """How long before departure they want to be at the airport: the flight's own, else the settings'."""
    if flight["airport_minutes"] is not None:
        return flight["airport_minutes"]
    out, to = airports.find(flight["from_airport"]), airports.find(flight["to_airport"])
    abroad = not out or not to or out["country"] != to["country"]
    name, usual = ("INTERNATIONAL", INTERNATIONAL) if abroad else ("DOMESTIC", DOMESTIC)
    try:
        hours = float(os.environ.get(f"TRIPS_AIRPORT_HOURS_{name}", "").replace(",", ".") or usual)
    except ValueError:
        hours = usual
    return round(60 * (hours if 0 <= hours <= 12 else usual))


def plan(conn: sqlite3.Connection, trip: dict, flight: dict) -> dict | None:
    """`leave_at` (a moment on the airport's clock), `origin` (home, or the hotel's name), the `drive` in minutes with
    traffic, and the `there` ones. None when the origin, the drive or the time isn't known."""
    left = checkin.departure(flight)
    airport = airports.find(flight["from_airport"])
    start = _origin(conn, trip, flight, airport) if left and airport else None
    if not (left and airport and start):
        return None
    drive = known(conn, _key(start[1], (airport["lat"], airport["lon"])))
    if drive is None:
        return None
    there, drive = minutes_there(flight), 5 * math.ceil(drive * TRAFFIC / 5)
    # Back in real time, as check-in's.
    leave = checkin.before(left, there + drive)
    return {"leave_at": leave, "origin": start[0], "drive": drive, "there": there}


def update(conn: sqlite3.Connection, trip: dict, search: places.Search = places.ask) -> bool:
    """Read the drives not known yet. Raises OnlineError."""
    changed = False
    if home():
        places.locate(conn, home(), search)
    for flight in trip["bookings"]:
        airport = airports.find(flight["from_airport"]) if flight["type"] == "flight" else None
        start = _origin(conn, trip, flight, airport) if airport and flight["start_date"] else None
        if airport and start:
            end = (airport["lat"], airport["lon"])
            changed |= refresh(conn, _key(start[1], end), LASTS, lambda a=start[1], b=end: _drive(a, b))
    return changed


def _origin(
    conn: sqlite3.Connection, trip: dict, flight: dict, airport: dict
) -> tuple[str | None, places.Point] | None:
    """Its name (None for home) and where it is."""
    spot = places.kept(conn, home()) if home() else None
    if spot and places.km(spot, (airport["lat"], airport["lon"])) <= HOME_KM:
        return None, spot
    day = flight["start_date"]
    found = {p["key"]: (p["lat"], p["lon"]) for p in places.trip_map(conn, trip)["points"]}
    for b in reversed(trip["bookings"]):
        at = found.get(f"bookings/{b['id']}")
        if b["type"] == "hotel" and at and b["start_date"] and b["start_date"] <= day <= (b["end_date"] or day):
            return (b["provider"], at) if places.km(at, (airport["lat"], airport["lon"])) <= HOME_KM else None
    return None


def _key(start: places.Point, end: places.Point) -> str:
    return "drive:" + ";".join(f"{lat:.4f},{lon:.4f}" for lat, lon in (start, end))


def _drive(start: places.Point, end: places.Point) -> int:
    """In minutes, without traffic."""
    origin, destination = (f"{lat:.5f},{lon:.5f}" for lat, lon in (start, end))
    try:
        found = _TIME.search(call("maps", "route", {"origin": origin, "destination": destination})["text"])
        if found:
            return 60 * int(found[1] or 0) + int(found[2])
    except OnlineError:
        pass
    answer = read(f"{OSRM}/{start[1]},{start[0]};{end[1]},{end[0]}", {"overview": "false"}).json()
    if answer.get("code") != "Ok":
        raise OnlineError(f"no route: {answer.get('code')}")
    return round(answer["routes"][0]["duration"] / 60)


def reminder_at(planned: dict) -> datetime:
    """Told a while before leaving, to get ready."""
    return planned["leave_at"] - NOTICE


NOTICE = timedelta(minutes=30)
