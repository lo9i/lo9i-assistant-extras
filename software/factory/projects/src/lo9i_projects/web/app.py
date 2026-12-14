"""The Projects page in lo9i's web app. lo9i starts it (see server.yaml) and shows it in its web app:

    PROJECTS_DB=/path/projects.db projects-web --socket /path/web.sock

It listens only on a Unix socket that only lo9i's daemon reaches, so it has no login: the daemon lets only the
user's paired devices through. The daemon serves it under a path (/projects/) and says which in
X-Forwarded-Prefix; pages link relative to it (<base> in base.html). Its look and its parts are the watchlist's.

One page: a table of the projects with what git says of each, read when the page is. Adding asks first which:
an existing repository, picked in a browser of this Mac's folders (folders.py: the home folder only, no hidden
ones), or a new project, a folder made in one picked the same way, with git init and no remote. Adding and
editing turn a row into a small form in place; removing asks in the row, and only forgets the project.
"Work on it" asks lo9i's web app, the page's frame, for a new conversation handed to Claude Code in the
project's folder (a lo9i:hand-to-agent message, base.html).
"""

import argparse
import contextlib
import hashlib
import os
import re
import socket
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import folders, git, store
from .texts import Words, language

HERE = Path(__file__).parent
# What the daemon may send as X-Forwarded-Prefix: path segments, like /projects.
PREFIX = re.compile(r"^(/[A-Za-z0-9_-]+)*$")
# Where the app's language is kept for the requests after the first (texts.py).
LANG_COOKIE = "lo9i-projects-lang"
# The table's columns, for a row that spans them.
COLUMNS = 7


def asset_url(name: str) -> str:
    """A static file's URL with a hash of its content, so a browser fetches it again after an update changes it."""
    digest = hashlib.sha256((HERE / "static" / name).read_bytes()).hexdigest()[:10]
    return f"static/{name}?v={digest}"


def home_relative(path: str) -> str:
    """A folder as the user would write it: ~/projects/app."""
    for home in dict.fromkeys((str(Path.home()), str(folders.home()))):  # as written, and with links resolved
        if path == home or path.startswith(home + "/"):
            return "~" + path[len(home) :]
    return path


templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals |= {"asset": asset_url, "COLUMNS": COLUMNS}
templates.env.filters["home"] = home_relative


def get_conn() -> Iterator[sqlite3.Connection]:
    conn = store.connect()
    try:
        yield conn
    finally:
        conn.close()


Conn = Annotated[sqlite3.Connection, Depends(get_conn)]
Text = Annotated[str, Form()]


def _words(request: Request) -> Words:
    return Words(request.query_params.get("lang") or request.cookies.get(LANG_COOKIE) or "")


def _render(request: Request, template: str, **ctx: Any) -> HTMLResponse:
    return templates.TemplateResponse(request, template, {"t": _words(request), **ctx})


def _row(project: dict) -> dict:
    """The project with what git says of its folder, or why it can't (`git_error`)."""
    try:
        return project | {"git": git.status(project["path"]), "git_error": None}
    except git.GitError as e:
        return project | {"git": None, "git_error": str(e)}


def _form_values(name: str, path: str, remote: str, description: str, host: str) -> dict:
    return {
        "name": name.strip(),
        "path": path.strip(),
        "remote": remote.strip(),
        "description": description.strip(),
        "host": host.strip(),
    }


def _problem(conn: sqlite3.Connection, t: Words, values: dict, current: str | None = None) -> str | None:
    """What's wrong with a project's form, in the page's language; the store checks again."""
    if not values["name"]:
        return t("need_name")
    if not Path(values["path"]).expanduser().is_dir():
        return t("no_folder", path=values["path"] or "''")
    if values["name"].lower() != (current or "").lower():
        with contextlib.suppress(store.ProjectError):
            store.get(conn, values["name"])
            return t("taken", name=values["name"])
    return None


def _edit_form(request: Request, values: dict, error: str | None, original: str | None = None) -> HTMLResponse:
    """The form again, with its error, in place of the one sent (its row, the form's hx-target)."""
    return _render(request, "_form.html", p=values, original=original, error=error, picked=original is None)


def _folder_error(t: Words, e: folders.FolderError) -> str:
    return t(e.key, **e.values)


def _create_form(request: Request, name: str, parent: str, error: str | None = None) -> HTMLResponse:
    """A new project's row: its name and the folder to make it in."""
    try:
        listing = folders.browse(parent)
    except folders.FolderError as e:
        listing, error = folders.browse(""), error or _folder_error(_words(request), e)
    return _render(request, "_create.html", name=name, listing=listing, mode="create", error=error)


def _routes(app: FastAPI) -> None:
    @app.get("/", response_class=HTMLResponse)
    def home(request: Request, conn: Conn) -> HTMLResponse:
        return _render(request, "projects.html", projects=[_row(p) for p in store.list_all(conn)])

    @app.get("/new", response_class=HTMLResponse)
    def new(request: Request) -> HTMLResponse:
        """Which to add: a repository already here, or a new project."""
        return _render(request, "_choose.html")

    @app.get("/browse", response_class=HTMLResponse)
    def browse(request: Request, path: str = "", mode: str = "existing") -> Response:
        """The folder browser, at `path`: in the existing repository's row, or the new project's."""
        try:
            listing = folders.browse(path)
        except folders.FolderError as e:
            return Response(_folder_error(_words(request), e), status_code=400, media_type="text/plain")
        return _render(request, "_browser.html", listing=listing, mode="create" if mode == "create" else "existing")

    @app.get("/new/existing", response_class=HTMLResponse)
    def existing(request: Request, path: str = "") -> HTMLResponse:
        try:
            listing = folders.browse(path)
        except folders.FolderError:
            listing = folders.browse("")
        return _render(request, "_existing.html", listing=listing, mode="existing")

    @app.get("/new/pick", response_class=HTMLResponse)
    def pick(request: Request, path: str) -> Response:
        """The folder picked: the project's form, its name the folder's and its remote origin's."""
        try:
            folder = folders.inside(path)
        except folders.FolderError as e:
            return Response(_folder_error(_words(request), e), status_code=400, media_type="text/plain")
        values = {"name": folder.name, "path": str(folder), "remote": git.remote(str(folder)) or ""}
        return _render(request, "_form.html", p=values, original=None, error=None, picked=True)

    @app.get("/new/create", response_class=HTMLResponse)
    def create_form(request: Request) -> HTMLResponse:
        return _create_form(request, "", "")

    @app.post("/new/create", response_class=HTMLResponse)
    def create(request: Request, conn: Conn, name: Text = "", parent: Text = "") -> Response:
        """Makes <parent>/<name>, runs git init in it and adds it. Local only: no remote."""
        t, name = _words(request), name.strip()
        if not name:
            return _create_form(request, name, parent, t("need_name"))
        with contextlib.suppress(store.ProjectError):
            store.get(conn, name)
            return _create_form(request, name, parent, t("taken", name=name))
        try:
            path = folders.create_repo(parent, name)
        except folders.FolderError as e:
            return _create_form(request, name, parent, _folder_error(t, e))
        except git.GitError as e:
            return _create_form(request, name, parent, str(e))
        store.add(conn, name, path)
        return Response(headers={"HX-Refresh": "true"})

    @app.post("/new", response_class=HTMLResponse)
    def add(
        request: Request,
        conn: Conn,
        name: Text = "",
        path: Text = "",
        remote: Text = "",
        description: Text = "",
        host: Text = "",
    ) -> Response:
        values = _form_values(name, path, remote, description, host)
        if error := _problem(conn, _words(request), values):
            return _edit_form(request, values, error)
        try:
            store.add(
                conn,
                values["name"],
                values["path"],
                values["remote"] or None,
                values["description"] or None,
                values["host"] or None,
            )
        except store.ProjectError as e:
            return _edit_form(request, values, str(e))
        return Response(headers={"HX-Refresh": "true"})

    @app.get("/row", response_class=HTMLResponse)
    def row(request: Request, conn: Conn, name: str) -> HTMLResponse:
        return _render(request, "_row.html", p=_row(store.get(conn, name)))

    @app.get("/edit", response_class=HTMLResponse)
    def edit(request: Request, conn: Conn, name: str) -> HTMLResponse:
        project = store.get(conn, name)
        values = {k: project[k] or "" for k in store.FIELDS}
        return _render(request, "_form.html", p=values, original=project["name"], error=None, picked=False)

    @app.post("/edit", response_class=HTMLResponse)
    def update(
        request: Request,
        conn: Conn,
        original: Text,
        name: Text = "",
        path: Text = "",
        remote: Text = "",
        description: Text = "",
        host: Text = "",
    ) -> HTMLResponse:
        values = _form_values(name, path, remote, description, host)
        if error := _problem(conn, _words(request), values, current=original):
            return _edit_form(request, values, error, original)
        # Emptied, an optional field is cleared; the remote is read from origin again.
        changes = {k: v or None for k, v in values.items()}
        try:
            project = store.update(conn, original, changes)
            if not project["remote"]:
                project = store.update(conn, project["name"], {"remote": git.remote(project["path"])})
        except store.ProjectError as e:
            return _edit_form(request, values, str(e), original)
        return _render(request, "_row.html", p=_row(project))

    @app.post("/remove")
    def remove(conn: Conn, name: Text) -> Response:
        """Only forgets it: its folder stays. Its row goes (hx-swap delete)."""
        store.remove(conn, name)
        return Response()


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

    # Errors outside a form (a project removed in another tab): the page shows the message (base.html).
    @app.exception_handler(store.ProjectError)
    async def project_error(request: Request, exc: store.ProjectError) -> Response:
        return Response(str(exc), status_code=404 if "no project named" in str(exc) else 400, media_type="text/plain")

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
    _routes(app)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(prog="projects-web")
    parser.add_argument("--socket", required=True, help="Unix socket to listen on")
    args = parser.parse_args()
    store.connect().close()

    import uvicorn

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
