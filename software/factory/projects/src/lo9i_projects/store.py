"""The projects, in SQLite (PROJECTS_DB, in the plugin's data folder)."""

import difflib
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
    jira_project TEXT
);
"""
# Columns added after the table was first made, added to an older database when it's opened (its projects kept).
ADDED = {"github_repo": "TEXT", "jira_project": "TEXT"}
FIELDS = ("name", "path", "remote", "description", "host", "github_repo", "jira_project")
CLEARABLE = {"remote", "description", "host", "github_repo", "jira_project"}
# A Jira project's key: a letter, then letters, digits or _ (BACK, WEB2).
JIRA_KEY = re.compile(r"^[A-Z][A-Z0-9_]*$")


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
) -> dict:
    """A new project. Without a remote, origin's is read; without a GitHub repository, it's read from the remote
    when that's on github.com."""
    name, path = _name(name), _folder(path)
    github, jira = github_repo(github), jira_project(jira)
    now = _now()
    try:
        with conn:
            conn.execute(
                "INSERT INTO projects (name, path, remote, description, host, github_repo, jira_project, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (name, path, remote or git.remote(path), description, host, github, jira, now, now),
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
    if "jira_project" in changes:
        changes["jira_project"] = jira_project(changes["jira_project"])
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
