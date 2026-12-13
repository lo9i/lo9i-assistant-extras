"""Once: what the server-health plugin had found, before its checks moved here. Its folder is next to this plugin's
data folder ({data}/../server-health): its levels and last alert (state.json) and the expiry dates it looked up
(expiry.json) are copied into health/, so nothing it told the user is told again, and the hosts it checked (those
its last report has as online or not) get their switch turned on. Done once (meta's `health_imported`), and never
over checks already made here."""

import json
import shutil
import sqlite3

from .. import db
from .folder import folder

DONE = "health_imported"


def from_server_health(conn: sqlite3.Connection) -> list[str]:
    """The hosts switched on; [] when there was nothing to bring, or it was done before."""
    if db.flag(conn, DONE):
        return []
    old, new = folder().parent.parent / "server-health", folder()
    switched: list[str] = []
    if (old / "state.json").is_file() and not (new / "state.json").exists():
        new.mkdir(parents=True, exist_ok=True)
        for name in ("state.json", "expiry.json"):
            if (old / name).is_file():
                shutil.copyfile(old / name, new / name)
        switched = sorted(_checked(old / "state.json") & set(name for name, *_ in db.hosts(conn)))
        for name in switched:
            db.set_monitored(conn, name, True)
    db.set_flag(conn, DONE)
    return switched


def _checked(path) -> set[str]:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return set()
    checks = (data.get("report") or {}).get("checks", [])
    return {c["scope"] for c in checks if c.get("key", "").endswith(":online")}
