"""The projects, in SQLite (PROJECTS_DB, in the plugin's data folder)."""

import difflib
import hashlib
import os
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from . import git

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    name TEXT PRIMARY KEY COLLATE NOCASE,
    path TEXT NOT NULL,
    remote TEXT,
    description TEXT,
    host TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    github_repo TEXT,
    jira_project TEXT,
    jira_board TEXT,
    jira_site TEXT,
    main_branch TEXT,
    environment TEXT,
    last_used TEXT
);
"""
# Columns added after the table was first made, added to an older database when it's opened (its projects kept).
ADDED = {
    "github_repo": "TEXT",
    "jira_project": "TEXT",
    "jira_board": "TEXT",
    "jira_site": "TEXT",
    "main_branch": "TEXT",
    "environment": "TEXT",
    # When it was last opened on the page, or worked on (used).
    "last_used": "TEXT",
}
FIELDS = (
    "name",
    "path",
    "remote",
    "description",
    "host",
    "github_repo",
    "jira_project",
    "jira_board",
    "main_branch",
    "environment",
)
CLEARABLE = {"remote", "description", "host", "github_repo", "jira_project", "jira_board", "main_branch", "environment"}
# A variable's name; those starting with LO9I_ are lo9i's own, which it gives its agents.
VARIABLE = re.compile(r"^(?!LO9I_)[A-Za-z_][A-Za-z0-9_]*$")
# A Jira project's key: a letter, then letters, digits or _ (BACK, WEB2).
JIRA_KEY = re.compile(r"^[A-Z][A-Z0-9_]*$")
# What git takes in no branch's name (git check-ref-format), nor at its start or end.
NOT_A_BRANCH = re.compile(r"[\s\x00-\x1f\x7f~^:?*\[\\]|\.\.|@\{|//|^[-/.]|[/.]$|^@$")


class ProjectError(ValueError):
    """A change that can't be made, said so the model can correct it."""


def connect(path: str | None = None, *, any_thread: bool = False) -> sqlite3.Connection:
    """Open the database (`path`, or PROJECTS_DB) and make sure the schema exists. `any_thread` lets one request's
    connection move between threads, as the page's (FastAPI opens and closes it in other threads than the route's)."""
    path = path or os.environ.get("PROJECTS_DB")
    if not path:
        raise ProjectError("PROJECTS_DB must point at the database file")
    conn = sqlite3.connect(path, check_same_thread=not any_thread)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    have = {row["name"] for row in conn.execute("PRAGMA table_info(projects)")}
    with conn:
        for column, kind in ADDED.items():
            if column not in have:
                conn.execute(f"ALTER TABLE projects ADD COLUMN {column} {kind}")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _folder(path: str) -> str:
    folder = Path(path).expanduser().resolve()
    if not folder.is_dir():
        raise ProjectError(f"no folder at {folder}")
    return str(folder)


def _name(name: str) -> str:
    if not (name := name.strip()):
        raise ProjectError("a project needs a name")
    return name


def github_repo(value: str | None) -> str | None:
    """owner/repo from what was given: owner/repo, or a github.com link or remote; None for empty."""
    if not (value := (value or "").strip()):
        return None
    repo = git.github_repo(value) or git.github_repo(f"https://github.com/{value}")
    if not repo:
        raise ProjectError(f"{value!r} isn't a GitHub repository; give it as owner/repo")
    return repo


def main_branch(value: str | None) -> str | None:
    """The branch a project's work goes into (dev), without origin/ before it; None for empty."""
    if not (value := (value or "").strip().removeprefix("origin/")):
        return None
    if NOT_A_BRANCH.search(value):
        raise ProjectError(f"{value!r} isn't a branch's name, such as main or dev")
    return value


def environment(value: str | None) -> str | None:
    """The variables coding tasks in the project run with, a NAME=value line each: without blank lines and the spaces
    around a name or a value; None for empty."""
    lines = [line for line in (raw.strip() for raw in (value or "").splitlines()) if line]
    return "\n".join(f"{name}={given}" for name, given in map(_variable, lines)) or None


def _variable(line: str) -> tuple[str, str]:
    name, equals, value = line.partition("=")
    if not equals or not VARIABLE.match(name.strip()):
        raise ProjectError(f"{line!r} isn't a variable: give each on a line as NAME=value (LO9I_ names are lo9i's)")
    return name.strip(), value.strip()


def variables(project: dict) -> dict[str, str]:
    """The project's environment by name, a ~/ that starts a value (no shell reads it) as the home folder."""
    found = dict(map(_variable, (project["environment"] or "").splitlines()))
    return {name: str(Path(v).expanduser()) if v.startswith("~/") else v for name, v in found.items()}


def jira_key_from_link(value: str) -> str | None:
    """The project key in a Jira link: …/projects/DA/…, …/browse/DA or …/browse/DA-123 (an issue's, the part
    before the dash); None when it's no such link."""
    if "/" not in value:
        return None
    parts = [p for p in urlsplit(value if "//" in value else f"//{value}").path.split("/") if p]
    for i, part in enumerate(parts[:-1]):
        if part.lower() == "projects":
            return parts[i + 1].upper()
        if part.lower() == "browse":
            return parts[i + 1].split("-", 1)[0].upper()
    return None


def jira_project(value: str | None) -> str | None:
    """A Jira project's key, in capitals (BACK), from the key or a Jira link to the project or one of its
    issues; None for empty."""
    if not (given := (value or "").strip()):
        return None
    key = jira_key_from_link(given) or given.upper()
    if not JIRA_KEY.match(key):
        raise ProjectError(
            f"{given!r} isn't a Jira project key, such as BACK (letters, digits and _), or a link to the project"
        )
    return key


def jira_board(value: str | None) -> str | None:
    """A Jira board's id (2542), from the id or a link to the board (…/boards/2542); None for empty."""
    if not (given := (value or "").strip()):
        return None
    board = _board_in_link(given) or given
    if not board.isdigit() or int(board) == 0:
        raise ProjectError(f"{given!r} isn't a Jira board: give its id, such as 2542, or its link (…/boards/2542)")
    return str(int(board))


def _board_in_link(value: str) -> str | None:
    """The board's id in a Jira link (…/boards/2542…), or None."""
    if "/" not in value:
        return None
    parts = [p for p in urlsplit(value if "//" in value else f"//{value}").path.split("/") if p]
    found = next((parts[i + 1] for i, part in enumerate(parts[:-1]) if part.lower() == "boards"), None)
    return found if found and found.isdigit() else None


def jira_site(value: str | None) -> str | None:
    """The Jira site a link is on (https://acme.atlassian.net), or None when it's no link to a site."""
    given = (value or "").strip()
    if "/" not in given:
        return None
    parts = urlsplit(given if "//" in given else f"//{given}")
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("", "https", "http") or "." not in host or not re.fullmatch(r"[a-z0-9.-]+", host):
        return None
    return f"https://{host}{f':{parts.port}' if parts.port else ''}"


_KEEP = object()  # a field not given: it stays as it is


def _jira(project: object = _KEEP, board: object = _KEEP, current: dict | None = None) -> dict:
    """The Jira columns from what was given (None or empty clears it; not given, `current`'s stays): the project's
    key; its board, from a board's link in the project's field (it wins), else the board's own; the site of whichever
    is a link, else the one kept. Without a project, neither a board nor a site."""
    current = current or {}
    project_text = "" if project is _KEEP or project is None else str(project).strip()
    board_text = "" if board is _KEEP or board is None else str(board).strip()
    key = current.get("jira_project") if project is _KEEP else jira_project(project_text)
    in_link = _board_in_link(project_text)
    if in_link:
        board_id = in_link
    elif board is _KEEP:
        board_id = current.get("jira_board")
    else:
        board_id = jira_board(board_text)
    site = jira_site(project_text) or jira_site(board_text) or current.get("jira_site")
    if not key:
        if in_link or (board is not _KEEP and board_id):
            raise ProjectError("a Jira board needs the Jira project it's on: give jira_project too")
        return {"jira_project": None, "jira_board": None, "jira_site": None}
    return {"jira_project": key, "jira_board": board_id, "jira_site": site}


def _linked(conn: sqlite3.Connection, project: dict) -> dict:
    """The project with its GitHub repository read from its remote when it has none and the remote is on github.com
    (saved, so it's there from then on)."""
    if not project["github_repo"] and (repo := git.github_repo(project["remote"])):
        with conn:
            conn.execute("UPDATE projects SET github_repo = ? WHERE name = ?", (repo, project["name"]))
        project = project | {"github_repo": repo}
    return project


def get(conn: sqlite3.Connection, name: str) -> dict:
    row = conn.execute("SELECT * FROM projects WHERE name = ?", (name.strip(),)).fetchone()
    if row is None:
        names = [r["name"] for r in conn.execute("SELECT name FROM projects ORDER BY name")]
        raise ProjectError(f"no project named {name!r}; the projects are: {', '.join(names) or 'none'}")
    return _linked(conn, dict(row))


def used(conn: sqlite3.Connection, name: str) -> None:
    """The project was opened on the page, or worked on, now: it goes first under Projects in lo9i's sidebar."""
    with conn:
        conn.execute("UPDATE projects SET last_used = ? WHERE name = ?", (datetime.now(UTC).isoformat(), name.strip()))


def place(name: str) -> str:
    """The project in a path of the page (open/<place>), which takes only letters, digits, - and a few more (lo9i's
    docs/page-items.md): its name, or for one with anything else, what's left of it and a digest that tells it apart."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60]
    if slug == name.lower():
        return slug
    return "--".join(part for part in (slug, hashlib.sha256(name.encode()).hexdigest()[:10]) if part)


def at(conn: sqlite3.Connection, asked: str) -> dict | None:
    """The project at a place (`place`), or None."""
    return next((p for p in list_all(conn) if place(p["name"]) == asked), None)


def owning(conn: sqlite3.Connection, folder: str) -> dict | None:
    """The project a folder belongs to: its own folder or one inside it (the innermost, when a project is inside
    another), or a git worktree of its repository kept elsewhere; None for any other."""
    projects = list_all(conn)
    for place in (Path(folder).expanduser().resolve(), git.main_worktree(folder)):
        holding = [p for p in projects if place and place.is_relative_to(Path(p["path"]).resolve())]
        if holding:
            return max(holding, key=lambda p: len(Path(p["path"]).resolve().parts))
    return None


def list_all(conn: sqlite3.Connection) -> list[dict]:
    return [_linked(conn, dict(r)) for r in conn.execute("SELECT * FROM projects ORDER BY name")]


def add(
    conn: sqlite3.Connection,
    name: str,
    path: str,
    remote=None,
    description=None,
    host=None,
    github=None,
    jira=None,
    jira_board=None,
    main=None,
    env=None,
) -> dict:
    """A new project. Without a remote, origin's is read; without a GitHub repository, it's read from the remote
    when that's on github.com. A board's link as `jira` gives the board too."""
    name, path, main, env = _name(name), _folder(path), main_branch(main), environment(env)
    github, linked = github_repo(github), _jira(jira, jira_board)
    now = _now()
    try:
        with conn:
            conn.execute(
                "INSERT INTO projects (name, path, remote, description, host, github_repo, jira_project, jira_board,"
                " jira_site, main_branch, environment, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    name,
                    path,
                    remote or git.remote(path),
                    description,
                    host,
                    github,
                    *linked.values(),
                    main,
                    env,
                    now,
                    now,
                ),
            )
    except sqlite3.IntegrityError:
        raise ProjectError(f"there's already a project named {name!r}") from None
    return get(conn, name)


def update(conn: sqlite3.Connection, name: str, changes: dict) -> dict:
    """Set the fields in `changes` (None clears an optional one). A new path is checked, and a remote
    that was never set is read from it. An empty GitHub repository is read from the remote again (get)."""
    current, changes = get(conn, name), dict(changes)
    if unknown := set(changes) - set(FIELDS):
        raise ProjectError(f"unknown fields {sorted(unknown)}; fields: {list(FIELDS)}")
    if "name" in changes:
        changes["name"] = _name(changes["name"])
    if "github_repo" in changes:
        changes["github_repo"] = github_repo(changes["github_repo"])
    if "main_branch" in changes:
        changes["main_branch"] = main_branch(changes["main_branch"])
    if "environment" in changes:
        changes["environment"] = environment(changes["environment"])
    if "jira_project" in changes or "jira_board" in changes:
        linked = _jira(changes.pop("jira_project", _KEEP), changes.pop("jira_board", _KEEP), current)
        changes |= {k: v for k, v in linked.items() if v != current.get(k)}
    if "path" in changes:
        changes["path"] = _folder(changes["path"])
        if not current["remote"] and "remote" not in changes:
            changes["remote"] = git.remote(changes["path"])
    if not changes:
        return current
    sets = ", ".join(f"{field} = ?" for field in changes)
    try:
        with conn:
            conn.execute(
                f"UPDATE projects SET {sets}, updated_at = ? WHERE name = ?",
                (*changes.values(), _now(), current["name"]),
            )
    except sqlite3.IntegrityError:
        raise ProjectError(f"there's already a project named {changes['name']!r}") from None
    return get(conn, changes.get("name", current["name"]))


def remove(conn: sqlite3.Connection, name: str) -> dict:
    """Forget the project. Its folder stays as it is."""
    project = get(conn, name)
    with conn:
        conn.execute("DELETE FROM projects WHERE name = ?", (project["name"],))
    return project


def find(conn: sqlite3.Connection, query: str, limit: int = 5) -> list[dict]:
    """Projects matching `query` by name, folder, description, GitHub repository or Jira key, best first."""
    q = query.strip().lower()

    def score(p: dict) -> float:
        texts = [p["name"], Path(p["path"]).name, p["path"], p["description"] or ""]
        texts += [p["github_repo"] or "", p["jira_project"] or ""]
        if any(q in t.lower() for t in texts):
            return 2 - (q != p["name"].lower())  # exact name 2, contained 1
        return max(difflib.SequenceMatcher(None, q, t.lower()).ratio() for t in texts[:2])

    scored = sorted(((score(p), p) for p in list_all(conn)), key=lambda sp: -sp[0])
    return [p for s, p in scored if s >= 0.6][:limit]
