"""Web UI over the service layer. lo9i starts it (see server.yaml) and shows it in its web app:

    TRIPS_DB=/path/trips.db trips-web --socket /path/web.sock

It listens only on a Unix socket that only lo9i's daemon reaches, so it has no login: the daemon lets only the
user's paired devices through. The daemon serves it under a path (/trips/) and says which in X-Forwarded-Prefix;
pages link relative to it (<base> in base.html).

One page: the trips' table, and the picked trip's cards to its right. Each card saves on its own, and only that card
is drawn again (_saved.html), with the table and what was spent, so what's typed in the others stays. A form that
fails comes back with its error and the values typed.
"""

import argparse
import contextlib
import hashlib
import json
import os
import re
import socket
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import db, service
from ..service import NotFound, TripsError, ValidationError
from .texts import Words, language

HERE = Path(__file__).parent
# What the daemon may send as X-Forwarded-Prefix: path segments, like /trips.
PREFIX = re.compile(r"^(/[A-Za-z0-9_-]+)*$")
# Where the app's language is kept for the requests after the first (texts.py).
LANG_COOKIE = "lo9i-trips-lang"
THOUSANDS = re.compile(r"[1-9]\d{0,2}([.,])\d{3}(\1\d{3})*")
DECIMAL = re.compile(r"\d+([.,]\d{1,2})?")

Part = Literal["bookings", "itinerary", "expenses"]
# The card each part is in.
CARDS = {"bookings": "_bookings.html", "itinerary": "_itinerary.html", "expenses": "_budget.html"}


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
PART_FIELDS = {
    "bookings": (
        "type", "provider", "confirmation_code", "start_date", "start_time", "end_date", "end_time", "cost",
        "currency", "notes",
    ),
    "itinerary": ("title", "date", "time", "place", "notes"),
    "expenses": ("description", "date", "amount", "currency"),
}  # fmt: skip


def _trip_values(form: dict[str, str]) -> dict[str, Any]:
    return form | {"travelers": form["travelers"].split(",")}


# --- Rendering ---


def _words(request: Request) -> Words:
    return Words(request.query_params.get("lang") or request.cookies.get(LANG_COOKIE) or "")


def _error(t: Words, e: TripsError) -> str:
    """What's wrong with a form, in the page's language when it's a mistake a person makes in one."""
    key = e.key if isinstance(e, ValidationError) else ""
    return t(f"error_{key}") if key else str(e)


def _render(request: Request, template: str, conn: sqlite3.Connection, trip_id: str | None, **ctx: Any) -> HTMLResponse:
    """`form` and `error`: a form that failed, `failed` naming it: "new", "trip", "budget", or a part and its id
    ("bookings 3", "bookings new")."""
    trips = service.list_trips(conn)
    if trip_id is None and trips:
        trip_id = trips[0]["id"]
    trip = service.get_trip(conn, trip_id) if trip_id else None
    base = {"t": _words(request), "trips": trips, "trip": trip, "new": False, "failed": "", "form": {}, "error": ""}
    return templates.TemplateResponse(request, template, base | ctx)


def _told(response: HTMLResponse, message: str) -> HTMLResponse:
    """The response, and a message the page shows at the bottom of the screen (base.html)."""
    response.headers["HX-Trigger"] = json.dumps({"trips:told": message})
    return response


# --- Routes ---


def _trip_routes(app: FastAPI) -> None:
    @app.get("/", response_class=HTMLResponse)
    def home(request: Request) -> HTMLResponse:
        """The table and the current or next trip."""
        with _db() as conn:
            return _render(request, "trips.html", conn, None)

    @app.get("/new", response_class=HTMLResponse)
    def new(request: Request) -> HTMLResponse:
        with _db() as conn:
            return _render(request, "trips.html", conn, None, new=True)

    @app.get("/trips/{id}", response_class=HTMLResponse)
    def trip(request: Request, id: str) -> HTMLResponse:
        with _db() as conn:
            return _render(request, "trips.html", conn, id)

    @app.post("/new", response_class=HTMLResponse)
    async def add(request: Request) -> HTMLResponse:
        form, t = await _form(request, TRIP_FIELDS), _words(request)
        with _db() as conn:
            try:
                added = service.add_trip(conn, **_trip_values(form))
            except ValidationError as e:
                return _render(request, "trips.html", conn, None, new=True, failed="new", form=form, error=_error(t, e))
            response = _told(_render(request, "trips.html", conn, added["id"]), t("added"))
        response.headers["HX-Push-Url"] = f"trips/{added['id']}"
        return response

    @app.post("/trips/{id}", response_class=HTMLResponse)
    async def save(request: Request, id: str) -> HTMLResponse:
        form = await _form(request, TRIP_FIELDS)
        return _save(request, id, "_trip.html", "trip", form, lambda conn: service.update_trip(conn, id, **_trip_values(form)))

    @app.post("/trips/{id}/budget", response_class=HTMLResponse)
    async def save_budget(request: Request, id: str) -> HTMLResponse:
        form = await _form(request, BUDGET_FIELDS)

        def change(conn: sqlite3.Connection) -> None:
            service.update_trip(conn, id, **{k: parse_amount(v) for k, v in form.items()})

        return _save(request, id, "_budget.html", "budget", form, change)

    @app.post("/trips/{id}/remove", response_class=HTMLResponse)
    def remove(request: Request, id: str) -> HTMLResponse:
        with _db() as conn:
            service.remove_trip(conn, id)
            response = _told(_render(request, "trips.html", conn, None), _words(request)("removed"))
        response.headers["HX-Push-Url"] = "./"
        return response


def _part_routes(app: FastAPI) -> None:
    @app.post("/trips/{id}/{part}", response_class=HTMLResponse)
    async def add(request: Request, id: str, part: Part) -> HTMLResponse:
        form = await _form(request, PART_FIELDS[part])

        def change(conn: sqlite3.Connection) -> None:
            service.add_part(conn, part, id, **_typed(part, form))

        return _save(request, id, CARDS[part], f"{part} new", form, change, "added")

    @app.post("/trips/{id}/{part}/{number}", response_class=HTMLResponse)
    async def save(request: Request, id: str, part: Part, number: int) -> HTMLResponse:
        form = await _form(request, PART_FIELDS[part])

        def change(conn: sqlite3.Connection) -> None:
            service.get_part(conn, part, number, trip_id=id)
            service.update_part(conn, part, number, **_typed(part, form))

        return _save(request, id, CARDS[part], f"{part} {number}", form, change)

    @app.post("/trips/{id}/{part}/{number}/remove", response_class=HTMLResponse)
    def remove(request: Request, id: str, part: Part, number: int) -> HTMLResponse:
        def change(conn: sqlite3.Connection) -> None:
            service.get_part(conn, part, number, trip_id=id)
            service.remove_part(conn, part, number)

        return _save(request, id, CARDS[part], "", {}, change, "removed")


def _save(
    request: Request, id: str, card: str, name: str, form: dict[str, str], change: Any, done: str = "saved"
) -> HTMLResponse:
    """Make the change and draw its card again; with the form `name` as typed and its error when it's refused."""
    t = _words(request)
    with _db() as conn:
        try:
            change(conn)
        except ValidationError as e:
            return _render(request, "_saved.html", conn, id, card=card, failed=name, form=form, error=_error(t, e))
        return _told(_render(request, "_saved.html", conn, id, card=card), t(done))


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


def create_app() -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    # Errors outside a form (a trip removed in another tab): the page shows the message (base.html).
    @app.exception_handler(TripsError)
    async def trips_error(request: Request, exc: TripsError) -> Response:
        if isinstance(exc, NotFound):
            return Response(_words(request)("gone"), status_code=404, media_type="text/plain")
        return Response(str(exc), status_code=400, media_type="text/plain")

    # The app's language comes in the first address only (?lang=es); kept for the requests after it.
    @app.middleware("http")
    async def keep_language(request: Request, call_next: Any) -> Response:
        response = await call_next(request)
        if asked := request.query_params.get("lang"):
            path = request.scope.get("root_path") or "/"
            response.set_cookie(LANG_COOKIE, language(asked), path=path, samesite="lax", max_age=365 * 86400)
        return response

    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    app.add_middleware(ForwardedPrefix)
    _trip_routes(app)
    _part_routes(app)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(prog="trips-web")
    parser.add_argument("--socket", required=True, help="Unix socket to listen on")
    args = parser.parse_args()
    db.connect().close()

    import uvicorn

    sock = listen(args.socket)  # Kept referenced: closing it would close the fd uvicorn serves.
    uvicorn.run(create_app(), fd=sock.fileno())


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
