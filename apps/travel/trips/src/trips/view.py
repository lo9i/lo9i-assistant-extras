"""A trip with everything around it that isn't its own: what the map found, the weather, when to leave, how its flights
go, what its travelers need, its packing list. The page and the assistant's get_trip see the same; all of it from what's
kept (online.py), so it answers at once. `update` reads what's missing."""

import logging
import sqlite3
from collections.abc import Callable
from datetime import date, timedelta

from . import (
    airports,
    calendar_sync,
    entry,
    leave,
    packing,
    places,
    rates,
    service,
    share,
    status,
    stays,
    todos,
    weather,
)
from .online import OnlineError

log = logging.getLogger(__name__)

# How long before a trip what's read for it starts being kept fresh by itself; opening it reads it anyway.
AHEAD = timedelta(days=30)


def get(conn: sqlite3.Connection, id: str) -> tuple[dict, dict]:
    """The trip, and its map (places.trip_map)."""
    trip = service.get_trip(conn, id)
    found = places.trip_map(conn, trip)
    for b in trip["bookings"]:
        if b["type"] == "flight":
            planned = leave.plan(conn, trip, b) if b["checkin"]["state"] != "departed" else None
            b["leave"] = planned and planned | {"leave_at": planned["leave_at"].strftime("%Y-%m-%dT%H:%M")}
            b["status"] = status.seen(conn, b)
    there = calendar_sync.there(conn, trip)
    trip |= {
        "weather": weather.by_day(conn, trip, found),
        "entry": entry.notes(conn, trip),
        "packing": packing.of(conn, id),
        "in_calendar": there,
        "calendar_name": calendar_sync.picked_name(conn),
        # Turned off with events still there, they couldn't be taken out yet.
        "calendar_problem": calendar_sync.problem(conn) if trip["calendar"] or any(there.values()) else None,
        "share_link": share.link(share.token_of(conn, id)),
    }
    trip["todos"] = todos.of(conn, trip)
    if trip["phase"] == "past":
        trip["summary"] = summary(trip)
    return trip, found


def summary(trip: dict) -> dict:
    """What it was, once it's over: `nights`, `cities`, `countries`, `flights` and the `km` flown in them."""
    slept = [s for s in trip["stays"] if s["nights"]]
    ends = [
        (airports.find(b["from_airport"]), airports.find(b["to_airport"]))
        for b in trip["bookings"]
        if b["type"] == "flight"
    ]
    km = sum(places.km((a["lat"], a["lon"]), (b["lat"], b["lon"])) for a, b in ends if a and b)
    return {
        "nights": sum(s["nights"] for s in slept) or stays.nights_of(trip),
        "cities": list(dict.fromkeys(s["place"] for s in slept if s["kind"] == "place")),
        "countries": list(dict.fromkeys(s["country"] for s in slept if s["country"])),
        "flights": len(ends),
        "km": round(km),
    }


def update(conn: sqlite3.Connection, id: str, search: places.Search = places.ask) -> bool:
    """Read what the trip lacks or has old. Whether anything changed; one that can't be read doesn't stop the rest."""
    trip = service.get_trip(conn, id)
    changed = False
    jobs: list[Callable[[], bool]] = [lambda: rates.update(conn, service.days_to_price(conn, id))]
    if trip["phase"] != "past":
        found = places.trip_map(conn, trip)
        jobs += [
            lambda: weather.update(conn, trip, found),
            lambda: entry.update(conn, trip),
            lambda: leave.update(conn, trip, search),
        ]
    for job in jobs:
        try:
            changed |= job()
        except OnlineError as e:
            log.warning("Reading what goes with %s: %s", id, e)
    return changed


def update_coming(conn: sqlite3.Connection, today: date | None = None) -> None:
    """The trip going on and the ones to come soon, with their places on the map."""
    last = ((today or date.today()) + AHEAD).isoformat()
    for trip in service.list_trips(conn, today=today):
        if trip["phase"] in ("upcoming", "ongoing") and (trip["start_date"] or trip["end_date"]) <= last:
            try:
                places.trip_map(conn, service.get_trip(conn, trip["id"]), places.ask, places.MOST)
            except OnlineError as e:
                log.warning("Looking up the places of %s: %s", trip["id"], e)
            update(conn, trip["id"])
