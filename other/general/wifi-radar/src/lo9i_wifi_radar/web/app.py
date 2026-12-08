"""The Wi-Fi page lo9i shows in its web app (server.yaml's `page:`): the networks around, their signal over the last
minutes, how crowded each channel is, and joining one. lo9i serves it under /wifi-radar/ on its pages' origin, signed
in; this process listens on a Unix socket only the user can reach.

The page (static/) asks for the state every few seconds; a scan takes several, so one answers everyone that asks
within `FRESH_SECONDS`, and the signal of each network over the last `HISTORY_SECONDS` is kept here, so the chart
isn't empty when the page opens again."""

import argparse
import asyncio
import contextlib
import importlib.metadata
import json
import os
import socket
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from lo9i_wifi_radar import devices, devices_cache, stability, wifi

STATIC = Path(__file__).parent / "static"
# A scan this recent answers the next request too.
FRESH_SECONDS = 10
HISTORY_SECONDS = 10 * 60


def _version() -> str:
    try:
        return importlib.metadata.version("lo9i-wifi-radar")
    except importlib.metadata.PackageNotFoundError:
        return "dev"


def _index() -> str:
    """The page, its files' links carrying the plugin's version: after an update the browser loads the new ones
    rather than the ones it kept (a page whose new script met its old stylesheet drew the devices unstyled)."""
    return (STATIC / "index.html").read_text().replace("__VERSION__", _version())


class _Revalidated(StaticFiles):
    """The page's files, which the browser asks about again before using what it kept (no-cache): without it, it
    may go on using an old one after an update."""

    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["cache-control"] = "no-cache"
        return response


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


class StabilityRuns:
    """One stability test at a time (stability.py): its events, kept so a page that connects late (or again) gets
    them all, then the rest as they come. `measure` is for tests."""

    def __init__(self, measure: Callable[..., AsyncIterator[dict]] = stability.measure) -> None:
        self._measure = measure
        self.events: list[dict] = []
        self.running = False
        self._stop = asyncio.Event()
        self._changed = asyncio.Condition()
        self._task: asyncio.Task | None = None

    def start(self, seconds: int) -> bool:
        """False when one is running already."""
        if self.running:
            return False
        self.events, self.running, self._stop = [], True, asyncio.Event()
        self._task = asyncio.create_task(self._run(stability.clamp(seconds)))
        return True

    def stop(self) -> None:
        self._stop.set()

    async def _add(self, event: dict) -> None:
        async with self._changed:
            self.events.append(event)
            self._changed.notify_all()

    async def _run(self, seconds: int) -> None:
        try:
            async for event in self._measure(seconds, self._stop):
                await self._add(event)
            summary = stability.summarize(self.events)
            result = {"type": "result", "summary": summary, "verdict": stability.verdict(summary), "at": time.time()}
        except Exception as e:  # The page says it rather than waiting forever.
            result = {"type": "failed", "message": str(e) or type(e).__name__}
        self.running = False
        await self._add(result)

    async def follow(self) -> AsyncIterator[dict]:
        """Every event of the last run, then the new ones until it ends."""
        sent = 0
        while True:
            async with self._changed:
                while sent >= len(self.events) and self.running:
                    await self._changed.wait()
                fresh, sent = self.events[sent:], len(self.events)
                running = self.running
            for event in fresh:
                yield event
            if not running and sent >= len(self.events):
                return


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


def create_app(
    radar: Radar | None = None,
    join: Callable[..., Awaitable[None]] | None = None,
    runs: StabilityRuns | None = None,
    find_devices: Callable[..., Awaitable[devices.Found]] | None = None,
    cache: devices_cache.DeviceCache | None = None,
    find_key: Callable[[], Awaitable[tuple[devices.Network, str | None]]] | None = None,
) -> Starlette:
    """Tests pass a Radar over a fake scan, a `join` that joins nothing, runs over a fake measure, a listing of fake
    devices, and a cache in a folder of their own with the network it's on."""
    cache = cache or devices_cache.DeviceCache()
    radar = radar or Radar()
    runs = runs or StabilityRuns()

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
        return HTMLResponse(_index(), headers={"cache-control": "no-cache"})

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

    # One listing of the devices at a time; a stability test waits for it, and it for a test (list_devices).
    listing = asyncio.Lock()

    async def stability_start(request: Request) -> Response:
        body = await _json(request)
        if body is None:
            return _problem("Send it as JSON.")
        if listing.locked():
            return _problem("The devices are being listed: start the test in a few seconds.", 409, "listing")
        if not runs.start(int(body.get("seconds") or stability.DEFAULT_SECONDS)):
            return _problem("A stability test is running already.", 409, "running")
        return JSONResponse({"ok": True})

    async def stability_stop(request: Request) -> Response:
        if await _json(request) is None:
            return _problem("Send it as JSON.")
        runs.stop()
        return JSONResponse({"ok": True})

    async def stability_events(request: Request) -> Response:
        """The run's events as Server-Sent Events (lo9i passes them through as they come); the stream ends with it."""

        async def stream() -> AsyncIterator[str]:
            # Something at once, so lo9i sees the answer start before its first-byte limit.
            yield f"event: hello\ndata: {json.dumps({'running': runs.running})}\n\n"
            async for event in runs.follow():
                yield f"data: {json.dumps(event)}\n\n"
            yield "event: end\ndata: {}\n\n"

        headers = {"cache-control": "no-store", "x-accel-buffering": "no"}
        return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)

    async def cached_devices(request: Request) -> Response:
        """The devices kept for the network the Mac is on (devices_cache.py), to show at once while a listing runs:
        {"network_key", "updated", "devices"}, or devices null for a network not listed before."""
        try:
            _, key = await (find_key or devices.network_key)()
        except devices.DevicesError as e:
            return _problem(str(e), 503, "devices")
        entry = cache.network(key) or {}
        return JSONResponse(
            {"network_key": key, "updated": entry.get("updated"), "devices": entry.get("devices")},
            headers={"cache-control": "no-store"},
        )

    async def stream_devices(request: Request) -> Response:
        """The devices as Server-Sent Events: progress (pings done, then names), the devices found so far, and at
        the end all of them, or an error."""

        async def stream() -> AsyncIterator[str]:
            if runs.running:
                message = "A stability test is running: list the devices after it."
                yield f"data: {json.dumps({'type': 'error', 'code': 'testing', 'message': message})}\n\n"
                return
            queue: asyncio.Queue = asyncio.Queue()
            yield f"data: {json.dumps({'type': 'progress', 'phase': 'start'})}\n\n"
            async with listing:

                async def run() -> None:
                    try:
                        found = await (find_devices or devices.list_devices)(queue.put_nowait)
                        final = found.as_dict()
                        # Merged with what was seen on this network before: those not answering now stay, offline.
                        if key := found.router_mac:
                            entry = cache.update(
                                key, final["devices"], subnet=final["subnet"], gateway=final["gateway"]
                            )
                            final |= {"devices": entry["devices"], "updated": entry["updated"]}
                        queue.put_nowait({"type": "devices", "partial": False, **final, "at": time.time()})
                    except devices.DevicesError as e:
                        queue.put_nowait({"type": "error", "code": "devices", "message": str(e)})
                    queue.put_nowait(None)

                task = asyncio.create_task(run())
                try:
                    while (event := await queue.get()) is not None:
                        yield f"data: {json.dumps(event)}\n\n"
                finally:
                    task.cancel()

        headers = {"cache-control": "no-store", "x-accel-buffering": "no"}
        return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)

    return Starlette(
        routes=[
            Route("/api/devices/cached", cached_devices),
            Route("/api/devices/stream", stream_devices),
            Route("/api/stability", stability_start, methods=["POST"]),
            Route("/api/stability/stop", stability_stop, methods=["POST"]),
            Route("/api/stability/events", stability_events),
            Route("/", index),
            Route("/api/state", state),
            Route("/api/connect", connect, methods=["POST"]),
            Route("/api/connect-best", connect_best, methods=["POST"]),
            Mount("/static", _Revalidated(directory=STATIC), name="static"),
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
