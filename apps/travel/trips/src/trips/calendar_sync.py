"""The trips the user turned this on for, in their calendar: the flights, the hotel stays and the itinerary, through the
calendar plugin's tools (server.yaml's `changes:`; lo9i's docs/plugin-calls.md). background.py compares every minute
what should be there with what was put (the `events` table), so whatever changed or went is changed or taken out there,
all of them when it's turned off or the trip is removed. Only events it made are ever touched."""

import hashlib
import json
import re
import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from . import airports, checkin, db, service
from .online import OnlineError, call, keep, known
from .words import Words

PROBLEM = "calendar:problem"
# What the plugin says of an event the user deleted there, or whose calendar it no longer has.
_GONE = re.compile(r"no event with that id|isn't an id from these calendars|has no such calendar", re.IGNORECASE)

# One at a time: the page syncs when the user presses its button, whatever background.py is at.
_syncing = threading.Lock()

Call = Callable[[str, str, dict[str, Any]], dict[str, Any]]


def turn(conn: sqlite3.Connection, trip_id: str, on: bool) -> None:
    service.get_trip(conn, trip_id)
    with conn:
        conn.execute("UPDATE trips SET calendar = ? WHERE id = ?", (int(on), trip_id))
    keep(conn, PROBLEM, None)


def problem(conn: sqlite3.Connection) -> str | None:
    return known(conn, PROBLEM)


def there(conn: sqlite3.Connection, trip: dict) -> dict[str, int]:
    """How many of the trip's `flights`, `hotels` and `activities` are in the calendar now."""
    kinds = {f"bookings/{b['id']}": {"flight": "flights", "hotel": "hotels"}.get(b["type"]) for b in trip["bookings"]}
    kinds |= {f"itinerary/{i['id']}": "activities" for i in trip["itinerary"]}
    out = {"flights": 0, "hotels": 0, "activities": 0}
    for key in _put(conn, trip["id"]):
        if kind := kinds.get(key):
            out[kind] += 1
    return out


def switch(conn: sqlite3.Connection, trip_id: str, on: bool, calling: Call | None = None) -> int:
    """Turn it on or off and do it now, for the page: how many events were added, or taken out. `problem` has why when
    the calendar couldn't be changed."""
    before = _put(conn, trip_id)
    turn(conn, trip_id, on)
    sync(calling or call)
    after = _put(conn, trip_id)
    return len(after - before if on else before - after)


def _put(conn: sqlite3.Connection, trip_id: str) -> set[str]:
    return {r["key"] for r in conn.execute("SELECT key FROM events WHERE trip_id = ?", (trip_id,))}


def sync(calling: Call = call) -> bool:
    """False when the calendar couldn't be changed; the rest is tried again later."""
    with _syncing:
        return _sync(calling)


def _sync(calling: Call) -> bool:
    conn = db.connect()
    try:
        t = Words(db.setting(conn, "language"))
        wanted = {
            (r["id"], key): event
            for r in conn.execute("SELECT id FROM trips WHERE calendar = 1").fetchall()
            for key, event in events(t, service.get_trip(conn, r["id"])).items()
        }
        put = {(r["trip_id"], r["key"]): r for r in conn.execute("SELECT * FROM events").fetchall()}
        try:
            for key, row in put.items():
                if key not in wanted:
                    _delete(calling, row["event_id"])
                    with conn:
                        conn.execute("DELETE FROM events WHERE trip_id = ? AND key = ?", key)
            for key, event in wanted.items():
                same = hashlib.sha256(json.dumps(event, sort_keys=True).encode()).hexdigest()
                if key not in put or put[key]["content"] != same:
                    id = _write(calling, put[key]["event_id"] if key in put else None, event)
                    with conn:
                        conn.execute("INSERT OR REPLACE INTO events VALUES (?, ?, ?, ?)", (*key, id, same))
        except OnlineError as e:
            keep(conn, PROBLEM, str(e)[:300])
            return False
        if problem(conn):
            keep(conn, PROBLEM, None)
        return True
    finally:
        conn.close()


def _write(calling: Call, id: str | None, event: dict) -> str:
    if id:
        try:
            calling("calendar", "update_event", {"id": id, **event})
            return id
        except OnlineError as e:
            if e.status or not _GONE.search(str(e)):
                raise
    made = calling("calendar", "create_event", event)
    found = made.get("structured") or json.loads(made["text"])
    return found.get("result", found)["id"]


def _delete(calling: Call, id: str) -> None:
    try:
        calling("calendar", "delete_event", {"id": id})
    except OnlineError as e:
        if e.status or not _GONE.search(str(e)):
            raise


def events(t: Words, trip: dict) -> dict[str, dict]:
    """What the calendar should have of the trip, as create_event takes it, by what it's of."""
    out = {}
    for b in trip["bookings"]:
        if not b["start_date"]:
            continue
        notes = [t("notice_code", code=b["confirmation_code"]) if b["confirmation_code"] else "", trip["name"]]
        event = {"all_day": True, "start": b["start_date"], "end": b["end_date"] or b["start_date"]}
        if b["type"] == "flight":
            airport = airports.find(b["from_airport"])
            event = {"title": f"✈️ {t.flight(b)}", "location": airport["name"] if airport else "", **_flight(b)}
        elif b["type"] == "hotel":
            event |= {"title": f"🏨 {b['provider']}", "location": b["address"]}
        else:
            continue
        out[f"bookings/{b['id']}"] = event | {"notes": "\n".join(n for n in notes if n)}
    for i in trip["itinerary"]:
        event = {"all_day": True, "start": i["date"], "end": i["date"]}
        if i["time"]:
            start = datetime.fromisoformat(f"{i['date']}T{i['time']}")
            event = {"all_day": False, "start": _said(start), "end": _said(start + timedelta(hours=1))}
            zone = _zone(trip, i["date"])
            event |= {"timezone": zone} if zone else {}
        notes = "\n".join(n for n in (i["notes"], trip["name"]) if n)
        out[f"itinerary/{i['id']}"] = event | {"title": i["title"], "location": i["place"], "notes": notes}
    return out


def _flight(b: dict) -> dict:
    """Its times, both on the departure's clock, as an event has one."""
    left = checkin.departure(b)
    if not left:
        return {"all_day": True, "start": b["start_date"], "end": b["start_date"]}
    lasts = timedelta(minutes=checkin.minutes_in_air(b) or 60)
    landed = (left.astimezone(UTC) + lasts).astimezone(left.tzinfo)
    zone = {"timezone": left.tzinfo.key} if isinstance(left.tzinfo, ZoneInfo) else {}
    return {"all_day": False, "start": _said(left), "end": _said(landed), **zone}


def _said(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M")


def _zone(trip: dict, day: str) -> str | None:
    there = [s["timezone"] for s in trip["stays"] if s["start_date"] and s["start_date"] <= day <= s["end_date"]]
    return there[-1] if there else None
