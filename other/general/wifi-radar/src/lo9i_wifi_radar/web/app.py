"""The Wi-Fi page lo9i shows in its web app (server.yaml's `page:`): the networks around, their signal over the last
minutes, how crowded each channel is, and joining one. lo9i serves it under /wifi-radar/ on its pages' origin, signed
in; this process listens on a Unix socket only the user can reach.

The page (static/) asks for the state every few seconds; a scan takes several, so one answers everyone that asks
within `FRESH_SECONDS`, and the signal of each network over the last `HISTORY_SECONDS` is kept here, so the chart
isn't empty when the page opens again."""

import argparse
import asyncio
import contextlib
import os
import socket
import time
from collections import deque
from collections.abc import Awaitable, Callable
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from lo9i_wifi_radar import wifi

STATIC = Path(__file__).parent / "static"
# A scan this recent answers the next request too.
FRESH_SECONDS = 10
HISTORY_SECONDS = 10 * 60


def _point(point: dict) -> dict:
    return {k: point[k] for k in ("rssi", "band", "channel", "width_mhz") if k in point}


def _network(network: wifi.Network) -> dict:
    return {
        "ssid": network.ssid,
        "rssi": network.rssi,
        "band": network.best.get("band"),
        "channel": network.best.get("channel"),
        "security": network.security,
        "saved": network.saved,
        "open": network.open,
        "current": network.current,
        "points": [_point(p) for p in network.points],
    }


def _choice(choice: wifi.Choice | None) -> dict | None:
    if choice is None:
        return None
    found = {
        "ssid": choice.network.ssid,
        "rssi": choice.point["rssi"],
        "band": choice.point.get("band"),
        "saved": choice.network.saved,
        "current": choice.network.current,
        "fast_band": choice.fast_band,
        "margin_db": wifi.FAST_BAND_MARGIN_DB,
    }
    if choice.fast_band and choice.strongest and choice.strongest_point:
        found["strongest"] = {"ssid": choice.strongest.ssid, "rssi": choice.strongest_point["rssi"]}
    return found


class Radar:
    """The last scan, and each network's signal over time. `scan` and `clock` are for tests."""

    def __init__(
        self,
        scan: Callable[[], Awaitable[wifi.Snapshot]] = wifi.snapshot,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._scan = scan
        self._clock = clock
        self._lock = asyncio.Lock()
        self._at = 0.0
        self._last: wifi.Snapshot | None = None
        self._error: wifi.WifiError | None = None
        self.history: dict[str, deque[tuple[float, int]]] = {}

    def stale(self) -> None:
        self._at = 0.0

    async def snapshot(self) -> wifi.Snapshot | None:
        """The last scan, scanning again if it's older than FRESH_SECONDS. None when it failed (`state` says why)."""
        async with self._lock:
            if self._clock() - self._at >= FRESH_SECONDS:
                try:
                    self._last, self._error = await self._scan(), None
                    self._remember(self._last)
                except wifi.WifiError as e:
                    self._last, self._error = None, e
                self._at = self._clock()
            return self._last

    def _remember(self, found: wifi.Snapshot) -> None:
        now = self._clock()
        for network in found.networks:
            # Its strongest access point, as the list shows it.
            self.history.setdefault(network.ssid, deque()).append((now, network.rssi))
        for ssid, points in list(self.history.items()):
            while points and now - points[0][0] > HISTORY_SECONDS:
                points.popleft()
            if not points:
                del self.history[ssid]

    async def state(self) -> dict:
        found = await self.snapshot()
        error = {"code": self._error.code, "message": str(self._error)} if self._error else None
        history = {ssid: [[round(t), r] for t, r in points] for ssid, points in self.history.items()}
        if found is None:
            return {"at": self._at, "error": error, "networks": [], "history": history}
        return {
            "at": self._at,
            "error": None,
            "interface": found.interface,
            "networks": [_network(n) for n in found.networks],
            "hidden": found.hidden,
            "best": _choice(wifi.choose_best(found.networks)),
            "history": history,
            "history_seconds": HISTORY_SECONDS,
        }


def _problem(message: str, status: int = 400, code: str = "") -> JSONResponse:
    return JSONResponse({"error": message, "code": code}, status)


async def _json(request: Request) -> dict | None:
    """A change comes as JSON: a form on another site can't send that without the browser asking first."""
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        return None
    try:
        body = await request.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def create_app(radar: Radar | None = None, join: Callable[..., Awaitable[None]] | None = None) -> Starlette:
    """Tests pass a Radar over a fake scan and a `join` that joins nothing."""
    radar = radar or Radar()

    async def joining(interface: str, ssid: str, password: str = "") -> dict:
        await (join or wifi.join)(interface, ssid, password)
        radar.stale()
        if join is not None:
            return {"ok": True, "ssid": ssid, "connected": True}
        try:
            now = await wifi.wait_for(ssid)
        except wifi.WifiError:
            now = None
        return {"ok": True, "ssid": ssid, "connected": now is not None}

    async def index(request: Request) -> Response:
        return FileResponse(STATIC / "index.html", headers={"cache-control": "no-cache"})

    async def state(request: Request) -> Response:
        return JSONResponse(await radar.state(), headers={"cache-control": "no-store"})

    async def connect(request: Request) -> Response:
        body = await _json(request)
        if body is None or not str(body.get("ssid", "")).strip():
            return _problem("Send the network's name (ssid) as JSON.")
        try:
            found = await radar.snapshot()
            interface = found.interface["name"] if found else await wifi.interface_name()
            return JSONResponse(await joining(interface, str(body["ssid"]), str(body.get("password") or "")))
        except wifi.WifiError as e:
            return _problem(str(e), code=e.code)

    async def connect_best(request: Request) -> Response:
        if await _json(request) is None:
            return _problem("Send it as JSON.")
        radar.stale()
        found = await radar.snapshot()
        if found is None:
            return JSONResponse((await radar.state())["error"], 409)
        choice = wifi.choose_best(found.networks)
        if choice is None:
            return _problem("None of the networks around is saved on this Mac or open.", code="no_best")
        if choice.network.current:
            return JSONResponse({"ok": True, "ssid": choice.network.ssid, "already": True})
        try:
            return JSONResponse(await joining(found.interface["name"], choice.network.ssid))
        except wifi.WifiError as e:
            return _problem(str(e), code=e.code)

    return Starlette(
        routes=[
            Route("/", index),
            Route("/api/state", state),
            Route("/api/connect", connect, methods=["POST"]),
            Route("/api/connect-best", connect_best, methods=["POST"]),
            Mount("/static", StaticFiles(directory=STATIC), name="static"),
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="wifi-radar-web")
    parser.add_argument("--socket", help="Unix socket to listen on")
    parser.add_argument("--port", type=int, help="or a port on localhost, to try it out")
    args = parser.parse_args()

    import uvicorn

    if args.port:
        uvicorn.run(create_app(), host="127.0.0.1", port=args.port)
        return
    sock = listen(args.socket)  # Kept referenced: closing it would close the fd uvicorn serves.
    uvicorn.run(create_app(), fd=sock.fileno())


def listen(path: str) -> socket.socket:
    """A Unix socket only this user can connect to. The page has no login, so other users on the computer
    must not reach it (uvicorn's own `uds` makes the socket world-writable)."""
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
