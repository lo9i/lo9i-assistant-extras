"""Web UI: the Hosts page (a table of the plugin's hosts, each checked as the page loads, added, changed,
deleted and imported from the SSH config there, with its tunnels, which are switched on and off and added
there too, and its health) and a terminal page per host (xterm.js over a WebSocket, terminal.py) with the host's
tunnels and health beside it. This process runs the tunnels (tunnels.py), so they stop with it, and the health
monitor (health/monitor.py), which checks the watched hosts every few minutes and alerts by Telegram and email.
lo9i starts it (see server.yaml) and shows it in its web app:

    HOSTS_DB=/path/hosts.db LO9I_DATA_KEY=… hosts-web --socket /path/web.sock

It listens only on a Unix socket that only lo9i's daemon reaches, so it has no login: the daemon lets only
the user's paired devices through, the terminal's WebSocket too. The daemon serves it under a path
(/hosts/) and says which in X-Forwarded-Prefix; pages link relative to it (<base> in base.html). The
assistant's tools (mcp_server.py) reach the tunnels as JSON under /api/ on the same socket, and add and delete
them there too.
"""

import argparse
import asyncio
import contextlib
import hashlib
import json
import logging
import os
import posixpath
import re
import socket
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode

from fastapi import FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import connect, db, details, files, service, tunnels
from ..db import DuplicateHostError, DuplicateTunnelError
from ..details import InvalidHostError
from ..errors import ConnectError, LockedError
from ..health import expiry, migrate, notify
from ..health import settings as health_settings
from ..health.checks import Check
from ..health.monitor import Monitor, Report, State, delivered, state_path
from ..herdr import ATTACH, Herdr, HerdrError, Probe
from ..service import Host, UnknownHostError, UnknownTunnelError
from ..ssh import OpenSsh, Ssh, terminal_command
from ..tunnels import InvalidTunnelError, Status, Tunnel, Tunnels
from .terminal import Terminal, bridge

HERE = Path(__file__).parent
# What the daemon may send as X-Forwarded-Prefix: path segments, like /hosts.
PREFIX = re.compile(r"^(/[A-Za-z0-9_-]+)*$")
# The terminal's size until the browser says.
_COLS, _ROWS = 120, 40


def asset_url(name: str) -> str:
    """A static file's URL with a hash of its content, so a browser fetches it again after an update
    changes it instead of using its cached copy."""
    digest = hashlib.sha256((HERE / "static" / name).read_bytes()).hexdigest()[:10]
    return f"static/{name}?v={digest}"


def ago(moment: str | None) -> str:
    if not moment:
        return "Never"
    seconds = (datetime.now(UTC) - datetime.fromisoformat(moment)).total_seconds()
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            n = int(seconds // size)
            return f"{n} {unit}{'' if n == 1 else 's'} ago"
    return "Just now"


templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals |= {"asset": asset_url}
templates.env.filters["ago"] = ago


def _render(request: Request, template: str, **ctx: Any) -> HTMLResponse:
    return templates.TemplateResponse(request, template, ctx)


def _herdr(request: Request) -> Herdr:
    return request.app.state.herdr


def _tunnels(request: Request) -> Tunnels:
    return request.app.state.tunnels


def _hosts_routes(app: FastAPI) -> None:
    @app.get("/", response_class=HTMLResponse)
    async def hosts(request: Request, hidden: bool = False, host: str = "") -> HTMLResponse:
        """The table at once, each host with what checking it found last, and the host picked (`host`, else the
        first) on the right; the page checks them again over /statuses as soon as it shows."""
        every = await service.all_hosts()
        shown = every if hidden else [h for h in every if not h.hidden]
        hidden_count = sum(1 for h in every if h.hidden)
        tunnels_of = await _tunnels_by_host(request)
        selected = next((h for h in shown if h.name == host), shown[0] if shown else None)
        return _render(
            request, "hosts.html", hosts=shown, hidden_count=hidden_count, showing_hidden=hidden, tunnels_of=tunnels_of,
            probes=request.app.state.probes, selected=selected,
        )  # fmt: skip

    @app.get("/open/{name}")
    async def open_host(request: Request, name: str) -> Response:
        """The page with the host picked: where lo9i's sidebar opens it (mcp_server.py's page_items), with the theme
        and language it asks for kept."""
        asked = urlencode({**request.query_params, "host": name})
        return RedirectResponse(f"{request.scope.get('root_path', '')}/?{asked}", 303)

    @app.post("/hosts/{name}/used", status_code=204)
    async def used(name: str) -> None:
        """The user opened it (items.js)."""
        await service.host(name)
        await service.used(name)

    @app.get("/hosts/{name}/details", response_class=HTMLResponse)
    async def details(request: Request, name: str) -> HTMLResponse:
        """The host picked in the table, with what checking it found last."""
        probe = request.app.state.probes.get(name)
        return _render(request, "_details.html", h=await service.host(name), probe=probe)

    @app.websocket("/statuses")
    async def statuses(websocket: WebSocket, hidden: bool = False) -> None:
        """Each shown host's row again as checking it ends, the quickest first. Over one connection: a request
        per row would wait for the browser's few connections per site, behind the hosts that don't answer."""
        await websocket.accept()
        every = await service.all_hosts()
        checks = [asyncio.create_task(_checked(websocket.app, h)) for h in every if hidden or not h.hidden]
        try:
            for check in asyncio.as_completed(checks):
                name, html = await check
                await websocket.send_json({"host": name, "html": html})
            await websocket.close()
        except WebSocketDisconnect:
            pass
        finally:
            for check in checks:
                check.cancel()

    @app.get("/hosts/{name}/row", response_class=HTMLResponse)
    async def row(request: Request, name: str) -> HTMLResponse:
        """A host's row with what checking it found: whether it answers, and its Herdr session."""
        host = await service.host(name)
        probe = await _probe(request.app, name)
        return _render(request, "_row.html", h=host, probe=probe, items=await _items(request, name))

    @app.post("/hosts/{name}/hide")
    async def hide(name: str) -> Response:
        await service.set_hidden(name, True)
        return Response(headers={"HX-Refresh": "true"})

    @app.post("/hosts/{name}/show")
    async def show(name: str) -> Response:
        await service.set_hidden(name, False)
        return Response(headers={"HX-Refresh": "true"})


def _host_form_routes(app: FastAPI) -> None:
    """Adding, changing and deleting hosts, and importing the SSH config's again (htmx): the form comes into the
    hosts page's dialog, and once saved the page loads again with the host picked, saying so."""

    @app.get("/new-host", response_class=HTMLResponse)
    async def new_host(request: Request) -> HTMLResponse:
        return _host_form(request, None, {}, {}, False)

    @app.post("/new-host")
    async def add_host(request: Request) -> Response:
        return await _save_host(request, None)

    @app.get("/hosts/{name}/edit", response_class=HTMLResponse)
    async def edit_host(request: Request, name: str) -> HTMLResponse:
        await service.host(name)
        found = await service.details(name)
        values = {
            "name": name, "hostname": found.hostname, "user": found.user, "port": found.port,
            "identity_file": found.identity_file, "options": details.options_text(found.options),
        }  # fmt: skip
        return _host_form(request, name, values, {}, bool(found.password))

    @app.post("/hosts/{name}")
    async def change_host(request: Request, name: str) -> Response:
        await service.host(name)
        return await _save_host(request, name)

    @app.delete("/hosts/{name}")
    async def delete_host(request: Request, name: str) -> Response:
        await service.host(name)
        for t in await service.tunnels(name):
            await _tunnels(request).stop(t.id)
        await service.delete_host(name)
        return _reload(f"{name} is deleted, with its tunnels.", "")

    @app.post("/import")
    async def reimport() -> Response:
        """The SSH config's hosts the list doesn't have; the ones it has stay as they are."""
        added = await service.reimport()
        if not added:
            return _toast("Every host in your SSH config is here already. Nothing changed.")
        names = ", ".join(added[:5]) + (f" and {len(added) - 5} more" if len(added) > 5 else "")
        return _reload(f"Added from your SSH config: {names}.", added[0])


def _host_form(
    request: Request, editing: str | None, values: dict[str, Any], errors: dict[str, str], has_password: bool
) -> HTMLResponse:
    return _render(request, "_host_form.html", editing=editing, values=values, errors=errors, has_password=has_password)


async def _save_host(request: Request, editing: str | None) -> Response:
    """Saves the form's host and has the page load again with it, or answers the form again with what to change.
    Changing a host leaves its saved password unless one is typed, or the user asks to remove it; its tunnels that
    are on connect again as it is now. The password typed never comes back in the form."""
    body = (await request.body()).decode(errors="replace")
    values = {key: found[-1] for key, found in parse_qs(body, keep_blank_values=True).items()}
    saved = await service.details(editing) if editing else None
    try:
        name, found = details.parse(
            values.get("name", ""), values.get("hostname", ""), values.get("user", ""), values.get("port", ""),
            values.get("identity_file", ""), values.get("options", ""), values.get("password", ""),
        )  # fmt: skip
        if saved is not None and editing is not None:
            if not found.password and not values.get("remove_password"):
                found = replace(found, password=saved.password)
            await service.change_host(editing, name, found)
            request.app.state.probes.pop(editing, None)
            request.app.state.probes.pop(name, None)
            for t in await service.tunnels(name):
                await _tunnels(request).restart(t)
        else:
            await service.add_host(name, found)
            request.app.state.probes.pop(name, None)
    except InvalidHostError as e:
        errors = e.errors
    except DuplicateHostError as e:
        errors = {"name": str(e)}
    else:
        return _reload(f"{name} is saved.", name)
    values.pop("password", None)
    return _host_form(request, editing, values, errors, bool(saved and saved.password))


def _reload(message: str, host: str) -> Response:
    """Has the hosts page load again, with `host` picked ("" for the first), and say `message` (base.html)."""
    return Response(headers={"HX-Trigger": json.dumps({"hosts-reload": {"message": message, "host": host}})})


def _toast(message: str) -> Response:
    """Has the page say `message`, changing nothing else (base.html)."""
    return Response(headers={"HX-Trigger": json.dumps({"toast": {"message": message}})})


def _terminal_routes(app: FastAPI, command: Callable[[str, list[str]], list[str]]) -> None:
    @app.get("/hosts/{name}", response_class=HTMLResponse)
    async def terminal_page(request: Request, name: str) -> HTMLResponse:
        return _render(request, "terminal.html", h=await service.host(name))

    @app.websocket("/hosts/{name}/install")
    async def install_herdr(websocket: WebSocket, name: str) -> None:
        """Installs Herdr on the host, from the terminal page's button. A WebSocket, since a download can
        take longer than lo9i waits for a request; it answers {"ok", "message"} once done."""
        if not await _known(websocket, name):
            return
        await websocket.accept()
        try:
            await websocket.app.state.herdr.install(name)
            answer = {"ok": True, "message": f"Herdr is installed on {name}."}
        except HerdrError as e:
            answer = {"ok": False, "message": str(e)}
        await websocket.send_json(answer)
        await websocket.close()

    @app.websocket("/hosts/{name}/terminal")
    async def terminal(websocket: WebSocket, name: str, cols: int = _COLS, rows: int = _ROWS) -> None:
        """ssh with a config written for this connection (connect.py), deleted when it ends."""
        if not await _known(websocket, name):
            return
        await websocket.accept()
        try:
            async with connect.session(name) as c:
                try:
                    attached = await Terminal.start(command(name, c.options), cols, rows, c.env)
                except OSError as e:
                    await _end_terminal(websocket, f"This computer couldn't start ssh: {e.strerror or e}.")
                    return
                await bridge(websocket, attached, name, lambda: service.connected(name))
        except (UnknownHostError, LockedError, ConnectError) as e:
            await _end_terminal(websocket, str(e))


async def _end_terminal(websocket: WebSocket, message: str) -> None:
    """The terminal couldn't start: the page says why, and doesn't try again."""
    await websocket.send_json({"type": "ended", "reason": "failed", "message": message})
    await websocket.close()


def _tunnel_routes(app: FastAPI) -> None:
    """The tunnels (htmx): the terminal page's panel and the hosts table's cell, each with the host's tunnels
    and their switches, and a form to add or change one (in the panel, or in the hosts page's dialog)."""

    @app.get("/hosts/{name}/tunnels", response_class=HTMLResponse)
    async def tunnel_list(request: Request, name: str) -> HTMLResponse:
        return await _tunnel_list(request, name)

    @app.get("/hosts/{name}/tunnels/cell", response_class=HTMLResponse)
    async def tunnel_cell(request: Request, name: str) -> HTMLResponse:
        """The host's tunnels in its row of the hosts table, with their switches."""
        return _render(request, "_tunnel_cell.html", h=await service.host(name), items=await _items(request, name))

    @app.get("/tunnels/new", response_class=HTMLResponse)
    async def new_tunnel_anywhere(request: Request) -> HTMLResponse:
        """The form with the host to pick first: the hosts page's New tunnel."""
        values = {"kind": "local", "target_host": "localhost"}
        return _render(
            request, "_tunnel_form.html", h=None, hosts=await _shown_hosts(), editing=None, values=values, errors={}
        )

    @app.post("/tunnels")
    async def add_tunnel_anywhere(request: Request) -> Response:
        hosts = await _shown_hosts()
        body = (await request.body()).decode(errors="replace")
        picked = (parse_qs(body).get("host") or [""])[-1]
        if picked not in {h.name for h in hosts}:
            values = {key: found[-1] for key, found in parse_qs(body, keep_blank_values=True).items()}
            errors = {"host": "Pick the host it goes through."}
            return _render(
                request, "_tunnel_form.html", h=None, hosts=hosts, editing=None, values=values, errors=errors
            )
        return await _save_tunnel(request, picked, None, hosts)

    @app.get("/hosts/{name}/tunnels/new", response_class=HTMLResponse)
    async def new_tunnel(request: Request, name: str) -> HTMLResponse:
        values = {"kind": "local", "target_host": "localhost"}
        return _render(request, "_tunnel_form.html", h=await service.host(name), editing=None, values=values, errors={})

    @app.get("/hosts/{name}/tunnels/{tunnel_id}/edit", response_class=HTMLResponse)
    async def edit_tunnel(request: Request, name: str, tunnel_id: int) -> HTMLResponse:
        t = await service.tunnel(name, tunnel_id)
        values = {
            "name": t.name, "kind": t.kind, "listen_port": t.listen_port, "target_host": t.target_host or "localhost",
            "target_port": t.target_port or "",
        }  # fmt: skip
        return _render(request, "_tunnel_form.html", h=await service.host(name), editing=t, values=values, errors={})

    @app.post("/hosts/{name}/tunnels")
    async def add_tunnel(request: Request, name: str) -> Response:
        return await _save_tunnel(request, name, None)

    @app.post("/hosts/{name}/tunnels/{tunnel_id}")
    async def change_tunnel(request: Request, name: str, tunnel_id: int) -> Response:
        return await _save_tunnel(request, name, await service.tunnel(name, tunnel_id))

    @app.post("/hosts/{name}/tunnels/{tunnel_id}/start", response_class=HTMLResponse)
    async def start_tunnel(request: Request, name: str, tunnel_id: int) -> HTMLResponse:
        await _tunnels(request).start(await service.tunnel(name, tunnel_id))
        return _changed(await _tunnel_list(request, name))

    @app.post("/hosts/{name}/tunnels/{tunnel_id}/stop", response_class=HTMLResponse)
    async def stop_tunnel(request: Request, name: str, tunnel_id: int) -> HTMLResponse:
        await service.tunnel(name, tunnel_id)
        await _tunnels(request).stop(tunnel_id)
        return _changed(await _tunnel_list(request, name))

    @app.delete("/hosts/{name}/tunnels/{tunnel_id}", response_class=HTMLResponse)
    async def delete_tunnel(request: Request, name: str, tunnel_id: int) -> HTMLResponse:
        await service.tunnel(name, tunnel_id)
        await _tunnels(request).stop(tunnel_id)
        await service.delete_tunnel(tunnel_id)
        return _changed(await _tunnel_list(request, name))


async def _tunnel_list(request: Request, name: str) -> HTMLResponse:
    h = await service.host(name)
    return _render(request, "_tunnels.html", h=h, items=await _items(request, name))


async def _items(request: Request, name: str) -> list[tuple[Tunnel, Status]]:
    return await _items_of(_tunnels(request), name)


async def _items_of(running: Tunnels, name: str) -> list[tuple[Tunnel, Status]]:
    """The host's tunnels, each with how it's doing."""
    return [(t, running.status(t.id)) for t in await service.tunnels(name)]


async def _probe(app: FastAPI, name: str) -> Probe:
    """Checks the host, and keeps what it found for the table's next load (app.state.probes)."""
    probe = await app.state.herdr.probe(name)
    app.state.probes[name] = probe
    return probe


async def _checked(app: FastAPI, host: Host) -> tuple[str, str]:
    """The host's name and its row, checked."""
    probe = await _probe(app, host.name)
    items = await _items_of(app.state.tunnels, host.name)
    return host.name, templates.env.get_template("_row.html").render(h=host, probe=probe, items=items)


async def _tunnels_by_host(request: Request) -> dict[str, list[tuple[Tunnel, Status]]]:
    found: dict[str, list[tuple[Tunnel, Status]]] = {}
    for t in await service.tunnels():
        found.setdefault(t.host, []).append((t, _tunnels(request).status(t.id)))
    return found


def _changed(response: HTMLResponse) -> HTMLResponse:
    """Tells whatever shows the tunnels to read them again: the hosts table's cells switch them without
    taking the answer, which is the terminal page's list."""
    response.headers["HX-Trigger"] = "tunnels-changed"
    return response


async def _save_tunnel(
    request: Request, name: str, editing: Tunnel | None, choosing: list[Host] | None = None
) -> Response:
    """Saves the form's tunnel and has the list show it, or answers the form again with what to change.
    A tunnel that's on runs again as changed. `choosing`: the hosts the form offers, when it has the host
    picked in it (the hosts page's New tunnel)."""
    host = await service.host(name)
    body = (await request.body()).decode(errors="replace")
    values = {key: found[-1] for key, found in parse_qs(body, keep_blank_values=True).items()}
    try:
        typed = tunnels.parse(
            name, values.get("name", ""), values.get("kind", ""), values.get("listen_port"),
            values.get("target_host", ""), values.get("target_port"), editing.id if editing else None,
        )  # fmt: skip
        saved = await service.save_tunnel(typed)
    except InvalidTunnelError as e:
        errors = e.errors
    except DuplicateTunnelError as e:
        errors = {"name": str(e)}
    else:
        await _tunnels(request).restart(saved)
        return Response(headers={"HX-Trigger": "tunnels-changed"})
    shown = None if choosing else host
    return _render(request, "_tunnel_form.html", h=shown, hosts=choosing, editing=editing, values=values, errors=errors)


async def _shown_hosts() -> list[Host]:
    """The hosts the table shows: not the hidden ones."""
    return [h for h in await service.all_hosts() if not h.hidden]


def _health_routes(app: FastAPI) -> None:
    """A host's health card (_health.html): on the hosts page under its details, and beside its terminal."""

    @app.get("/hosts/{name}/health", response_class=HTMLResponse)
    async def health(request: Request, name: str) -> HTMLResponse:
        return _health(request, await service.host(name))

    @app.post("/hosts/{name}/health/monitoring", response_class=HTMLResponse)
    async def monitoring(request: Request, name: str, on: bool) -> HTMLResponse:
        """Its switch. Turned on, it's checked at once, in the background; the card shows it in a minute."""
        await service.set_monitored(name, on)
        if on:
            task = asyncio.create_task(_monitor(request).now())
            request.app.state.background.add(task)
            task.add_done_callback(request.app.state.background.discard)
        return _health(request, await service.host(name))

    @app.post("/hosts/{name}/health/check", response_class=HTMLResponse)
    async def check_now(request: Request, name: str) -> HTMLResponse:
        """A round now, of every watched host, alerting as the monitor's own would."""
        await _monitor(request).now()
        return _health(request, await service.host(name))


def _files_routes(app: FastAPI) -> None:
    """The Files panel beside a host's terminal (files.js): this Mac's files and the host's, as JSON. `side` is
    local or host; a path may be empty for the home folder. A problem answers 400 in plain words, what a copy
    would replace 409 with its names."""

    def side(request: Request, name: str, which: str) -> Callable[[Callable[[files.Files], Any]], Any]:
        """Runs a call with that side's files, in a thread: the host's on the panel's connection to it."""
        if which == files.LOCAL:
            local = request.app.state.local_files()
            return lambda call: asyncio.to_thread(call, local)
        if which == files.HOST:
            return lambda call: request.app.state.file_sessions.run(name, call)
        raise files.FilesError("The side is local or host.")

    @app.get("/hosts/{name}/files")
    async def listing(request: Request, name: str, side_: str = Query("local", alias="side"), path: str = "") -> Any:
        await service.host(name)
        folder, entries = await side(request, name, side_)(lambda f: f.list_folder(path))
        parent = posixpath.dirname(folder) if folder != "/" else None
        return {"side": side_, "path": folder, "parent": parent, "entries": [e.to_dict() for e in entries]}

    @app.post("/hosts/{name}/files/folder")
    async def new_folder(request: Request, name: str) -> Any:
        """{side, path}: makes the folder."""
        await service.host(name)
        asked = await request.json()
        return {"path": await side(request, name, asked.get("side", ""))(lambda f: f.make_folder(asked["path"]))}

    @app.post("/hosts/{name}/files/rename")
    async def rename(request: Request, name: str) -> Any:
        """{side, path, name}: a new name in the same folder."""
        await service.host(name)
        asked = await request.json()
        run = side(request, name, asked.get("side", ""))
        return {"path": await run(lambda f: f.rename(asked["path"], str(asked.get("name", "")).strip()))}

    @app.post("/hosts/{name}/files/delete")
    async def delete(request: Request, name: str) -> Any:
        """{side, paths}: each with everything in it."""
        await service.host(name)
        asked = await request.json()
        paths = [str(p) for p in asked.get("paths", [])]

        def gone(f: files.Files) -> int:
            for p in paths:
                f.delete(p)
            return len(paths)

        return {"deleted": await side(request, name, asked.get("side", ""))(gone)}

    @app.post("/hosts/{name}/files/copy")
    async def copy(request: Request, name: str) -> Any:
        """{direction: upload or download, paths, destination, overwrite}: starts the copy and answers with it, to
        follow at /files/copies/{id}. Without overwrite, what's there already answers 409 first."""
        await service.host(name)
        asked = await request.json()
        direction, paths = asked.get("direction", ""), [str(p) for p in asked.get("paths", [])]
        destination, overwrite = str(asked.get("destination", "")), bool(asked.get("overwrite"))
        if not paths:
            raise files.FilesError("Pick what to copy first.")
        if not overwrite:
            local = request.app.state.local_files()

            def check(r: files.Files) -> list[str]:
                source, target = files.sides(direction, local, r)
                return files.conflicts(source, target, paths, destination)

            found = await request.app.state.file_sessions.run(name, check)
            if found:
                raise files.ConflictError(found)
        job = request.app.state.file_jobs.start(name, direction, paths, destination, overwrite)
        return job.to_dict()

    @app.get("/hosts/{name}/files/copies/{job_id}")
    async def copying(request: Request, name: str, job_id: str) -> Any:
        job = request.app.state.file_jobs.get(job_id)
        if job is None or job.host != name:
            return Response("That copy isn't known here any more.", status_code=404, media_type="text/plain")
        return job.to_dict()

    @app.post("/hosts/{name}/files/copies/{job_id}/cancel")
    async def cancel(request: Request, name: str, job_id: str) -> Any:
        job = request.app.state.file_jobs.get(job_id)
        if job is None or job.host != name:
            return Response("That copy isn't known here any more.", status_code=404, media_type="text/plain")
        request.app.state.file_jobs.cancel(job_id)
        return job.to_dict()


def _ask_routes(app: FastAPI) -> None:
    @app.get("/hosts/{name}/ask-context", response_class=PlainTextResponse)
    async def ask_context(request: Request, name: str) -> str:
        """What the page knows of the host, for lo9i's Ask card (ask.js, lo9i's docs/ask-card.md): sent with a
        question as the page's context, so the assistant knows which host is meant and what its last check found."""
        h = await service.host(name)
        return ask_context_text(h, request.app.state.probes.get(name), _monitor(request))


# lo9i sends at most this much of a page's context.
_CONTEXT_CHARS = 4000


def ask_context_text(h: Host, probe: Probe | None, monitor: Monitor) -> str:
    lines = [f"The host picked on the Hosts page: {h.name} ({h.address or 'no address'})."]
    if probe is not None:
        lines.append(f"It {'answers' if probe.reachable else 'does not answer'} now" + (
            f": {probe.problem}" if probe.problem else "."))  # fmt: skip
    report, s = monitor.state.report, monitor.settings
    if not h.monitored:
        lines.append("Its health monitoring is off (its switch on the Hosts page); check_health can check it now.")
    elif report is None:
        lines.append("Its health monitoring is on; no check has run yet.")
    else:
        when = datetime.fromtimestamp(report.checked_at).strftime("%Y-%m-%d %H:%M")
        lines.append(f"Its health monitoring is on, every {s.interval_minutes:g} min; last check {when}.")
        groups, problems = _host_health(report, h.name, s)
        lines.append("Problems: " + ("; ".join(c.line() for c in problems) if problems else "none."))
        for title, rows in groups:
            if rows:
                lines.append(f"{title}: " + "; ".join(_short(c) for c in rows))
        if alert := monitor.state.alert:
            sent, failed = delivered(alert)
            how = "; ".join(
                ([f"sent on {', '.join(sent)}"] if sent else []) + [f"not sent on {c} ({why})" for c, why in failed]
            )
            text = " / ".join(alert.get("text", "").splitlines()[1:])
            lines.append(f"Last alert, {how or 'sent nowhere'}: {text}")
    text = "\n".join(lines)
    return text if len(text) <= _CONTEXT_CHARS else text[: _CONTEXT_CHARS - 1] + "…"


def _short(c: Check) -> str:
    level = "" if c.level == "ok" else f" [{c.level}]"
    return f"{c.label} {c.value}{level}" + (f" ({c.note})" if c.note else "")


def _monitor(request: Request) -> Monitor:
    return request.app.state.monitor


def _health(request: Request, h: Host) -> HTMLResponse:
    monitor = _monitor(request)
    report, alert = monitor.state.report, monitor.state.alert
    groups, problems = _host_health(report, h.name, monitor.settings) if report and h.monitored else ([], [])
    checked = ago(datetime.fromtimestamp(report.checked_at, UTC).isoformat()).lower() if report else ""
    shown_alert = None
    if alert:
        when = ago(datetime.fromtimestamp(alert.get("at", 0), UTC).isoformat()).lower()
        sent, failed = delivered(alert)
        shown_alert = {"when": when, "sent": sent, "failed": failed}
    return _render(
        request, "_health.html", h=h, groups=groups, problems=problems, checked=checked,
        every=f"{monitor.settings.interval_minutes:g}", alert=shown_alert,
    )  # fmt: skip


def _host_health(report: Report, name: str, s: health_settings.Settings) -> tuple[list, list[Check]]:
    """What the report found on the host, in groups (server, sites, expiry), and its problems. Its sites are the
    ones found in its Apache, or the ones in the settings; its domains are theirs."""
    urls = list(s.sites) or report.discovered.get(name, [])
    scopes = {name, "sites"}
    domains = {f"domains:domain:{d}" for d in expiry.domains(urls)}
    mine = [c for c in report.checks if c.scope in scopes or c.key in domains]
    server = [c for c in mine if c.scope == name and ":site:" not in c.key and ":cert:" not in c.key]
    sites = [c for c in mine if ":site:" in c.key]
    expiries = [c for c in mine if ":cert:" in c.key or ":domain:" in c.key]
    problems = [c for c in mine if c.level in ("warn", "crit")]
    return [("Server", server), ("Sites", sites), ("Expiry", expiries)], problems


def _api_routes(app: FastAPI) -> None:
    """The tunnels as JSON, for the assistant's tools (mcp_server.py): this process runs them, so the tools
    add, start, stop and delete them here."""

    @app.get("/api/tunnels")
    async def api_tunnels(request: Request) -> JSONResponse:
        return JSONResponse([described(t, _tunnels(request).status(t.id)) for t in await service.tunnels()])

    @app.post("/api/hosts/{name}/tunnels")
    async def api_add(request: Request, name: str) -> Response:
        """A tunnel through the host, from {name, type, listen_port, target_host, target_port, start}, checked as
        the form's are, and on a port no other tunnel listens on in the same place; switched on if `start`.
        Answers 400 with what to change, by field."""
        await service.host(name)
        asked = await request.json()
        try:
            typed = tunnels.parse(
                name, asked.get("name", ""), asked.get("type", ""), asked.get("listen_port"),
                asked.get("target_host") or "", asked.get("target_port"),
            )  # fmt: skip
            tunnels.check_port(typed, await service.tunnels())
            saved = await service.save_tunnel(typed)
        except InvalidTunnelError as e:
            fields = {"kind": "type"}
            wrong = "; ".join(f"{fields.get(field, field)}: {message}" for field, message in e.errors.items())
            return Response(wrong, status_code=400, media_type="text/plain")
        except DuplicateTunnelError as e:
            return Response(str(e), status_code=400, media_type="text/plain")
        status = await _tunnels(request).start(saved) if asked.get("start") else _tunnels(request).status(saved.id)
        return JSONResponse(described(saved, status))

    @app.delete("/api/hosts/{name}/tunnels/{tunnel_id}")
    async def api_delete(request: Request, name: str, tunnel_id: int) -> JSONResponse:
        """As the page's delete: stopped first. Answers with the tunnel as it was."""
        t = await service.tunnel(name, tunnel_id)
        await _tunnels(request).stop(tunnel_id)
        await service.delete_tunnel(tunnel_id)
        return JSONResponse(described(t, tunnels.STOPPED) | {"deleted": True})

    @app.post("/api/hosts/{name}/tunnels/{tunnel_id}/start")
    async def api_start(request: Request, name: str, tunnel_id: int) -> JSONResponse:
        t = await service.tunnel(name, tunnel_id)
        return JSONResponse(described(t, await _tunnels(request).start(t)))

    @app.post("/api/hosts/{name}/tunnels/{tunnel_id}/stop")
    async def api_stop(request: Request, name: str, tunnel_id: int) -> JSONResponse:
        t = await service.tunnel(name, tunnel_id)
        await _tunnels(request).stop(tunnel_id)
        return JSONResponse(described(t, _tunnels(request).status(tunnel_id)))


def described(t: Tunnel, status: Status) -> dict[str, Any]:
    """A tunnel and how it's doing, for the assistant."""
    out: dict[str, Any] = {
        "id": t.id, "host": t.host, "name": t.name, "type": t.kind, "listen_port": t.listen_port,
        "description": t.describe(), "state": status.state,
    }  # fmt: skip
    if t.kind != "socks":
        out |= {"target_host": t.target_host, "target_port": t.target_port}
    if status.message:
        out["message"] = status.message
    return out


async def _known(websocket: WebSocket, name: str) -> bool:
    """Whether the list has the host; if not, or it can't be read, the connection is refused."""
    try:
        await service.host(name)
    except (UnknownHostError, LockedError):
        await websocket.close(1008, f"No host named {name}.")
        return False
    return True


class ForwardedPrefix:
    """Takes the path the daemon serves this under from X-Forwarded-Prefix (the daemon strips it from the
    request path), so pages can link to it. WebSockets come with it too."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket"):
            prefix = dict(scope["headers"]).get(b"x-forwarded-prefix", b"").decode("latin-1")
            if prefix and PREFIX.match(prefix):
                # ASGI's path includes root_path; static files (and url_for) count on it.
                scope = {
                    **scope,
                    "root_path": prefix,
                    "path": prefix + scope["path"],
                    "raw_path": prefix.encode() + scope.get("raw_path", scope["path"].encode()),
                }
        await self.app(scope, receive, send)


def attach_command(name: str, options: list[str]) -> list[str]:
    """ssh to the host, attached to lo9i's Herdr session there. `options`: the connection's (connect.py)."""
    return terminal_command(name, ATTACH, options)


def create_app(
    herdr: Herdr | None = None,
    command: Callable[[str, list[str]], list[str]] = attach_command,
    running: Tunnels | None = None,
    monitor: Monitor | None = None,
    watch: bool = True,
    local_files: Callable[[], files.Files] = files.Local,
) -> FastAPI:
    """Tests pass a Herdr over a fake ssh, a local command for the terminal, tunnels over a fake ssh, a health
    monitor of their own, which doesn't run on its own (`watch`), and a home folder of their own for this Mac's
    files."""

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        watching = None
        if watch:
            await _import_health()
            # The monitor read its state before: what was brought in is its state now, so nothing is told again.
            app.state.monitor.state.reload()
            watching = asyncio.create_task(app.state.monitor.run())
        # No tunnel outlives the page: lo9i stopping it (or the daemon stopping) stops them all.
        try:
            yield
        finally:
            if watching is not None:
                watching.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await watching
            await app.state.tunnels.stop_all()
            await app.state.file_jobs.stop_all()
            await app.state.file_sessions.close_all()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.herdr = herdr or Herdr(OpenSsh())
    app.state.tunnels = running or Tunnels()
    # What checking each host found last, by name: the table shows it at once while it checks them again.
    app.state.probes = {}
    app.state.monitor = monitor or _new_monitor(OpenSsh())
    # Rounds started by a host's switch, kept until they end.
    app.state.background = set()
    # The Files panel's: its connection to each host, its copies, and this Mac's side.
    app.state.file_sessions = files.Sessions()
    app.state.file_jobs = files.Jobs(local=local_files)
    app.state.local_files = local_files

    @app.exception_handler(UnknownHostError)
    @app.exception_handler(UnknownTunnelError)
    async def unknown(request: Request, exc: Exception) -> Response:
        return Response(str(exc), status_code=404, media_type="text/plain")

    @app.exception_handler(files.ConflictError)
    async def conflict(request: Request, exc: files.ConflictError) -> Response:
        return JSONResponse({"error": str(exc), "names": exc.names}, status_code=409)

    @app.exception_handler(files.FilesError)
    async def files_problem(request: Request, exc: Exception) -> Response:
        return Response(str(exc), status_code=400, media_type="text/plain")

    @app.exception_handler(LockedError)
    async def locked(request: Request, exc: Exception) -> Response:
        """The hosts can't be read: the page says why in its place, an htmx request in the page's notice."""
        if request.headers.get("hx-request"):
            return Response(str(exc), status_code=503, media_type="text/plain")
        page = _render(request, "locked.html", message=str(exc))
        page.status_code = 503
        return page

    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    app.add_middleware(ForwardedPrefix)
    _hosts_routes(app)
    _host_form_routes(app)
    _tunnel_routes(app)
    _api_routes(app)
    _health_routes(app)
    _ask_routes(app)
    _files_routes(app)
    _terminal_routes(app, command)
    return app


def _new_monitor(ssh: Ssh) -> Monitor:
    s = health_settings.from_env()
    return Monitor(State(state_path()), s, lambda text: notify.send(text, s.alert_channels, s.email_to), _targets, ssh)


async def _targets() -> list[tuple[str, str]]:
    """The watched hosts, each with its hostname."""
    return [(h.name, h.address.hostname if h.address else h.name) for h in await service.monitored_hosts()]


async def _import_health() -> None:
    """What the server-health plugin had found, once (health/migrate.py), after the hosts were first imported."""
    try:
        await service.all_hosts()
        switched = await asyncio.to_thread(service._db, migrate.from_server_health)
    except Exception:
        logging.getLogger(__name__).exception("Couldn't bring in server-health's checks")
        return
    if switched:
        logging.getLogger(__name__).info("Brought in server-health's checks; watching %s", ", ".join(switched))


def main() -> None:
    parser = argparse.ArgumentParser(prog="hosts-web")
    parser.add_argument("--socket", required=True, help="Unix socket to listen on")
    args = parser.parse_args()
    db.connect().close()

    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    # httpx logs every request at INFO.
    logging.getLogger("httpx").setLevel(logging.WARNING)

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
