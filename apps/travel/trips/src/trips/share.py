"""A trip for the family to see: its days, flights and hotels, and nothing else (no costs, confirmation codes, documents
or notes), read only, at an address nobody can guess.

lo9i has no public pages, and this plugin's own is only for the user's devices. So the shared ones are served apart, on
a port of this computer (PORT) that answers nothing but /t/<token>; the user makes it public when they want to, with a
tunnel (Tailscale's Funnel), and says its address in the plugin's settings (TRIPS_SHARE_URL), without which nothing
listens. The same page can be saved as a file and sent, which needs none of that."""

import contextlib
import logging
import os
import re
import secrets
import socket
import sqlite3
from collections.abc import Callable, Iterator

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, PlainTextResponse, Response
from starlette.routing import Route

from . import db, service
from .words import Words

log = logging.getLogger(__name__)

PORT = 8790
_TOKEN = re.compile(r"[A-Za-z0-9_-]{20,40}")
# No scripts and nothing from elsewhere; not kept, listed or told to the sites it links to.
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}  # fmt: skip


def base() -> str:
    """The public address, https only; "" without one."""
    url = os.environ.get("TRIPS_SHARE_URL", "").strip().rstrip("/")
    return url if url.startswith("https://") else ""


def link(token: str | None) -> str:
    return f"{base()}/t/{token}" if token and base() else ""


def token_of(conn: sqlite3.Connection, trip_id: str) -> str | None:
    service.get_trip(conn, trip_id)
    return conn.execute("SELECT share FROM trips WHERE id = ?", (trip_id,)).fetchone()["share"]


def turn(conn: sqlite3.Connection, trip_id: str, on: bool) -> str | None:
    """A new address each time it's turned on, so the one before stops working for good."""
    service.get_trip(conn, trip_id)
    token = secrets.token_urlsafe(18) if on else None
    with conn:
        conn.execute("UPDATE trips SET share = ? WHERE id = ?", (token, trip_id))
    return token


def seen(trip: dict) -> dict:
    """What of the trip is shown, picked one by one: a field added to it later isn't until it's added here."""
    flights = ("provider", "flight_number", "from_airport", "to_airport", "start_date", "start_time", "end_date",
               "end_time", "minutes_in_air")  # fmt: skip
    hotels = ("provider", "address", "start_date", "end_date")
    of = {k: trip[k] for k in ("name", "destination", "start_date", "end_date", "travelers")}
    return of | {
        "flights": [{k: b[k] for k in flights} for b in trip["bookings"] if b["type"] == "flight"],
        "hotels": [{k: b[k] for k in hotels} for b in trip["bookings"] if b["type"] == "hotel"],
        "itinerary": [{k: i[k] for k in ("title", "date", "time", "place")} for i in trip["itinerary"]],
    }


def days(trip: dict) -> dict[str, list[dict]]:
    """What's `seen` of it, by day: its flights and its itinerary."""
    events = [
        {"date": f["start_date"], "time": f["start_time"], "icon": "✈️", "title": Words.flight(f), "detail": "",
         "flight": f}
        for f in trip["flights"]
    ] + [
        {"date": i["date"], "time": i["time"], "icon": "📍", "title": i["title"],
         "detail": i["place"] if i["place"] != i["title"] else ""}
        for i in trip["itinerary"]
    ]  # fmt: skip
    out: dict[str, list[dict]] = {}
    for event in sorted((e for e in events if e["date"]), key=lambda e: (e["date"], e["time"] or "")):
        out.setdefault(event["date"], []).append(event)
    return out


def create_app(render: Callable[[dict, str], str]) -> Starlette:
    """`render` draws what's `seen` in the user's language (web/app.py)."""

    def page(request: Request) -> Response:
        token = request.path_params["token"]
        conn = db.connect()
        try:
            row = None
            if _TOKEN.fullmatch(token):
                row = conn.execute("SELECT id FROM trips WHERE share = ?", (token,)).fetchone()
            if not row:
                return PlainTextResponse("Not found", 404, headers=HEADERS)
            shown = seen(service.get_trip(conn, row["id"]))
            return HTMLResponse(render(shown, db.setting(conn, "language")), headers=HEADERS)
        finally:
            conn.close()

    return Starlette(routes=[Route("/t/{token}", page, methods=["GET"])])


class _Server(uvicorn.Server):
    """Beside the page's own, which is the one that hears the signals to stop."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


async def serve(render: Callable[[dict, str], str]) -> None:
    """On this computer only: what makes it public is the user's tunnel."""
    if not base():
        return
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", PORT))
    except OSError as e:
        sock.close()
        log.warning("The shared trips aren't served: port %s: %s", PORT, e)
        return
    config = uvicorn.Config(create_app(render), log_level="warning", access_log=False, server_header=False)
    await _Server(config).serve(sockets=[sock])
