"""Web UI over the service layer. lo9i starts it (see server.yaml) and shows it in its web app:

    TRIPS_DB=/path/trips.db trips-web --socket /path/web.sock

It listens only on a Unix socket that only lo9i's daemon reaches, so it has no login: the daemon lets only the
user's paired devices through. The daemon serves it under a path (/trips/) and says which in X-Forwarded-Prefix;
pages link relative to it (<base> in base.html).

One page: the trips as cards when there are several, and the picked one under them: what it lacks, its map, itinerary, bookings, budget and travelers.
Everything is added and changed in a popup (#panel in trips.html): saving draws the page again, and a form that fails
comes back in the popup with its error and the values typed.

What comes from elsewhere (the weather, the rates, the drive to the airport) is shown as it was last read, and the page
asks for what's missing once it's drawn (`fresh`).

This process also does what the plugin does on its own (background.py) and serves the trips shared (share.py), since
lo9i keeps it running while the plugin is on.
"""

import argparse
import asyncio
import contextlib
import hashlib
import json
import os
import re
import socket
import sqlite3
from collections.abc import AsyncIterator, Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import (
    about,
    airports,
    background,
    calendar_sync,
    db,
    entry,
    mail,
    packing,
    pdf,
    places,
    rates,
    service,
    share,
    sights,
    status,
    suggestions,
    todos,
    view,
    webpage,
)
from ..online import OnlineError
from ..service import NotFound, TripsError, ValidationError
from ..words import Words, language

HERE = Path(__file__).parent
# What the daemon may send as X-Forwarded-Prefix: path segments, like /trips.
PREFIX = re.compile(r"^(/[A-Za-z0-9_-]+)*$")
# The page's language, on the requests it makes itself (base.html): lo9i lets no page set a cookie.
LANGUAGE_HEADER = "X-Trips-Language"
THOUSANDS = re.compile(r"[1-9]\d{0,2}([.,])\d{3}(\1\d{3})*")
DECIMAL = re.compile(r"\d+([.,]\d{1,2})?")

Part = Literal["bookings", "itinerary", "expenses", "spots"]
# The map's keys (places.trip_map) that are a part with its form.
PARTS_ON_MAP = ("bookings/", "itinerary/", "spots/")
# What the page shows of what's saved (_stamp).
STAMPED = (
    "trips", "bookings", "itinerary", "expenses", "spots", "packing", "packing_templates", "documents", "dismissed",
    "airlines", "baggage", "events",
)  # fmt: skip
# Up to this many days, the itinerary shows those with nothing planned too.
EVERY_DAY = 21
# How many colors the days have (app.css's on-day-0 and on); a longer trip starts over.
DAY_COLORS = 9


def asset_url(name: str) -> str:
    """A static file's URL with a hash of its content, so a browser fetches it again after a deploy changes it
    instead of using its cached copy."""
    digest = hashlib.sha256((HERE / "static" / name).read_bytes()).hexdigest()[:10]
    return f"static/{name}?v={digest}"


templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals |= {
    "asset": asset_url,
    "STATUSES": service.STATUSES,
    "RIDES": service.RIDES,
    "BY_LAND": service.BY_LAND,
    "ACTIVITIES": service.ACTIVITIES,
    "BOOKINGS": ("hotel", *service.ACTIVITIES),
    "CURRENCIES": rates.CURRENCIES,
    "BUDGETS": service.BUDGETS,
    "SPOT_KINDS": service.SPOT_KINDS,
    "COUNTRIES": airports.countries(),
    "ENTRY_SOURCE": entry.SOURCE_PAGE,
    "ENTRY_CONFIRM": entry.CONFIRM,
}


@contextlib.contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


# --- Form parsing ---


def parse_amount(text: str) -> float | None:
    """An amount written either way, whatever the language: 1.234,50 and 1,234.50, 1234.5 and 1234,5. A single
    separator before exactly three digits is a thousands one (1.500 is 1500). None when empty."""
    text = text.replace(" ", "")
    if not text:
        return None
    if THOUSANDS.fullmatch(text):
        return float(re.sub(r"[.,]", "", text))
    # With decimals after thousands, the last separator is the decimal one, and differs from the others.
    for cut in (3, 2):
        whole, decimals = text[:-cut], text[-cut:]
        grouped = THOUSANDS.fullmatch(whole)
        if grouped and re.fullmatch(r"[.,]\d+", decimals) and decimals[0] != grouped[1]:
            return float(f"{re.sub(r'[.,]', '', whole)}.{decimals[1:]}")
    if DECIMAL.fullmatch(text):
        return float(text.replace(",", "."))
    raise ValidationError(f"not an amount: {text!r}", "bad_amount")


def _typed(part: str, form: dict[str, str]) -> dict[str, Any]:
    """A part's fields from its form, each empty one as None."""
    values: dict[str, Any] = {k: v.strip() or None for k, v in form.items()}
    amount = {"bookings": "cost", "expenses": "amount"}.get(part)
    values |= {amount: parse_amount(form.get(amount, ""))} if amount else {}
    return values | ({"airport_hours": parse_amount(form.get("airport_hours", ""))} if part == "bookings" else {})


async def _form(request: Request, fields: tuple[str, ...]) -> dict[str, str]:
    """Only the fields the form has: nothing else reaches the service."""
    form = await request.form()
    return {k: str(form.get(k) or "") for k in fields}


TRIP_FIELDS = ("name", "destination", "start_date", "end_date", "travelers", "status", "notes")
BUDGET_FIELDS = ("budget_ars", "budget_usd")
DOCUMENT_FIELDS = ("traveler", "document", "expires", "nationality", "notes")
PART_FIELDS = {
    "bookings": (
        "type", "provider", "flight_number", "from_airport", "to_airport", "from_place", "to_place", "address", "confirmation_code",
        "start_date", "start_time", "end_date", "end_time", "checkin_opens_at", "airport_hours", "fare", "cost", "currency",
        "notes",
    ),
    "itinerary": ("title", "date", "time", "place", "lat", "lon", "osm", "notes"),
    "expenses": ("description", "date", "amount", "currency"),
    "spots": ("name", "kind", "address", "lat", "lon", "osm", "wikidata", "notes"),
}  # fmt: skip


def _trip_values(form: dict[str, str]) -> dict[str, Any]:
    return form | {"travelers": form["travelers"].split(",")}


# --- Rendering ---


def _words(request: Request) -> Words:
    """In the app's language, which comes in the page's first address (?lang=es); without it, the last one it had."""
    asked = request.query_params.get("lang") or request.headers.get(LANGUAGE_HEADER)
    if asked:
        return Words(asked)
    with _db() as conn:
        return Words(db.setting(conn, "language"))


def _error(t: Words, e: TripsError) -> str:
    """What's wrong with a form, in the page's language when it's a mistake a person makes in one."""
    key = e.key if isinstance(e, ValidationError) else ""
    return t(f"error_{key}") if key else str(e)


def _timeline(trip: dict) -> list[dict]:
    """The trip day by day: its itinerary, with where the bookings start and end among it. Each entry says what it is
    (`event`, and its `kind`, whose icon it has), and opens what it comes from."""
    entries = [
        {"date": i["date"], "time": i["time"], "event": "place", "kind": "place", "title": i["title"],
         "detail": i["place"] if i["place"] != i["title"] else "",
         "notes": i["notes"], "part": "itinerary", "id": i["id"]}
        for i in trip["itinerary"]
    ]  # fmt: skip
    events = dict.fromkeys(("flight", *service.BY_LAND), ("departure", None))
    events |= dict.fromkeys(service.ACTIVITIES, ("activity", None))
    events |= {"hotel": ("check_in", "check_out"), "rental": ("pick_up", "return")}
    for b in trip["bookings"]:
        starts, ends = events[b["type"]]
        base = {
            "kind": b["type"],
            "title": Words.flight(b),
            "detail": b["address"],
            "notes": "",
            "part": "bookings",
            "id": b["id"],
        }
        if b["start_date"]:
            entries.append(
                base
                | {"date": b["start_date"], "time": b["start_time"], "event": starts}
                | ({"ride": b} if starts == "departure" else {})
            )
        if ends and b["end_date"]:
            entries.append(base | {"date": b["end_date"], "time": b["end_time"], "event": ends})
    days: dict[str, list[dict]] = {}
    # A hotel without a time comes after the flight that gets there.
    for e in sorted(entries, key=lambda e: (e["date"], e["time"] or ("~" if e["event"] == "check_in" else ""))):
        days.setdefault(e["date"], []).append(e)
    first = date.fromisoformat(trip["start_date"]) if trip["start_date"] else None
    if first and trip["end_date"]:
        last = (date.fromisoformat(trip["end_date"]) - first).days
        for n in range(last + 1) if last < EVERY_DAY else ():
            days.setdefault((first + timedelta(days=n)).isoformat(), [])
    today = date.today().isoformat()
    return [
        {
            "date": day,
            "number": (date.fromisoformat(day) - first).days + 1 if first and day >= trip["start_date"] else None,
            "today": day == today,
            "entries": found,
            "color": n % DAY_COLORS,
        }
        for n, (day, found) in enumerate(sorted(days.items()))
    ]


def _stay_weather(t: Words, trip: dict, stay: dict) -> str:
    """The weather while they're in a place, in a line."""
    days = [
        w for day, w in trip["weather"].items()
        if stay["start_date"] and w["place"] == stay["place"] and stay["start_date"] <= day <= stay["end_date"]
    ]  # fmt: skip
    return t.forecast(days)


def _map(t: Words, trip: dict, found: dict) -> dict:
    """The trip's map with what each point and route says when it's picked (`lines`), and the form it opens; and its
    `days`, with the color of each, which a planned place says by its `day`."""
    day_of = {f"itinerary/{i['id']}": i["date"] for i in trip["itinerary"]}
    day_of |= {f"bookings/{b['id']}": b["start_date"] for b in trip["bookings"] if b["type"] in service.ACTIVITIES}
    # A flight's line has its day too, for the calendar to show it.
    day_of |= {f"bookings/{b['id']}": b["start_date"] for b in trip["bookings"] if b["type"] == "flight"}
    days = [{"date": d["date"], "label": t.moment(d["date"]), "color": d["color"]} for d in _timeline(trip)]
    lines: dict[str, list[str]] = {}
    for s in trip["stays"]:
        nights = f"{t.count('nights', s['nights'])} · {t.days(s['start_date'], s['end_date'])}" if s["nights"] else ""
        # A place gone back to has more than one.
        said = lines.setdefault(s["key"] or "", [])
        about = (nights, t.difference(s["difference_minutes"], s["compared_to"]), _stay_weather(t, trip, s))
        said += [line for line in about if line not in said]
    for b in trip["bookings"]:
        nights = t.count("nights", t.nights(b)) if b["type"] == "hotel" and t.nights(b) else ""
        kind = t(f"type_{b['type']}") if b["type"] in service.ACTIVITIES else ""
        said = [" · ".join(p for p in (kind, t.when(b), nights) if p)]
        if b["type"] == "flight":
            said += [t.duration(b["minutes_in_air"]) if b["minutes_in_air"] else ""]
            said += [t.difference(b["time_difference_minutes"], b["from_airport"])]
            said += [(t.flight_state(b["status"]) or {}).get("says", ""), t.door(b["status"])]
        lines[f"bookings/{b['id']}"] = [*said, b["confirmation_code"]]
    for i in trip["itinerary"]:
        day = trip["weather"].get(i["date"])
        lines[f"itinerary/{i['id']}"] = [
            t.moment(f"{i['date']}T{i['time'] or ''}"), t.forecast([day]) if day else "", i["notes"],
        ]  # fmt: skip
    for s in trip["spots"]:
        lines[f"spots/{s['id']}"] = [t(f"spot_{s['kind']}"), s["notes"]]

    def told(item: dict) -> dict:
        key = item["key"]
        edit = f"trips/{trip['id']}/{key}" if key.startswith(PARTS_ON_MAP) else ""
        shown = {k: v for k, v in item.items() if k not in ("source", "wikidata")}
        return shown | {
            "lines": [line for line in lines.get(key, []) if line],
            "edit": edit,
            "day": day_of.get(key),
            "about": _told(t, trip["about"][key]) if key in trip["about"] else None,
        }

    return found | {"days": days} | {kind: [told(i) for i in found[kind]] for kind in ("points", "routes")}


def _told(t: Words, told: dict) -> dict:
    """What a place is (about.py), in words."""
    return told | {"what": told["description"] or t.osm_type(told["type"]), "hours": t.hours(told["hours"])}


def _watching(conn: sqlite3.Connection, trip: dict) -> str | None:
    """Why the trip's flights to come aren't watched (status.py): `number` when all it takes is theirs."""
    coming = [b for b in trip["bookings"] if b["type"] == "flight" and b["checkin"]["state"] != "departed"]
    if not coming or trip["phase"] == "past":
        return None
    return status.problem(conn) or (None if all(status.number(b) for b in coming) else "number")


def _stamp(conn: sqlite3.Connection) -> str:
    """Another one whenever something the user or the assistant saved changes, for the page to draw itself again
    (ask.js). What's read outside isn't in it, but how the flights go is."""
    digest = hashlib.sha256()
    for table in STAMPED:
        digest.update(repr([tuple(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]).encode())
    digest.update(repr([tuple(r) for r in conn.execute("SELECT booking_id, state FROM flight_status")]).encode())
    return digest.hexdigest()[:16]


def ask_context_text(trip: dict) -> str:
    """The trip picked, for the assistant: enough to know which it is; its tools have the rest."""
    lines = [f"The trip picked on the Trips page: {trip['name']} (id: {trip['id']})."]
    if trip["destination"]:
        lines.append(f"Destination: {trip['destination']}.")
    if trip["start_date"] or trip["end_date"]:
        lines.append(f"Dates: {trip['start_date'] or '?'} to {trip['end_date'] or '?'}.")
    if trip["travelers"]:
        lines.append(f"Travelers: {', '.join(trip['travelers'])}.")
    for b in trip["bookings"]:
        route = f" {b['from_airport'] or '?'} to {b['to_airport'] or '?'}" if b["type"] == "flight" else ""
        when = " ".join(filter(None, (b["start_date"], b["start_time"])))
        lines.append(f"Booking {b['id']}: {b['type']}, {b['provider']}{route}{', ' + when if when else ''}.")
    return "\n".join(lines)


def _page(request: Request, conn: sqlite3.Connection, trip_id: str | None) -> HTMLResponse:
    # Kept for the reminders, which nobody asks for.
    if asked := request.query_params.get("lang"):
        db.set_setting(conn, "language", language(asked))
    trips = service.list_trips(conn)
    if trip_id is None and trips:
        trip_id = trips[0]["id"]
    ctx: dict[str, Any] = {"t": _words(request), "trips": trips, "trip": None, "stamp": _stamp(conn)}
    if trip_id:
        t = ctx["t"]
        trip, found = view.get(conn, trip_id, t.lang)
        days = _timeline(trip)
        ctx |= {
            "trip": trip,
            "days": days,
            "calendar": view.calendar(trip, days),
            "day_colors": {d["date"]: d["color"] for d in days},
            "map": _map(t, trip, found),
            "stay_weather": [_stay_weather(t, trip, s) for s in trip["stays"]],
            "watching": _watching(conn, trip),
            "planned": {(i["title"], i["place"]): i["date"] for i in trip["itinerary"]},
            "about": {key: _told(t, told) for key, told in trip["about"].items()},
            "shared": bool(trip["share_link"]),
            "templates": packing.templates(conn),
        }
    return templates.TemplateResponse(request, "trips.html", ctx)


def _saved(
    request: Request, conn: sqlite3.Connection, trip_id: str | None, done: str, n: int | None = None, **says: str
) -> HTMLResponse:
    """The page after a change, and a message it shows at the bottom of the screen, with how many (`n`) when it
    counts; the popup closes (base.html)."""
    t = _words(request)
    response = _page(request, conn, trip_id)
    response.headers["HX-Trigger"] = json.dumps(
        {"trips:told": t(done, **says) if n is None else t.count(done, n, **says)}
    )
    return response


def _panel(request: Request, template: str, v: dict, error: TripsError | None = None, **ctx: Any) -> HTMLResponse:
    """A form in the popup, its fields filled with `v`; one that failed goes there instead of over the page."""
    t = _words(request)
    ctx |= {"t": t, "v": v, "error": _error(t, error) if error else ""}
    response = templates.TemplateResponse(request, template, ctx)
    if error:
        response.headers["HX-Retarget"] = "#panel"
        response.headers["HX-Reswap"] = "innerHTML"
        response.headers["HX-Reselect"] = "#form"
    return response


# --- Routes ---


def _trip_routes(app: FastAPI) -> None:
    @app.get("/", response_class=HTMLResponse)
    def home(request: Request) -> HTMLResponse:
        """The trips and the current or next one."""
        with _db() as conn:
            return _page(request, conn, None)

    @app.get("/airports")
    def find_airports(q: str = "") -> JSONResponse:
        return JSONResponse(airports.search(q))

    @app.get("/changes")
    def changes() -> JSONResponse:
        """Whether what the page shows is still what's saved, and the trips there are (ask.js)."""
        with _db() as conn:
            return JSONResponse({"stamp": _stamp(conn), "trips": [t["id"] for t in service.list_trips(conn)]})

    @app.get("/trips/{id}/ask-context", response_class=PlainTextResponse)
    def ask_context(id: str) -> str:
        """Sent with a question from lo9i's Ask card (ask.js, lo9i's docs/ask-card.md)."""
        with _db() as conn:
            return ask_context_text(service.get_trip(conn, id))

    @app.get("/new", response_class=HTMLResponse)
    def new(request: Request) -> HTMLResponse:
        return _panel(request, "_trip_form.html", {}, trip=None)

    @app.post("/new", response_class=HTMLResponse)
    async def add(request: Request) -> HTMLResponse:
        form = await _form(request, TRIP_FIELDS)
        with _db() as conn:
            try:
                added = service.add_trip(conn, **_trip_values(form))
            except ValidationError as e:
                return _panel(request, "_trip_form.html", form, e, trip=None)
            response = _saved(request, conn, added["id"], "added")
        response.headers["HX-Push-Url"] = f"trips/{added['id']}"
        return response

    @app.get("/trips/{id}", response_class=HTMLResponse)
    def trip(request: Request, id: str) -> HTMLResponse:
        with _db() as conn:
            return _page(request, conn, id)

    @app.get("/trips/{id}/map")
    def look_up(request: Request, id: str) -> JSONResponse:
        """The map's places, looking up some of those that weren't yet (places.py); 502 when they can't be."""
        with _db() as conn:
            try:
                trip = service.get_trip(conn, id)
                places.trip_map(conn, trip, places.ask, places.MOST)
                return JSONResponse(_map(_words(request), *view.get(conn, id, _words(request).lang)))
            except places.MapError as e:
                return JSONResponse({"error": str(e)}, status_code=502)

    @app.get("/trips/{id}/fresh")
    def fresh(request: Request, id: str) -> JSONResponse:
        """Read what goes with the trip that's missing or old (view.py), once it's drawn; whether to draw it again."""
        with _db() as conn:
            return JSONResponse({"changed": view.update(conn, id, lang=_words(request).lang)})

    @app.post("/trips/{id}/prepare", status_code=204)
    def prepare(request: Request, id: str) -> None:
        """Read what to visit in its towns, and its PDF's photos, so they're there when they're opened."""
        lang = _words(request).lang
        with _db() as conn:
            view.prepare(conn, id, lang)
            pdf.prepare(conn, places.trip_map(conn, service.get_trip(conn, id)), lang)

    @app.get("/trips/{id}/edit", response_class=HTMLResponse)
    def edit(request: Request, id: str) -> HTMLResponse:
        with _db() as conn:
            trip = service.get_trip(conn, id)
        return _panel(request, "_trip_form.html", trip, trip=trip)

    @app.post("/trips/{id}", response_class=HTMLResponse)
    async def save(request: Request, id: str) -> HTMLResponse:
        form = await _form(request, TRIP_FIELDS)
        with _db() as conn:
            try:
                service.update_trip(conn, id, **_trip_values(form))
            except ValidationError as e:
                return _panel(request, "_trip_form.html", form, e, trip=service.get_trip(conn, id))
            return _saved(request, conn, id, "saved")

    @app.post("/trips/{id}/remove", response_class=HTMLResponse)
    def remove(request: Request, id: str) -> HTMLResponse:
        with _db() as conn:
            service.remove_trip(conn, id)
            response = _saved(request, conn, None, "removed")
        response.headers["HX-Push-Url"] = "./"
        return response


def _budget_routes(app: FastAPI) -> None:
    @app.get("/trips/{id}/budget", response_class=HTMLResponse)
    def edit(request: Request, id: str) -> HTMLResponse:
        with _db() as conn:
            trip = service.get_trip(conn, id)
        v = {f"budget_{c.lower()}": b["budget"] for c, b in trip["budget"].items()}
        return _panel(request, "_budget_form.html", v, trip=trip)

    @app.post("/trips/{id}/budget", response_class=HTMLResponse)
    async def save(request: Request, id: str) -> HTMLResponse:
        form = await _form(request, BUDGET_FIELDS)
        with _db() as conn:
            try:
                service.update_trip(conn, id, **{k: parse_amount(v) for k, v in form.items()})
            except ValidationError as e:
                return _panel(request, "_budget_form.html", form, e, trip=service.get_trip(conn, id))
            return _saved(request, conn, id, "saved")


def _document_routes(app: FastAPI) -> None:
    def of(conn: sqlite3.Connection, trip_id: str, traveler: str) -> dict:
        for document in service.get_trip(conn, trip_id)["documents"]:
            if document["traveler"] == traveler:
                return document
        raise NotFound(f"{traveler!r} isn't in the trip")

    @app.get("/trips/{id}/document", response_class=HTMLResponse)
    def edit(request: Request, id: str, traveler: str) -> HTMLResponse:
        with _db() as conn:
            found = of(conn, id, traveler)
        return _panel(request, "_document_form.html", found, trip_id=id, kept=bool(found["document"]))

    @app.post("/trips/{id}/document", response_class=HTMLResponse)
    async def save(request: Request, id: str) -> HTMLResponse:
        form = await _form(request, DOCUMENT_FIELDS)
        with _db() as conn:
            kept = bool(of(conn, id, form["traveler"])["document"])
            try:
                service.set_document(conn, **form)
            except ValidationError as e:
                return _panel(request, "_document_form.html", form, e, trip_id=id, kept=kept)
            return _saved(request, conn, id, "saved")

    @app.post("/trips/{id}/document/remove", response_class=HTMLResponse)
    async def remove(request: Request, id: str) -> HTMLResponse:
        form = await _form(request, ("traveler",))
        with _db() as conn:
            service.remove_document(conn, form["traveler"])
            return _saved(request, conn, id, "removed")


def _part_routes(app: FastAPI) -> None:
    """What belongs to a trip: bookings, itinerary items and expenses (`Part`)."""

    @app.get("/trips/{id}/{part}/new", response_class=HTMLResponse)
    def new(
        request: Request, id: str, part: Part, day: str = "", type: str = "", start: str = "", end: str = ""
    ) -> HTMLResponse:
        with _db() as conn:
            first = service.get_trip(conn, id)["start_date"]
        v = {"itinerary": {"date": day or first}, "bookings": {"type": type, "start_date": start, "end_date": end}}
        return _panel(request, f"_{part}_form.html", v.get(part, {}), **_at(id, part))

    @app.post("/trips/{id}/{part}/new", response_class=HTMLResponse)
    async def add(request: Request, id: str, part: Part) -> HTMLResponse:
        form = await _form(request, PART_FIELDS[part])
        if part == "itinerary" and (unsure := await _placed(request, id, form)):
            return _panel(request, "_itinerary_form.html", form, unsure, asked=not form["lat"] and form["place"], **_at(id, part))
        with _db() as conn:
            try:
                added = service.add_part(conn, part, id, **_typed(part, form))
            except ValidationError as e:
                return _panel(request, f"_{part}_form.html", form, e, **_at(id, part))
            await _airline_too(request, conn, part, added["id"])
            return _saved(request, conn, id, "added")

    @app.get("/trips/{id}/{part}/{number}", response_class=HTMLResponse)
    def edit(request: Request, id: str, part: Part, number: int) -> HTMLResponse:
        with _db() as conn:
            v = service.get_part(conn, part, number, trip_id=id)
        opens = (v.get("checkin") or {}).get("opens_at")
        shown: dict[str, Any] = {"checkin_opens_at": opens}
        if v.get("airport_minutes") is not None:
            shown["airport_hours"] = v["airport_minutes"] / 60
        return _panel(request, f"_{part}_form.html", v | shown, was=opens, **_at(id, part, number))

    @app.post("/trips/{id}/{part}/{number}", response_class=HTMLResponse)
    async def save(request: Request, id: str, part: Part, number: int) -> HTMLResponse:
        form = await _form(request, PART_FIELDS[part])
        was = str((await request.form()).get("checkin_was") or "")
        with _db() as conn:
            saved = service.get_part(conn, part, number, trip_id=id)
        if part == "itinerary" and form["place"].strip() == saved["place"]:
            # Written again as it was, it's where it was.
            form |= {} if form["lat"] else {k: str(saved[k] or "") for k in ("lat", "lon", "osm")}
        elif part == "itinerary":
            if unsure := await _placed(request, id, form):
                return _panel(request, "_itinerary_form.html", form, unsure, asked=not form["lat"] and form["place"], **_at(id, part, number))
        with _db() as conn:
            try:
                values = _typed(part, form)
                # Left as it was shown, it stays that long before departure, though the flight moved.
                if form.get("checkin_opens_at") and form["checkin_opens_at"] == was:
                    del values["checkin_opens_at"]
                service.update_part(conn, part, number, **values)
            except ValidationError as e:
                return _panel(request, f"_{part}_form.html", form, e, was=was, **_at(id, part, number))
            await _airline_too(request, conn, part, number)
            return _saved(request, conn, id, "saved")

    @app.post("/trips/{id}/{part}/{number}/remove", response_class=HTMLResponse)
    def remove(request: Request, id: str, part: Part, number: int) -> HTMLResponse:
        with _db() as conn:
            service.get_part(conn, part, number, trip_id=id)
            service.remove_part(conn, part, number)
            return _saved(request, conn, id, "removed")

    @app.post("/trips/{id}/bookings/{number}/checked-in", response_class=HTMLResponse)
    def checked_in(request: Request, id: str, number: int, done: bool = True) -> HTMLResponse:
        with _db() as conn:
            service.get_part(conn, "bookings", number, trip_id=id)
            service.update_part(conn, "bookings", number, checked_in=done)
            return _saved(request, conn, id, "saved")


def _more_routes(app: FastAPI) -> None:
    """The packing list, a saved place's day, the calendar and sharing. Before the parts' routes, whose paths these
    also fit."""

    @app.post("/trips/{id}/packing/suggest", response_class=HTMLResponse)
    def suggest(request: Request, id: str) -> HTMLResponse:
        with _db() as conn:
            trip, _ = view.get(conn, id)
            packing.add(conn, id, packing.suggested(_words(request), trip, trip["weather"]))
            return _page(request, conn, id)

    @app.post("/trips/{id}/packing/add", response_class=HTMLResponse)
    async def pack(request: Request, id: str) -> HTMLResponse:
        form = await _form(request, ("item",))
        with _db() as conn:
            packing.add(conn, id, [form["item"]])
            return _page(request, conn, id)

    @app.get("/trips/{id}/packing/templates", response_class=HTMLResponse)
    def templates_form(request: Request, id: str) -> HTMLResponse:
        with _db() as conn:
            has = bool(packing.of(conn, id))
            return _panel(request, "_templates_form.html", {}, names=packing.templates(conn), trip_id=id, has=has)

    @app.post("/trips/{id}/packing/templates/{action}", response_class=HTMLResponse)
    async def template(request: Request, id: str, action: Literal["save", "use", "remove"]) -> HTMLResponse:
        name = (await _form(request, ("name",)))["name"]
        with _db() as conn:
            if action == "save":
                packing.save_template(conn, id, name)
            elif action == "use":
                packing.add(conn, id, packing.template(conn, name))
            else:
                packing.remove_template(conn, name)
            return _saved(request, conn, id, {"save": "saved", "use": "added", "remove": "removed"}[action])

    @app.post("/trips/{id}/packing/{number}", response_class=HTMLResponse)
    def packed(request: Request, id: str, number: int, done: bool) -> HTMLResponse:
        with _db() as conn:
            packing.mark(conn, number, done, trip_id=id)
            return _page(request, conn, id)

    @app.post("/trips/{id}/packing/{number}/remove", response_class=HTMLResponse)
    def unpack(request: Request, id: str, number: int) -> HTMLResponse:
        with _db() as conn:
            packing.remove(conn, number, trip_id=id)
            return _page(request, conn, id)

    @app.get("/trips/{id}/about", response_class=HTMLResponse)
    def details(request: Request, id: str, key: str, read: bool = False) -> HTMLResponse:
        """What a place of the map is (about.py); what isn't kept is read (`read`) once the popup is open."""
        t = _words(request)
        with _db() as conn:
            points = places.trip_map(conn, service.get_trip(conn, id))["points"]
            point = next((p for p in points if key in (p["key"], p.get("also")) and p["kind"] in about.KINDS), None)
            if point is None:
                raise NotFound(f"no {key!r} on the map")
            error = None
            if read:
                try:
                    about.update(conn, [point], t.lang)
                except OnlineError:
                    error = TripsError(t("about_unread"))
            told = about.of(conn, point, t.lang)
            town = bool(told and told["town"])
        ctx = {"trip_id": id, "key": key, "about": _told(t, told) if told else None, "town": town, "read": read}
        ctx["edit"] = f"trips/{id}/{key}" if key.startswith(PARTS_ON_MAP) else ""
        return _panel(request, "_about.html", point, error, **ctx)

    @app.get("/trips/{id}/sights", response_class=HTMLResponse)
    def to_visit(request: Request, id: str, town: str, read: bool = False) -> HTMLResponse:
        """What to visit in a town of the trip (sights.py), read once the popup is open."""
        t = _words(request)
        with _db() as conn:
            trip = service.get_trip(conn, id)
            points = places.trip_map(conn, trip)["points"]
            where = town_of(conn, trip, town)
            error = None
            if read:
                try:
                    sights.update(conn, where, t.lang)
                except OnlineError:
                    error = TripsError(t("sights_unread"))
            found = sights.of(conn, trip, where, t.lang, points)
        there = [s["category"] for s in found or ()]
        # The tours, then those with more to see first.
        categories = sorted(dict.fromkeys(there), key=lambda c: (c != "tour", c == "other", -there.count(c)))
        ctx = {"trip_id": id, "town": where, "sights": found, "categories": categories, "read": read}
        return _panel(request, "_sights.html", {}, error, **ctx)

    @app.post("/trips/{id}/sights", response_class=HTMLResponse)
    def add_sight(request: Request, id: str, town: str, sight: str) -> HTMLResponse:
        """One saved; the popup stays, for more."""
        with _db() as conn:
            trip = service.get_trip(conn, id)
            sights.save(conn, trip, town_of(conn, trip, town), sight, _words(request).lang)
            return _page(request, conn, id)

    def town_of(conn: sqlite3.Connection, trip: dict, key: str) -> dict:
        for found in about.towns(conn, places.trip_map(conn, trip)["points"]):
            if found["key"] == key:
                return found
        raise NotFound(f"no town {key!r} in the trip")

    @app.get("/trips/{id}/suggest")
    def suggested(id: str, q: str = "") -> JSONResponse:
        """The places a name being typed may be (suggest.js); none when they can't be asked for."""
        with _db() as conn:
            trip = service.get_trip(conn, id)
            try:
                return JSONResponse(suggestions.near(conn, trip, q))
            except OnlineError as e:
                return JSONResponse({"error": str(e)}, status_code=502)

    @app.get("/trips/{id}/suggest/towns")
    def suggested_towns(id: str, q: str = "") -> JSONResponse:
        with _db() as conn:
            trip = service.get_trip(conn, id)
            try:
                return JSONResponse(suggestions.towns(conn, trip, q))
            except OnlineError as e:
                return JSONResponse({"error": str(e)}, status_code=502)

    @app.post("/trips/{id}/spots/{number}/day", response_class=HTMLResponse)
    async def plan(request: Request, id: str, number: int) -> HTMLResponse:
        form = await _form(request, ("day",))
        with _db() as conn:
            service.plan_spot(conn, number, form["day"], trip_id=id)
            return _saved(request, conn, id, "added")

    @app.post("/trips/{id}/todos/{action}", response_class=HTMLResponse)
    async def todo(request: Request, id: str, action: Literal["dismiss", "restore"]) -> HTMLResponse:
        key = (await _form(request, ("key",)))["key"]
        with _db() as conn:
            if action == "dismiss":
                todos.dismiss(conn, id, key)
            else:
                todos.restore(conn, id)
            return _page(request, conn, id)

    @app.post("/trips/{id}/calendar", response_class=HTMLResponse)
    def in_calendar(request: Request, id: str, on: bool) -> HTMLResponse:
        with _db() as conn:
            try:
                return switched(request, conn, id, on)
            except ValidationError as e:
                return calendars(request, conn, id, True, e)

    def switched(request: Request, conn: sqlite3.Connection, id: str, on: bool) -> HTMLResponse:
        n = calendar_sync.switch(conn, id, on)
        if calendar_sync.problem(conn):
            return _saved(request, conn, id, "calendar_later")
        done, name = "calendar_added" if on else "calendar_removed", calendar_sync.picked_name(conn)
        return _saved(request, conn, id, done if n else f"{done}_none", n or None, calendar=name)

    def calendars(request: Request, conn: sqlite3.Connection, id: str, adding: bool, error: Any = None) -> HTMLResponse:
        found = []
        try:
            found = calendar_sync.writable()
        except OnlineError as e:
            error = TripsError(_words(request)("calendar_unread", why=str(e)))
        ctx = {"trip_id": id, "adding": adding, "calendars": found, "picked": calendar_sync.picked(conn)}
        return _panel(request, "_calendar_form.html", {}, error, **ctx)

    @app.get("/trips/{id}/calendar", response_class=HTMLResponse)
    def which_calendar(request: Request, id: str, adding: bool = False) -> HTMLResponse:
        with _db() as conn:
            service.get_trip(conn, id)
            return calendars(request, conn, id, adding)

    @app.post("/trips/{id}/calendar/pick", response_class=HTMLResponse)
    async def pick_calendar(request: Request, id: str) -> HTMLResponse:
        form = await _form(request, ("calendar", "adding"))
        return await asyncio.to_thread(picked_calendar, request, id, form["calendar"], bool(form["adding"]))

    def picked_calendar(request: Request, id: str, calendar: str, adding: bool) -> HTMLResponse:
        """The calendar for every trip; those that were in another move there now."""
        with _db() as conn:
            before = calendar_sync.picked(conn)
            try:
                calendar_sync.pick(conn, calendar)
            except (ValidationError, OnlineError) as e:
                error = e if isinstance(e, ValidationError) else TripsError(str(e))
                return calendars(request, conn, id, adding, error)
            if adding:
                return switched(request, conn, id, True)
            moves = calendar != before and any(t["calendar"] for t in service.list_trips(conn))
            if not calendar_sync.sync(calendar_sync.call):
                return _saved(request, conn, id, "calendar_later")
            done = "calendar_moved" if moves else "calendar_picked"
            return _saved(request, conn, id, done, calendar=calendar_sync.picked_name(conn))

    def sharing(
        request: Request, conn: sqlite3.Connection, id: str, v: dict | None = None, error: TripsError | None = None
    ) -> HTMLResponse:
        token = share.token_of(conn, id)
        ctx = {"trip_id": id, "token": token, "link": share.link(token), "public": bool(share.base())}
        return _panel(request, "_share_form.html", v or {}, error, **ctx)

    @app.get("/trips/{id}/share", response_class=HTMLResponse)
    def shared(request: Request, id: str) -> HTMLResponse:
        with _db() as conn:
            return sharing(request, conn, id)

    @app.post("/trips/{id}/share", response_class=HTMLResponse)
    def turn_sharing(request: Request, id: str, on: bool) -> HTMLResponse:
        with _db() as conn:
            share.turn(conn, id, on)
            return sharing(request, conn, id) if on else _saved(request, conn, id, "share_stopped")

    @app.get("/trips/{id}/share/people", response_class=HTMLResponse)
    def people(request: Request, id: str, to: Annotated[list[str] | None, Query()] = None, typed: str = "") -> Response:
        """Those picked, and the contacts that match what's typed: the trip's travelers until something is."""
        with _db() as conn:
            names = service.get_trip(conn, id)["travelers"]
        if len(typed.strip()) > 1:
            names = [] if "@" in typed else [typed.strip()]
        found, problem = [], ""
        try:
            found = mail.find(names)
        except OnlineError as e:
            problem = _words(request)("share_no_contacts", why=str(e))
        known = {p["address"]: p["name"] for p in found}
        picked = list(dict.fromkeys(to or []))
        shown = [{"name": known.get(a, a), "address": a, "picked": True} for a in picked]
        shown += [p for p in found if p["address"] not in picked]
        ctx = {"t": _words(request), "people": shown, "problem": problem}
        return templates.TemplateResponse(request, "_people.html", ctx)

    @app.get("/trips/{id}/share/pdf")
    def shared_pdf(request: Request, id: str, download: bool = False) -> Response:
        with _db() as conn:
            trip, data = _pdf(conn, id, _words(request))
        how = "attachment" if download else "inline"
        headers = {"Content-Disposition": f'{how}; filename="{mail.filename(trip)}"', "Cache-Control": "no-store"}
        return Response(data, media_type="application/pdf", headers=headers)

    @app.post("/trips/{id}/share/send", response_class=HTMLResponse)
    async def send(request: Request, id: str) -> HTMLResponse:
        """The PDF by email, now, to who the user picked."""
        form = await request.form()
        picked = [str(a) for a in form.getlist("to")]
        typed, note = str(form.get("typed") or ""), str(form.get("note") or "")[:4000]
        return await asyncio.to_thread(sent, request, id, picked, typed, note)

    def sent(request: Request, id: str, picked: list[str], typed: str, note: str) -> HTMLResponse:
        t = _words(request)
        with _db() as conn:
            try:
                to = mail.addresses(picked, typed)
                trip, data = _pdf(conn, id, t)
                mail.send(trip, data, to, note, t)
            except (ValidationError, OnlineError) as e:
                unsure = isinstance(e, mail.UnsureError)
                error = e if isinstance(e, ValidationError) else TripsError(t("share_not_sent", why=str(e)))
                people = [{"name": a, "address": a, "picked": True} for a in picked]
                v = {"typed": typed, "note": note, "people": people, "unsure": unsure}
                return sharing(request, conn, id, v, TripsError(t("share_unsure")) if unsure else error)
        return _panel(request, "_share_sent.html", {}, to=to)

    @app.get("/trips/{id}/share/file")
    def shared_file(request: Request, id: str) -> Response:
        """The PDF as a page, in a file."""
        with _db() as conn:
            page = _webpage(conn, id, _words(request))
        headers = {"Content-Disposition": f'attachment; filename="{id}.html"', "Cache-Control": "no-store"}
        return HTMLResponse(page, headers=headers)


def _pdf(conn: sqlite3.Connection, id: str, t: Words) -> tuple[dict, bytes]:
    """The trip and its PDF."""
    trip, found = view.get(conn, id, t.lang)
    return trip, pdf.make(conn, trip, found, _timeline(trip), t)


def _webpage(conn: sqlite3.Connection, id: str, t: Words, public: bool = False) -> str:
    trip, found = view.get(conn, id, t.lang)
    return webpage.make(pdf.told(conn, trip, found, _timeline(trip), t, public), trip["name"], t)


def shared_page(conn: sqlite3.Connection, id: str) -> str:
    """The page for the family (share.py), as anyone with the link may see it."""
    return _webpage(conn, id, Words(language(db.setting(conn, "language"))), public=True)


def _at(id: str, part: str, number: int | None = None) -> dict[str, Any]:
    """Where a part's form goes, and its id when it's there already."""
    return {"url": f"trips/{id}/{part}/{number or 'new'}", "number": number, "trip_id": id}


async def _placed(request: Request, id: str, form: dict[str, str]) -> ValidationError | None:
    """Says in the form exactly where a place written without picking a suggestion is, when it's a town of the trip's
    country. For any other, what to ask before it's saved: whether it's where the map would put it, or to save it
    without a place there. Not when it was asked already, nor offline."""
    place = form["place"].strip()
    if not place or form["lat"] or str((await request.form()).get("asked") or "").strip() == place:
        return None

    def look() -> ValidationError | None:
        with _db() as conn:
            trip = service.get_trip(conn, id)
            exact = suggestions.pin(conn, trip, place)
            unsure = None
            if not exact:
                try:
                    exact = places.guess(conn, trip, place) or {}
                except OnlineError:
                    return None
                key = "check_place" if exact else "unknown_place"
                unsure = ValidationError(f"{place!r} isn't sure on the map", key)
        form.update({k: str(v) for k, v in exact.items()})
        return unsure

    return await asyncio.to_thread(look)


async def _airline_too(request: Request, conn: sqlite3.Connection, part: str, id: int) -> None:
    """The flight's check-in time for all its airline's flights, when the form says so."""
    if part == "bookings" and (await request.form()).get("whole_airline"):
        service.use_for_airline(conn, id)


# --- Serving under lo9i ---


class ForwardedPrefix:
    """Takes the path the daemon serves this under from X-Forwarded-Prefix (the daemon strips it from the
    request path), so pages can link to it."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            prefix = dict(scope["headers"]).get(b"x-forwarded-prefix", b"").decode("latin-1")
            if prefix and PREFIX.match(prefix):
                # ASGI's path includes root_path; static files count on it.
                scope = {
                    **scope,
                    "root_path": prefix,
                    "path": prefix + scope["path"],
                    "raw_path": prefix.encode() + scope.get("raw_path", scope["path"].encode()),
                }
        await self.app(scope, receive, send)


def create_app(alone: bool = False) -> FastAPI:
    """`alone`: do what the plugin does on its own while it runs, and serve the trips shared, which tests don't."""

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        jobs = [asyncio.create_task(job) for job in (background.run(), share.serve(shared_page))] if alone else []
        yield
        for job in jobs:
            job.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await job

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    # Errors outside a form (a trip removed in another tab): the page shows the message (base.html).
    @app.exception_handler(TripsError)
    async def trips_error(request: Request, exc: TripsError) -> Response:
        if isinstance(exc, NotFound):
            return Response(_words(request)("gone"), status_code=404, media_type="text/plain")
        return Response(str(exc), status_code=400, media_type="text/plain")

    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    app.add_middleware(ForwardedPrefix)
    _trip_routes(app)
    _budget_routes(app)
    _document_routes(app)
    _more_routes(app)
    _part_routes(app)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(prog="trips-web")
    parser.add_argument("--socket", required=True, help="Unix socket to listen on")
    args = parser.parse_args()
    db.connect().close()

    import uvicorn

    sock = listen(args.socket)  # Kept referenced: closing it would close the fd uvicorn serves.
    uvicorn.run(create_app(alone=True), fd=sock.fileno())


def listen(path: str) -> socket.socket:
    """A Unix socket only this user can connect to. The page has no login, so other users on the computer must
    not reach it (uvicorn's own `uds` makes the socket world-writable)."""
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    try:
        sock.bind(path)
    finally:
        os.umask(old)
    sock.listen(128)
    return sock
