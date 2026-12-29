"""A trip with everything around it that isn't its own: what the map found, the weather, when to leave, how its flights
go, what its travelers need, its packing list. The page and the assistant's get_trip see the same; all of it from what's
kept (online.py), so it answers at once. `update` reads what's missing."""

import logging
import sqlite3
from collections.abc import Callable
from datetime import date, timedelta

from . import (
    about,
    airports,
    calendar_sync,
    db,
    entry,
    leave,
    packing,
    places,
    rates,
    service,
    share,
    sights,
    status,
    stays,
    todos,
    weather,
)
from .online import OnlineError
from .words import Words, language

log = logging.getLogger(__name__)

# How long before a trip what's read for it starts being kept fresh by itself; opening it reads it anyway.
AHEAD = timedelta(days=30)
# What a day of the calendar is marked with, in this order.
MARKS = ("flight", "ride", "checkin", "hotel", "plan")
# A check-in that opens longer before the trip than this isn't worth its months.
CHECKIN_AHEAD = timedelta(days=45)


def get(conn: sqlite3.Connection, id: str, lang: str | None = None) -> tuple[dict, dict]:
    """The trip, and its map (places.trip_map). `lang`: what's told about its places; the page's last, without it."""
    lang = lang or language(db.setting(conn, "language"))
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
        "about": {
            key: told
            for p in found["points"]
            if (told := about.of(conn, p, lang))
            for key in (p["key"], p.get("also"))
            if key
        },
        "towns": [{k: t[k] for k in ("key", "name")} for t in about.towns(conn, found["points"])],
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


def calendar(trip: dict, days: list[dict], today: date | None = None) -> list[dict]:
    """The months the trip is in, each with its `days` from Monday on, for the page's calendar and the PDF's. `days`: the
    trip day by day (app.py's _timeline). Each has its `entries`, with the `mark` each is shown by: flight, ride, checkin
    (when a flight's opens), hotel (a night in one) or plan. A month's first and last weeks have their neighbors' days
    (`out`), but those of a month that's there too. A check-in that opens before all of them brings its month."""
    today = today or date.today()
    known = {d["date"]: d for d in days}
    on: dict[str, list[dict]] = {d["date"]: [_dated(e) for e in d["entries"]] for d in days}

    def add(day: str, mark: str | None, event: str, b: dict, time: str | None = None) -> None:
        on.setdefault(day, []).append({"mark": mark, "event": event, "kind": b["type"], "time": time, "title": Words.flight(b),
                                       "detail": "", "key": f"bookings/{b['id']}"})  # fmt: skip

    opens = []
    for b in trip["bookings"]:
        start, end = b["start_date"], b["end_date"]
        if b["type"] == "hotel" and start and end:
            for n in range((date.fromisoformat(end) - date.fromisoformat(start)).days):
                day = (date.fromisoformat(start) + timedelta(days=n)).isoformat()
                if n:
                    add(day, "hotel", "night", b)
        elif b["type"] in ("flight", *service.BY_LAND) and start and end and end != start:
            add(end, "flight" if b["type"] == "flight" else "ride", "arrival", b, b["end_time"])
        if b["type"] == "flight" and b["checkin"]["state"] != "departed" and b["checkin"]["opens_at"]:
            day, _, time = b["checkin"]["opens_at"].partition("T")
            add(day, "checkin", "opens", b, time)
            opens.append(day)
    first = min(filter(None, (trip["start_date"], *known)), default=None)
    if first is None:
        return []
    last = max(filter(None, (trip["end_date"], *known)))
    months = _months(first, last)
    # Seen already when it's in the first week.
    before = [day for day in opens if day < _monday(date.fromisoformat(f"{first[:7]}-01")).isoformat()]
    if before and date.fromisoformat(first) - date.fromisoformat(min(before)) <= CHECKIN_AHEAD:
        months = _months(min(before), last)

    def cell(day: date, month: str) -> dict | None:
        iso = day.isoformat()
        if iso[:7] != month and iso[:7] in months:
            return None
        # What has no time goes first, but a hotel's, as in the itinerary: one gets there after the rest.
        late = {"check_in": "~", "night": "~~"}
        entries = sorted(on.get(iso, []), key=lambda e: e["time"] or late.get(e["event"], ""))
        of = known.get(iso, {})
        return {
            "date": iso, "day": day.day, "out": iso[:7] != month, "today": day == today, "number": of.get("number"),
            "trip": first <= iso <= last, "color": of.get("color"), "entries": entries,
            "marks": [m for m in MARKS if any(e["mark"] == m for e in entries)],
        }  # fmt: skip

    out = []
    for month in months:
        start = date.fromisoformat(f"{month}-01")
        end = (start + timedelta(days=31)).replace(day=1) - timedelta(days=1)
        monday = _monday(start)
        weeks = ((end - monday).days // 7) + 1
        out.append({"month": month, "days": [cell(monday + timedelta(days=n), month) for n in range(7 * weeks)]})
    return out


def _dated(entry: dict) -> dict:
    """An entry of the itinerary as the calendar has it: without its notes."""
    kind, event = entry["kind"], entry["event"]
    mark = {"place": "plan", "activity": "plan", "check_in": "hotel", "check_out": None}.get(event, "ride")
    return {
        "mark": "flight" if kind == "flight" else mark,
        "event": event,
        "kind": kind,
        "time": entry["time"],
        "title": entry["title"],
        "detail": entry["detail"] or "",
        "key": f"{entry['part']}/{entry['id']}",
    }


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _months(first: str, last: str) -> list[str]:
    start, end = (int(d[:4]) * 12 + int(d[5:7]) - 1 for d in (first, last))
    return [f"{n // 12:04d}-{n % 12 + 1:02d}" for n in range(start, end + 1)]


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


def update(conn: sqlite3.Connection, id: str, search: places.Search = places.ask, lang: str | None = None) -> bool:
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
            lambda: about.update(conn, found["points"], lang or language(db.setting(conn, "language"))),
        ]
    for job in jobs:
        try:
            changed |= job()
        except OnlineError as e:
            log.warning("Reading what goes with %s: %s", id, e)
    return changed


def prepare(conn: sqlite3.Connection, id: str, lang: str | None = None) -> None:
    """What to visit in the trip's towns (sights.py), read before it's opened."""
    lang = lang or language(db.setting(conn, "language"))
    trip = service.get_trip(conn, id)
    if trip["phase"] == "past":
        return
    for town in about.towns(conn, places.trip_map(conn, trip)["points"]):
        try:
            sights.update(conn, town, lang, again=False)
        except OnlineError as e:
            log.warning("Reading what to visit in %s: %s", town["name"], e)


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
            prepare(conn, trip["id"])
