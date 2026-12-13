"""Where the health checks keep what they found: `health/` in the plugin's data folder, beside hosts.db."""

from pathlib import Path

from .. import db


def folder() -> Path:
    return db.default_path().parent / "health"
