"""The Server health page lo9i shows in its web app, and the monitor: lo9i keeps this process running while the
plugin is on (server.yaml's page:), so it's where the checks run every interval and the alerts go out from
(monitor.py). The page shows the last round, the last alert, and Check now. lo9i signs the user in and serves it
under its own path, so its links are relative."""

import argparse
import asyncio
import contextlib
import html
import logging
import os
import socket
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import notify, settings
from ..checks import MARK
from ..monitor import Monitor, State, state_path

_THEME = (Path(__file__).parent / "static" / "theme.js").read_text()


def create_app(monitor: Monitor | None = None, run: bool = True) -> FastAPI:
    s = settings.from_env()
    monitor = monitor or Monitor(State(state_path()), s, lambda text: notify.whatsapp(text, s.whatsapp_to))

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        task = asyncio.create_task(monitor.run()) if run else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/", response_class=HTMLResponse)
    async def page() -> str:
        return _page(monitor)

    @app.post("/check")
    async def check() -> RedirectResponse:
        await monitor.now()
        return RedirectResponse("./", status_code=303)

    return app


def _page(monitor: Monitor) -> str:
    state, s = monitor.state, monitor.settings
    e = html.escape
    report = state.report
    if report is None:
        body = "<p class=muted>No check has run yet. The first one runs half a minute after the plugin starts.</p>"
    else:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(report.checked_at))
        problems = report.problems
        summary = "All good" if not problems else f"{len(problems)} problem{'s' * (len(problems) > 1)}"
        cls = "ok" if not problems else max((c.level for c in problems), key=["warn", "crit"].index)
        body = f"<p class='summary {cls}'>{e(summary)} <span class=muted>· checked {e(when)}</span></p>"
        for scope in dict.fromkeys(c.scope for c in report.checks):
            rows = "".join(
                f"<tr class={c.level}><td>{MARK[c.level]}</td><td>{e(c.label)}</td><td>{e(c.value)}</td>"
                f"<td class=muted>{e(c.note)}</td></tr>"
                for c in report.checks
                if c.scope == scope
            )
            title = {"sites": "Sites", "domains": "Domains"}.get(scope, scope)
            extra = ""
            if scope in report.slow_queries:
                extra = f"<p class=muted>MySQL slow queries since it started: {report.slow_queries[scope]}</p>"
            body += f"<section><h2>{e(title)}</h2><table>{rows}</table>{extra}</section>"
    alert = state.alert
    if alert:
        at = time.strftime("%Y-%m-%d %H:%M", time.localtime(alert.get("at", 0)))
        if alert.get("error"):
            status = f"<span class=crit>not sent: {e(alert['error'])}</span>"
        else:
            status = f"sent to {e(alert.get('to', ''))}"
        body += (
            f"<section><h2>Last alert</h2><p class=muted>{e(at)}, {status}</p><pre>{e(alert['text'])}</pre></section>"
        )
    hosts = ", ".join(s.hosts)
    sites = "listed in its settings" if s.sites else "found in each host's Apache"
    return f"""<!doctype html>
<html><head><meta charset=utf-8><meta name=viewport content="width=device-width, initial-scale=1">
<meta http-equiv=refresh content=60><title>Server health</title><script>{_THEME}</script><style>{_STYLE}</style></head>
<body><header><h1>Server health</h1><form method=post action=check><button>Check now</button></form></header>
<p class=muted>{e(hosts)} every {s.interval_minutes:g} min; sites {sites}. Alerts on WhatsApp when something changes.
Settings: this plugin's details in Plugins.</p>
{body}</body></html>"""


_STYLE = """
:root { color-scheme: dark; --bg: #16171a; --fg: #e6e6e6; --muted: #8b8f98; --line: #2a2c31; --ok: #3fb950;
  --warn: #d29922; --crit: #f85149; }
:root[data-theme=light] { color-scheme: light; --bg: #fff; --fg: #1f2328; --muted: #656d76; --line: #e5e7eb; }
body { background: var(--bg); color: var(--fg); font: 14px/1.5 system-ui, sans-serif; margin: 0 auto;
  padding: 16px 24px; max-width: 900px; }
header { display: flex; align-items: center; justify-content: space-between; }
h1 { font-size: 20px; margin: 0; } h2 { font-size: 15px; margin: 20px 0 6px; }
button { background: var(--line); color: var(--fg); border: 0; border-radius: 6px; padding: 6px 12px; cursor: pointer; }
table { border-collapse: collapse; width: 100%; } td { padding: 4px 8px; border-bottom: 1px solid var(--line); }
td:first-child { width: 24px; } .muted { color: var(--muted); } .summary { font-size: 16px; font-weight: 600; }
.summary.ok { color: var(--ok); } .summary.warn, span.warn { color: var(--warn); }
.summary.crit, span.crit { color: var(--crit); }
pre { background: var(--line); padding: 8px 12px; border-radius: 6px; white-space: pre-wrap; }
"""


def main() -> None:
    parser = argparse.ArgumentParser(prog="server-health-web")
    parser.add_argument("--socket", required=True, help="Unix socket to listen on")
    args = parser.parse_args()

    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    # httpx logs every request at INFO.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    sock = listen(args.socket)  # Kept referenced: closing it would close the fd uvicorn serves.
    uvicorn.run(create_app(), fd=sock.fileno())


def listen(path: str) -> socket.socket:
    """A Unix socket only this user can connect to. The page has no login, so other users on the computer must not
    reach it (uvicorn's own `uds` makes the socket world-writable)."""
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
