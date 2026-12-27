"""Web UI over the service layer. lo9i starts it (see server.yaml) and shows it in its web app:

    TRIPS_DB=/path/trips.db trips-web --socket /path/web.sock

It listens only on a Unix socket that only lo9i's daemon reaches, so it has no login: the daemon lets only the
user's paired devices through. The daemon serves it under a path (/trips/) and says which in X-Forwarded-Prefix;
pages link relative to it (<base> in base.html).

One page: the trips as cards, and the picked one beside them: its map, itinerary, bookings, budget and travelers.
Everything is added and changed in a popup (#panel in trips.html): saving draws the page again, and a form that fails
comes back in the popup with its error and the values typed.

This process also sends the reminders (reminders.py), since lo9i keeps it running while the plugin is on.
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
from datetime import date
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import airports, db, places, reminders, service, stays
from ..service import NotFound, TripsError, ValidationError
from ..words import Words, language

HERE = Path(__file__).parent
# What the daemon may send as X-Forwarded-Prefix: path segments, like /trips.
PREFIX = re.compile(r"^(/[A-Za-z0-9_-]+)*$")
# The page's language, on the requests it makes itself (base.html): lo9i lets no page set a cookie.
LANGUAGE_HEADER = "X-Trips-Language"
THOUSANDS = re.compile(r"[1-9]\d{0,2}([.,])\d{3}(\1\d{3})*")
DECIMAL = re.compile(r"\d+([.,]\d{1,2})?")

Part = Literal["bookings", "itinerary", "expenses"]
# The map's keys (places.trip_map) that are a part with its form.
PARTS_ON_MAP = ("bookings/", "itinerary/")


def asset_url(name: str) -> str:
    """A static file's URL with a hash of its content, so a browser fetches it again after a deploy changes it
    instead of using its cached copy."""
    digest = hashlib.sha256((HERE / "static" / name).read_bytes()).hexdigest()[:10]
    return f"static/{name}?v={digest}"


templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals |= {
    "asset": asset_url,
    "STATUSES": service.STATUSES,
    "BOOKING_TYPES": service.BOOKING_TYPES,
    "CURRENCIES": service.CURRENCIES,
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
    return values | ({amount: parse_amount(form.get(amount, ""))} if amount else {})


async def _form(request: Request, fields: tuple[str, ...]) -> dict[str, str]:
    """Only the fields the form has: nothing else reaches the service."""
    form = await request.form()
    return {k: str(form.get(k) or "") for k in fields}


TRIP_FIELDS = ("name", "destination", "start_date", "end_date", "travelers", "status", "notes")
BUDGET_FIELDS = ("budget_ars", "budget_usd")
DOCUMENT_FIELDS = ("traveler", "document", "expires", "notes")
PART_FIELDS = {
    "bookings": (
        "type", "provider", "flight_number", "from_airport", "to_airport", "address", "confirmation_code",
        "start_date", "start_time", "end_date", "end_time", "checkin_opens_at", "cost", "currency", "notes",
    ),
    "itinerary": ("title", "date", "time", "place", "notes"),
    "expenses": ("description", "date", "amount", "currency"),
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
    (`event`), and opens what it comes from."""
    entries = [
        {"date": i["date"], "time": i["time"], "event": "place", "title": i["title"], "detail": i["place"],
         "notes": i["notes"], "part": "itinerary", "id": i["id"]}
        for i in trip["itinerary"]
    ]  # fmt: skip
    events = {"flight": ("departure", None), "hotel": ("check_in", "check_out"), "rental": ("pick_up", "return")}
    for b in trip["bookings"]:
        starts, ends = events.get(b["type"], ("other", None))
        title = Words.flight(b) if b["type"] == "flight" else b["provider"]
        base = {"title": title, "detail": b["address"], "notes": "", "part": "bookings", "id": b["id"]}
        if b["start_date"]:
            entries.append(base | {"date": b["start_date"], "time": b["start_time"], "event": starts})
        if ends and b["end_date"]:
            entries.append(base | {"date": b["end_date"], "time": b["end_time"], "event": ends})
    days: dict[str, list[dict]] = {}
    for entry in sorted(entries, key=lambda e: (e["date"], e["time"] or "")):
        days.setdefault(entry["date"], []).append(entry)
    first = date.fromisoformat(trip["start_date"]) if trip["start_date"] else None
    today = date.today().isoformat()
    return [
        {
            "date": day,
            "number": (date.fromisoformat(day) - first).days + 1 if first and day >= trip["start_date"] else None,
            "today": day == today,
            "entries": found,
        }
        for day, found in days.items()
    ]


def _map(t: Words, trip: dict, found: dict) -> dict:
    """The trip's map with what each point and route says when it's picked (`lines`), and the form it opens."""
    lines: dict[str, list[str]] = {}
    for s in stays.of(trip, found):
        nights = f"{t.count('nights', s['nights'])} · {t.days(s['start_date'], s['end_date'])}" if s["nights"] else ""
        # A place gone back to has more than one.
        said = lines.setdefault(s["key"] or "", [])
        said += [line for line in (nights, t.difference(s["difference_minutes"], s["compared_to"])) if line not in said]
    for b in trip["bookings"]:
        nights = t.count("nights", t.nights(b)) if b["type"] == "hotel" and t.nights(b) else ""
        said = [" · ".join(p for p in (t.when(b), nights) if p)]
        if b["type"] == "flight":
            said += [t.duration(b["minutes_in_air"]) if b["minutes_in_air"] else ""]
            said += [t.difference(b["time_difference_minutes"], b["from_airport"])]
        lines[f"bookings/{b['id']}"] = [*said, b["confirmation_code"]]
    for i in trip["itinerary"]:
        lines[f"itinerary/{i['id']}"] = [t.moment(f"{i['date']}T{i['time'] or ''}"), i["notes"]]

    def told(item: dict) -> dict:
        key = item["key"]
        edit = f"trips/{trip['id']}/{key}" if key.startswith(PARTS_ON_MAP) else ""
        return item | {"lines": [line for line in lines.get(key, []) if line], "edit": edit}

    return found | {kind: [told(i) for i in found[kind]] for kind in ("points", "routes")}


def _page(request: Request, conn: sqlite3.Connection, trip_id: str | None) -> HTMLResponse:
    # Kept for the reminders, which nobody asks for.
    if asked := request.query_params.get("lang"):
        db.set_setting(conn, "language", language(asked))
    trips = service.list_trips(conn)
    if trip_id is None and trips:
        trip_id = trips[0]["id"]
    ctx: dict[str, Any] = {"t": _words(request), "trips": trips, "trip": None}
    if trip_id:
        trip = service.get_trip(conn, trip_id)
        ctx |= {"trip": trip, "days": _timeline(trip), "map": _map(ctx["t"], trip, places.trip_map(conn, trip))}
    return templates.TemplateResponse(request, "trips.html", ctx)


def _saved(request: Request, conn: sqlite3.Connection, trip_id: str | None, done: str) -> HTMLResponse:
    """The page after a change, and a message it shows at the bottom of the screen; the popup closes (base.html)."""
    response = _page(request, conn, trip_id)
    response.headers["HX-Trigger"] = json.dumps({"trips:told": _words(request)(done)})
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
                found = places.trip_map(conn, trip, places.ask, places.MOST)
                return JSONResponse(_map(_words(request), trip, found))
            except places.MapError as e:
                return JSONResponse({"error": str(e)}, status_code=502)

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
    def new(request: Request, id: str, part: Part, day: str = "") -> HTMLResponse:
        with _db() as conn:
            start = service.get_trip(conn, id)["start_date"]
        return _panel(
            request, f"_{part}_form.html", {"date": day or start} if part == "itinerary" else {}, **_at(id, part)
        )

    @app.post("/trips/{id}/{part}/new", response_class=HTMLResponse)
    async def add(request: Request, id: str, part: Part) -> HTMLResponse:
        form = await _form(request, PART_FIELDS[part])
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
        return _panel(
            request, f"_{part}_form.html", v | {"checkin_opens_at": opens}, was=opens, **_at(id, part, number)
        )

    @app.post("/trips/{id}/{part}/{number}", response_class=HTMLResponse)
    async def save(request: Request, id: str, part: Part, number: int) -> HTMLResponse:
        form = await _form(request, PART_FIELDS[part])
        was = str((await request.form()).get("checkin_was") or "")
        with _db() as conn:
            service.get_part(conn, part, number, trip_id=id)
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


def _at(id: str, part: str, number: int | None = None) -> dict[str, Any]:
    """Where a part's form goes, and its id when it's there already."""
    return {"url": f"trips/{id}/{part}/{number or 'new'}", "number": number}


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


def create_app(remind: bool = False) -> FastAPI:
    """`remind`: send the reminders while it runs, which tests don't."""

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        reminding = asyncio.create_task(reminders.run()) if remind else None
        yield
        if reminding:
            reminding.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reminding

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
    _part_routes(app)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(prog="trips-web")
    parser.add_argument("--socket", required=True, help="Unix socket to listen on")
    args = parser.parse_args()
    db.connect().close()

    import uvicorn

    sock = listen(args.socket)  # Kept referenced: closing it would close the fd uvicorn serves.
    uvicorn.run(create_app(remind=True), fd=sock.fileno())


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
