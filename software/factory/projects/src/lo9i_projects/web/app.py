"""The Projects page in lo9i's web app. lo9i starts it (see server.yaml) and shows it in its web app:

    PROJECTS_DB=/path/projects.db projects-web --socket /path/web.sock

It listens only on a Unix socket that only lo9i's daemon reaches, so it has no login: the daemon lets only the
user's paired devices through. The daemon serves it under a path (/projects/) and says which in
X-Forwarded-Prefix; pages link relative to it (<base> in base.html). Its look and its parts are lo9i's Devices
page's, as billing's are.

One page, laid out as billing's and lo9i's lists are: a table of the projects with what git says of each, read when
the page is, and the picked project's details to its right, where it's worked on, edited and removed (asked there
first, and only forgetting it); a double click on a row opens its page. The host isn't on the page: the assistant sets
it, and saving here leaves it as it is.

Adding asks first which: an existing repository, its folder picked in lo9i's own folder picker (the page asks lo9i's
web app, its frame, with a lo9i:pick-folder message, base.html), or a new project, a folder made in one picked the
same way, with git init and no remote. Adding and editing happen in a popup, a labelled field per row; saving reads
the page again with the project picked. "Work on it" asks lo9i's web app for a new conversation handed to Claude
Code in the project's folder (a lo9i:hand-to-agent message, base.html).

Details, in the title row, opens the picked project's own page: the open tickets of GitHub and Jira, the ones it's
linked to, in one table, the oldest first, each saying its tracker; only those assigned to the user unless the
Mine | All switch says all, and those not done unless the status filter says otherwise. They're read through lo9i
from the github and jira plugins (tickets.py), after the page shows; a tracker that can't be read says why in a note,
the other still listed. Below them, its GitHub repository's open pull requests. A click on a ticket asks lo9i's web
app to work on it: it asks the user in its own dialog, with the ticket's title and first lines, and briefs Claude
Code with the ticket as background.

The details card also has the project's files, a folder read as it's opened (files.py says what's shown): a click on
one opens it in an editor (CodeMirror, static/editor.js; codemirror/ says how it's built) in the place of what's to
the card's left until it's closed. Open in VS Code, beside the project's name, is a vscode:// link the browser hands
to VS Code on the computer it runs on.

A project can be linked to its GitHub repository (read from a github.com remote when empty) and its Jira project;
the details link to the repository's issues and, when the Jira site is known, the Jira project. The Jira plugin's site
is its own (lo9i keeps its fields for it alone), so this plugin has an optional JIRA_SITE field of its own, given to
the page as env (server.yaml).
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
from urllib.parse import quote, urlencode, urlsplit

from fastapi import Body, Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from .. import files, folders, git, store, tickets
from .texts import Words, language

HERE = Path(__file__).parent
# What the daemon may send as X-Forwarded-Prefix: path segments, like /projects.
PREFIX = re.compile(r"^(/[A-Za-z0-9_-]+)*$")
# Where the app's language is kept for the requests after the first (texts.py).
LANG_COOKIE = "lo9i-projects-lang"
# The project last picked (its row, its page): lo9i reads the Projects page again at its own address, without ?p=,
# and it opens with that one picked instead of the first, so Edit in its card is the one the user picked.
PICKED_COOKIE = "lo9i-projects-picked"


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


def breakable(text: str) -> Markup:
    """A path or a remote that breaks onto the next line only after a / (or a remote's :), never inside a name:
    each piece up to one is a block of its own on the line (.seg in app.css), moved to the next line whole."""
    parts = [part for part in re.split(r"(?<=[/:])", text) if part]
    return Markup("").join(Markup('<span class="seg">{}</span>').format(part) for part in parts)


def jira_site(value: str | None = None) -> str | None:
    """The Jira site's base URL, from JIRA_SITE (as the Jira plugin reads its own: xxx.atlassian.net works), or None
    when it isn't set or isn't a site's address."""
    value = (os.environ.get("JIRA_SITE", "") if value is None else value).strip()
    if not value:
        return None
    parts = urlsplit(value if "://" in value else "https://" + value)
    if parts.scheme not in ("https", "http") or not parts.hostname or "." not in parts.hostname:
        return None
    port = f":{parts.port}" if parts.port else ""
    return f"https://{parts.hostname}{port}"


def jira_link(key: str, site: str | None = None) -> str | None:
    """The Jira project's page (its board, for a software project), on `site` (the project's, kept from a Jira link
    given for it) or JIRA_SITE's, or None without a known site."""
    site = site or jira_site()
    return f"{site}/browse/{quote(key)}" if site else None


def board_link(key: str, board: str, site: str | None = None) -> str | None:
    """A Jira board's page, as Jira links it (…/jira/software/projects/DA/boards/2542), or None without a site."""
    site = site or jira_site()
    return f"{site}/jira/software/projects/{quote(key)}/boards/{quote(board)}" if site else None


def vscode_link(path: str) -> str:
    """What opens a project's folder in VS Code."""
    return f"vscode://file{quote(path)}"


templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals |= {
    "asset": asset_url,
    "jira_link": jira_link,
    "board_link": board_link,
    "vscode_link": vscode_link,
}
templates.env.filters["home"] = home_relative
templates.env.filters["breakable"] = breakable


def get_conn() -> Iterator[sqlite3.Connection]:
    conn = store.connect(any_thread=True)
    try:
        yield conn
    finally:
        conn.close()


Conn = Annotated[sqlite3.Connection, Depends(get_conn)]
Text = Annotated[str, Form()]
Field = Annotated[str, Body()]


def _words(request: Request) -> Words:
    """In the app's language, which comes in the page's first address (?lang=es); without it, the last one it had:
    lo9i passes a page's cookies on neither way (its daemon/pages.py), so the cookie is only for the page on its own."""
    asked = request.query_params.get("lang") or request.cookies.get(LANG_COOKIE)
    return Words(asked or getattr(request.app.state, "language", ""))


def ask_context_text(project: dict) -> str:
    """The project picked, for the assistant: enough to know which it is; its tools have the rest. Never its
    environment, whose variables may be secret, nor its remote, which may carry a login."""
    lines = [f"The project picked on the Projects page: {project['name']}.", f"Folder: {project['path']}."]
    if project["github_repo"]:
        lines.append(f"GitHub repository: {project['github_repo']}.")
    if project["jira_project"]:
        lines.append(f"Jira project: {project['jira_project']}.")
    return "\n".join(lines)


def _render(request: Request, template: str, **ctx: Any) -> HTMLResponse:
    return templates.TemplateResponse(request, template, {"t": _words(request), **ctx})


def _remember(request: Request, response: Response, name: str) -> Response:
    """Keep project `name` as the one picked (PICKED_COOKIE), for when the Projects page is read again without ?p=."""
    path = request.scope.get("root_path") or "/"
    response.set_cookie(PICKED_COOKIE, name, path=path, samesite="lax", max_age=365 * 86400)
    return response


def _row(project: dict) -> dict:
    """The project with what git says of its folder, or why it can't (`git_error`)."""
    try:
        return project | {"git": git.status(project["path"]), "git_error": None}
    except git.GitError as e:
        return project | {"git": None, "git_error": str(e)}


def _form_values(
    name: str,
    path: str,
    remote: str,
    description: str,
    github_repo: str,
    jira_project: str,
    jira_board: str = "",
    main_branch: str = "",
    environment: str = "",
) -> dict:
    """The page's form: no host, which the assistant sets and saving here leaves as it is."""
    given = {
        "name": name,
        "path": path,
        "remote": remote,
        "description": description,
        "github_repo": github_repo,
        "jira_project": jira_project,
        "jira_board": jira_board,
        "main_branch": main_branch,
        "environment": environment,
    }
    return {k: v.strip() for k, v in given.items()}


def _links_problem(t: Words, values: dict) -> str | None:
    """A GitHub repository, branch, variable or Jira key that isn't one, in the page's language."""
    try:
        store.github_repo(values.get("github_repo"))
    except store.ProjectError:
        return t("bad_github", value=values["github_repo"])
    try:
        store.main_branch(values.get("main_branch"))
    except store.ProjectError:
        return t("bad_branch", value=values["main_branch"])
    try:
        store.environment(values.get("environment"))
    except store.ProjectError:
        return t("bad_environment")
    try:
        store.jira_project(values.get("jira_project"))
    except store.ProjectError:
        return t("bad_jira", value=values["jira_project"])
    try:
        store.jira_board(values.get("jira_board"))
    except store.ProjectError:
        return t("bad_jira_board", value=values["jira_board"])
    if values.get("jira_board") and not values.get("jira_project"):
        return t("board_needs_project")
    return None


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
    return _links_problem(t, values)


def _edit_form(
    request: Request, values: dict, error: str | None, original: str | None = None, back: str = ""
) -> HTMLResponse:
    """The form again, with its error, in the panel."""
    return _render(request, "_form.html", p=values, original=original, error=error, back=back)


def _back(asked: str) -> str:
    """Where an edit goes back to: `details`, the project's page, or "" for the Projects page."""
    return "details" if asked == "details" else ""


def _folder_error(t: Words, e: folders.FolderError) -> str:
    return t(e.key, **e.values)


def _create_form(request: Request, values: dict, parent: str, error: str | None = None) -> HTMLResponse:
    """A new project's form: its name, the folder to make it in (~/projects until another is picked), its
    description."""
    return _render(request, "_create.html", p=values, parent=parent or folders.start(), error=error)


def _show(request: Request, name: str | None = None) -> Response:
    """Read the page again, with project `name` picked (the first when none is)."""
    place = f"?p={quote(name)}" if name else ""
    return Response(headers={"HX-Redirect": f"{request.scope.get('root_path', '')}/{place}"})


def _show_details(request: Request, name: str) -> Response:
    """Read project `name`'s own page again (details.html): its trackers, tickets and card as they are now."""
    return Response(headers={"HX-Redirect": f"{request.scope.get('root_path', '')}/details?p={quote(name)}"})


# The most of a ticket's text lo9i's web app takes for the brief (its clients/web lib/pages.ts, TICKET_TEXT_MAX).
TICKET_TEXT_MAX = 20000
# The longest search the tickets' table sends to a tracker.
QUERY_MAX = 200


def _status(asked: str) -> str:
    """The status filter: empty for those not done yet (the default), tickets.WITH_DONE for all, else a status."""
    return " ".join(asked.split())[:QUERY_MAX]


def _scope(asked: str) -> str:
    """Which tickets to list: the user's own (`mine`, the default) or `all` the open ones."""
    return "all" if asked == "all" else "mine"


def _query(asked: str) -> str:
    """The search's text, its spaces collapsed, at most QUERY_MAX long."""
    return " ".join(asked.split())[:QUERY_MAX]


def _tickets_error(t: Words, e: tickets.TicketsError, tracker: str) -> str:
    if e.kind == "missing":
        return t("tickets_need_lo9i")
    if e.kind == "unavailable":
        return t("tickets_no_plugin", tracker=t(tracker))
    return t("tickets_failed", tracker=t(tracker), why=str(e))


def _detail_routes(app: FastAPI) -> None:
    @app.get("/details", response_class=HTMLResponse)
    def details(request: Request, conn: Conn, p: str, scope: str = "", q: str = "", status: str = "") -> HTMLResponse:
        """A project's page: the open tickets of every tracker it's linked to, together, the user's own unless `scope`
        is all, in `status` (not done, by default), those the trackers find `q` in when searched (loaded after it
        shows, /details/tickets), its open pull requests, and its details card."""
        project = _row(store.get(conn, p))
        context = {
            "trackers": tickets.trackers(project),
            "scope": _scope(scope),
            "q": _query(q),
            "status": _status(status),
        }
        context["statuses"] = tickets.statuses([], context["status"])
        response = _render(request, "details.html", project=project, **context)
        return _remember(request, response, project["name"])

    @app.get("/details/tickets", response_class=HTMLResponse)
    def ticket_rows(
        request: Request, conn: Conn, p: str, scope: str = "", q: str = "", status: str = ""
    ) -> HTMLResponse:
        """The tickets' card: the switch, the status filter and the search, then the open tickets of every tracker
        it's linked to, together, oldest first; a tracker that can't be read says why in a note, the others still
        listed. The page's address follows (HX-Replace-Url), so a reload shows the same."""
        project = store.get(conn, p)
        scope, q, status = _scope(scope), _query(q), _status(status)
        found = tickets.all_tickets(project, mine=scope == "mine", text=q, status=status)
        t = _words(request)
        notes = list(dict.fromkeys(_tickets_error(t, e, tracker) for tracker, e in found.failed.items()))
        context = {"project": project, "trackers": tickets.trackers(project), "scope": scope, "q": q, "status": status}
        context |= {"statuses": tickets.statuses(found.tickets, status), "notes": notes}
        page = _render(request, "_tickets.html", tickets=found.tickets, loaded=True, **context)
        shown = {"p": project["name"], "scope": scope, "q": q, "status": status}
        shown = {key: value for key, value in shown.items() if value}
        page.headers["HX-Replace-Url"] = f"{request.scope.get('root_path', '')}/details?{urlencode(shown)}"
        return page

    @app.get("/details/prs", response_class=HTMLResponse)
    def pull_requests(request: Request, conn: Conn, p: str, scope: str = "") -> HTMLResponse:
        """The pull requests' card: the Mine | All switch, then the open pull requests of the project's GitHub
        repository, those the user opened unless `scope` is all, or why they can't be read. The page shows none
        without a repository."""
        project, scope = store.get(conn, p), _scope(scope)
        found, error = [], None
        if project["github_repo"]:
            try:
                found = tickets.open_prs(project, mine=scope == "mine")
            except tickets.TicketsError as e:
                error = _tickets_error(_words(request), e, tickets.GITHUB)
        return _render(request, "_prs.html", project=project, prs=found, error=error, scope=scope, loaded=True)

    @app.get("/details/ticket")
    def ticket(request: Request, conn: Conn, p: str, tracker: str, ref: str) -> Response:
        """A ticket's text, for the brief: what the page asks lo9i's web app to work on (base.html's workOnTicket)."""
        if not tickets.belongs(store.get(conn, p), tracker, ref):
            return Response(_words(request)("gone"), status_code=404, media_type="text/plain")
        try:
            text = tickets.ticket_text(tracker, ref)
        except tickets.TicketsError as e:
            return Response(_tickets_error(_words(request), e, tracker), status_code=502, media_type="text/plain")
        return JSONResponse({"text": text[:TICKET_TEXT_MAX]})


def _feedback_route(app: FastAPI) -> None:
    @app.get("/details/pr-feedback")
    def pr_feedback(request: Request, conn: Conn, p: str, ref: str) -> Response:
        """What there is to address in one of the project's pull requests, for the brief: what the page asks lo9i's web
        app to have the agent address (base.html's addressPr)."""
        if not tickets.belongs(store.get(conn, p), tickets.GITHUB, ref):
            return Response(_words(request)("gone"), status_code=404, media_type="text/plain")
        try:
            text = tickets.pr_feedback(ref)
        except tickets.TicketsError as e:
            return Response(
                _tickets_error(_words(request), e, tickets.GITHUB), status_code=502, media_type="text/plain"
            )
        return JSONResponse({"text": text[:TICKET_TEXT_MAX]})


def _file_routes(app: FastAPI) -> None:
    @app.get("/files", response_class=HTMLResponse)
    def folder(request: Request, conn: Conn, p: str, path: str = "") -> HTMLResponse:
        """A folder of the project's, one level (its own without `path`): read each time it's opened."""
        project = store.get(conn, p)
        return _render(request, "_files.html", project=project, entries=files.entries(project["path"], path))

    @app.get("/file")
    def read_file(conn: Conn, p: str, path: str) -> Response:
        return JSONResponse(files.read(store.get(conn, p)["path"], path))

    # JSON, not a form: a form's text comes with its line endings changed.
    @app.post("/file")
    def write_file(conn: Conn, p: Field, path: Field, text: Field, version: Field) -> Response:
        """Saves a file read as `version`; 409, with nothing saved, when it changed since."""
        return JSONResponse({"version": files.write(store.get(conn, p)["path"], path, text, version)})


def _routes(app: FastAPI) -> None:
    @app.get("/", response_class=HTMLResponse)
    def home(request: Request, conn: Conn, p: str = "") -> HTMLResponse:
        """The table, and the details of project `p` (any case), else of the one last picked (PICKED_COOKIE), else of
        the first, to its right."""
        projects = [_row(project) for project in store.list_all(conn)]
        asked = (p.strip() or request.cookies.get(PICKED_COOKIE, "")).lower()
        picked = next((x for x in projects if x["name"].lower() == asked), projects[0] if projects else None)
        response = _render(request, "projects.html", projects=projects, project=picked)
        return _remember(request, response, picked["name"]) if picked else response

    @app.get("/project", response_class=HTMLResponse)
    def project(request: Request, conn: Conn, name: str) -> HTMLResponse:
        """A project's details, for the row just picked."""
        project = _row(store.get(conn, name))
        response = _render(request, "_project_detail.html", project=project, projects=True)
        return _remember(request, response, project["name"])

    @app.get("/ask-context", response_class=PlainTextResponse)
    def ask_context(conn: Conn, p: str) -> str:
        """Sent with a question from lo9i's Ask card (ask.js, lo9i's docs/ask-card.md)."""
        return ask_context_text(store.get(conn, p))

    @app.get("/new", response_class=HTMLResponse)
    def new(request: Request) -> HTMLResponse:
        """Which to add: a repository already here, or a new project."""
        return _render(request, "_choose.html")

    @app.get("/new/pick", response_class=HTMLResponse)
    def pick(request: Request, path: str) -> Response:
        """The folder picked in lo9i's picker: the project's form, its name the folder's, its remote origin's and its
        GitHub repository the remote's, when that's on github.com."""
        try:
            folder = folders.repo(path)
        except folders.FolderError as e:
            return Response(_folder_error(_words(request), e), status_code=400, media_type="text/plain")
        remote = git.remote(str(folder)) or ""
        values = {"name": folder.name, "path": str(folder), "remote": remote, "github_repo": git.github_repo(remote)}
        return _render(request, "_form.html", p=values, original=None, error=None)

    @app.get("/new/create", response_class=HTMLResponse)
    def create_form(request: Request) -> HTMLResponse:
        return _create_form(request, {}, "")

    @app.post("/new/create", response_class=HTMLResponse)
    def create(
        request: Request,
        conn: Conn,
        name: Text = "",
        parent: Text = "",
        description: Text = "",
        github_repo: Text = "",
        jira_project: Text = "",
        jira_board: Text = "",
        main_branch: Text = "",
        environment: Text = "",
    ) -> Response:
        """Makes <parent>/<name>, runs git init in it and adds it. Local only: no remote."""
        t = _words(request)
        given = {"name": name, "description": description, "github_repo": github_repo, "jira_project": jira_project}
        given |= {"jira_board": jira_board, "main_branch": main_branch, "environment": environment}
        values = {k: v.strip() for k, v in given.items()}
        name = values["name"]
        if not name:
            return _create_form(request, values, parent, t("need_name"))
        if error := _links_problem(t, values):
            return _create_form(request, values, parent, error)
        with contextlib.suppress(store.ProjectError):
            store.get(conn, name)
            return _create_form(request, values, parent, t("taken", name=name))
        try:
            path = folders.create_repo(parent, name)
        except folders.FolderError as e:
            return _create_form(request, values, parent, _folder_error(t, e))
        except git.GitError as e:
            return _create_form(request, values, parent, str(e))
        store.add(
            conn,
            name,
            path,
            None,
            values["description"] or None,
            github=values["github_repo"] or None,
            jira=values["jira_project"] or None,
            jira_board=values["jira_board"] or None,
            main=values["main_branch"] or None,
            env=values["environment"] or None,
        )
        return _show(request, name)

    @app.post("/new", response_class=HTMLResponse)
    def add(
        request: Request,
        conn: Conn,
        name: Text = "",
        path: Text = "",
        remote: Text = "",
        description: Text = "",
        github_repo: Text = "",
        jira_project: Text = "",
        jira_board: Text = "",
        main_branch: Text = "",
        environment: Text = "",
    ) -> Response:
        values = _form_values(
            name, path, remote, description, github_repo, jira_project, jira_board, main_branch, environment
        )
        if error := _problem(conn, _words(request), values):
            return _edit_form(request, values, error)
        try:
            store.add(
                conn,
                values["name"],
                values["path"],
                values["remote"] or None,
                values["description"] or None,
                github=values["github_repo"] or None,
                jira=values["jira_project"] or None,
                jira_board=values["jira_board"] or None,
                main=values["main_branch"] or None,
                env=values["environment"] or None,
            )
        except store.ProjectError as e:
            return _edit_form(request, values, str(e))
        return _show(request, values["name"])

    @app.get("/edit", response_class=HTMLResponse)
    def edit(request: Request, conn: Conn, name: str, back: str = "") -> HTMLResponse:
        """The project's form, in the popup; `back` is details when it's opened from the project's page, which saving
        then reads again (under its new name, if it changed) instead of the Projects page."""
        project = store.get(conn, name)
        values = {k: project[k] or "" for k in store.FIELDS if k != "host"}
        return _edit_form(request, values, None, project["name"], _back(back))

    @app.post("/edit", response_class=HTMLResponse)
    def update(
        request: Request,
        conn: Conn,
        original: Text,
        name: Text = "",
        path: Text = "",
        remote: Text = "",
        description: Text = "",
        github_repo: Text = "",
        jira_project: Text = "",
        jira_board: Text = "",
        main_branch: Text = "",
        environment: Text = "",
        back: Text = "",
    ) -> Response:
        values = _form_values(
            name, path, remote, description, github_repo, jira_project, jira_board, main_branch, environment
        )
        back = _back(back)
        if error := _problem(conn, _words(request), values, current=original):
            return _edit_form(request, values, error, original, back)
        # Emptied, an optional field is cleared; the remote is read from origin again, and the GitHub repository
        # from the remote (store.get).
        changes = {k: v or None for k, v in values.items()}
        try:
            project = store.update(conn, original, changes)
            if not project["remote"]:
                project = store.update(conn, project["name"], {"remote": git.remote(project["path"])})
        except store.ProjectError as e:
            return _edit_form(request, values, str(e), original, back)
        return _show_details(request, project["name"]) if back else _show(request, project["name"])

    @app.post("/remove")
    def remove(request: Request, conn: Conn, name: Text) -> Response:
        """Only forgets it: its folder stays. The page is read again, the first project picked."""
        store.remove(conn, name)
        return _show(request)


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
        if "no project named" in str(exc):
            return Response(_words(request)("gone"), status_code=404, media_type="text/plain")
        return Response(str(exc), status_code=400, media_type="text/plain")

    # A file that can't be shown or saved: why, as plain text (static/editor.js).
    @app.exception_handler(files.FileError)
    async def file_error(request: Request, exc: files.FileError) -> Response:
        return Response(_words(request)(exc.key), status_code=exc.status, media_type="text/plain")

    # The app's language comes in the first address only (?lang=es); kept for the requests after it.
    @app.middleware("http")
    async def keep_language(request: Request, call_next: Any) -> Response:
        response = await call_next(request)
        if asked := request.query_params.get("lang"):
            request.app.state.language = language(asked)
            path = request.scope.get("root_path") or "/"
            response.set_cookie(LANG_COOKIE, language(asked), path=path, samesite="lax", max_age=365 * 86400)
        return response

    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    app.add_middleware(ForwardedPrefix)
    _routes(app)
    _detail_routes(app)
    _feedback_route(app)
    _file_routes(app)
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
