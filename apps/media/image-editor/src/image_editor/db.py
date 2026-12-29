"""SQLite connection and schema. The image files are beside it (library.py)."""

import os
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Each save of an image: the first is the image as it came, and none is ever changed.
CREATE TABLE IF NOT EXISTS versions (
    image_id INTEGER NOT NULL REFERENCES images (id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    -- Its file, in the image's folder.
    file TEXT NOT NULL,
    format TEXT NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    bytes INTEGER NOT NULL,
    -- What made it: original, page (drawn by hand), or the tool's name.
    made_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (image_id, number)
);
"""


class MissingFolderError(RuntimeError):
    """IMAGE_EDITOR_DIR isn't set."""


def folder() -> Path:
    """The plugin's data folder. There's no default: lo9i points IMAGE_EDITOR_DIR at it, outside its code, which
    updates replace."""
    path = os.environ.get("IMAGE_EDITOR_DIR")
    if not path:
        raise MissingFolderError("IMAGE_EDITOR_DIR must point at the folder for the images")
    return Path(path).expanduser()


def connect() -> sqlite3.Connection:
    """Open the database and make sure the schema exists. A connection may move between threads (the web page's
    handlers run in a thread pool), but is used by one at a time."""
    folder().mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(folder() / "images.db", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn
