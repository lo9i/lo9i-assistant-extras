"""The projects, in SQLite (PROJECTS_DB, in the plugin's data folder)."""

import difflib
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from . import git

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    name TEXT PRIMARY KEY COLLATE NOCASE,
    path TEXT NOT NULL,
    remote TEXT,
    description TEXT,
    host TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""
FIELDS = ("name", "path", "remote", "description", "host")
CLEARABLE = {"remote", "description", "host"}


class ProjectError(ValueError):
    """A change that can't be made, said so the model can correct it."""


def connect(path: str | None = None) -> sqlite3.Connection:
    """Open the database (`path`, or PROJECTS_DB) and make sure the schema exists."""
    path = path or os.environ.get("PROJECTS_DB")
    if not path:
        raise ProjectError("PROJECTS_DB must point at the database file")
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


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


def get(conn: sqlite3.Connection, name: str) -> dict:
    row = conn.execute("SELECT * FROM projects WHERE name = ?", (name.strip(),)).fetchone()
    if row is None:
        names = [r["name"] for r in conn.execute("SELECT name FROM projects ORDER BY name")]
        raise ProjectError(f"no project named {name!r}; the projects are: {', '.join(names) or 'none'}")
    return dict(row)


def list_all(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM projects ORDER BY name")]


def add(conn: sqlite3.Connection, name: str, path: str, remote=None, description=None, host=None) -> dict:
    name, path = _name(name), _folder(path)
    now = _now()
    try:
        with conn:
            conn.execute(
                "INSERT INTO projects VALUES (?, ?, ?, ?, ?, ?, ?)",
                (name, path, remote or git.remote(path), description, host, now, now),
            )
    except sqlite3.IntegrityError:
        raise ProjectError(f"there's already a project named {name!r}") from None
    return get(conn, name)


def update(conn: sqlite3.Connection, name: str, changes: dict) -> dict:
    """Set the fields in `changes` (None clears an optional one). A new path is checked, and a remote
    that was never set is read from it."""
    current, changes = get(conn, name), dict(changes)
    if unknown := set(changes) - set(FIELDS):
        raise ProjectError(f"unknown fields {sorted(unknown)}; fields: {list(FIELDS)}")
    if "name" in changes:
        changes["name"] = _name(changes["name"])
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
    """Projects matching `query` by name, folder or description, best first."""
    q = query.strip().lower()

    def score(p: dict) -> float:
        texts = [p["name"], Path(p["path"]).name, p["path"], p["description"] or ""]
        if any(q in t.lower() for t in texts):
            return 2 - (q != p["name"].lower())  # exact name 2, contained 1
        return max(difflib.SequenceMatcher(None, q, t.lower()).ratio() for t in texts[:2])

    scored = sorted(((score(p), p) for p in list_all(conn)), key=lambda sp: -sp[0])
    return [p for s, p in scored if s >= 0.6][:limit]
