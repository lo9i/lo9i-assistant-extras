"""What the plugin reads outside: free services without a key (weather.py, rates.py, entry.py, leave.py), the flights'
with one (status.py), and other plugins' tools through lo9i (its docs/plugin-calls.md).

The page never waits for any of them: it shows what's kept here (the `kept` table), and background.py and the page's own
request after it's drawn (app.py's `fresh`) read what's missing or old."""

import json
import os
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

USER_AGENT = "lo9i-trips/1.0 (https://github.com/lo9i/lo9i-assistant-extras)"
# After one that failed, so a service that's down isn't asked every time.
TRY_AGAIN = timedelta(minutes=10)


class OnlineError(Exception):
    """A service couldn't be read, or lo9i didn't make a call. `status` is the HTTP one, when it answered."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def read(url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> httpx.Response:
    try:
        answer = httpx.get(url, params=params, headers={"User-Agent": USER_AGENT} | (headers or {}), timeout=20)
        answer.raise_for_status()
        return answer
    except httpx.HTTPStatusError as e:
        raise OnlineError(f"{e.request.url.host} answered {e.response.status_code}", e.response.status_code) from None
    except httpx.HTTPError as e:
        raise OnlineError(f"Couldn't reach {httpx.URL(url).host}: {type(e).__name__}") from None


def call(plugin: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Another plugin's tool, declared in server.yaml: its `text` and `structured` answer."""
    url, name, token = (os.environ.get(k) for k in ("LO9I_URL", "LO9I_PLUGIN", "LO9I_PLUGIN_TOKEN"))
    if not (url and name and token):
        raise OnlineError("lo9i gave this plugin no way to call others")
    try:
        answer = httpx.post(
            f"{url}/plugins/{name}/calls",
            json={"plugin": plugin, "tool": tool, "arguments": arguments},
            headers={"Authorization": f"Bearer {token}", "X-Lo9i-Client": name},
            timeout=70,
        )
        found = answer.json()
    except (httpx.HTTPError, ValueError) as e:
        raise OnlineError(f"Couldn't call {plugin}'s {tool}: {type(e).__name__}") from None
    if answer.is_error:
        raise OnlineError(str(found.get("detail") or answer.status_code), answer.status_code)
    if found["is_error"]:
        raise OnlineError(found["text"])
    return found


# --- What's kept ---


def known(conn: sqlite3.Connection, key: str) -> Any:
    """What was read last, however old; None when it never was."""
    row = conn.execute("SELECT value FROM kept WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else None


def keep(conn: sqlite3.Connection, key: str, value: Any, now: datetime | None = None) -> None:
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO kept (key, value, read_at) VALUES (?, ?, ?)",
            (key, json.dumps(value, ensure_ascii=False), (now or datetime.now(UTC)).isoformat()),
        )


def refresh(conn: sqlite3.Connection, key: str, lasts: timedelta | None, ask: Callable[[], Any]) -> bool:
    """Read it when it was never read or is older than `lasts` (None: it never changes). Whether it's another one now.
    What was kept stays when it can't be read."""
    now = datetime.now(UTC)
    row = conn.execute("SELECT value, read_at, tried_at FROM kept WHERE key = ?", (key,)).fetchone()
    if row and (lasts is None or datetime.fromisoformat(row["read_at"]) > now - lasts):
        return False
    tried = row["tried_at"] if row else known(conn, f"tried:{key}")
    if tried and datetime.fromisoformat(tried) > now - TRY_AGAIN:
        return False
    try:
        value = ask()
    except OnlineError:
        if row:
            with conn:
                conn.execute("UPDATE kept SET tried_at = ? WHERE key = ?", (now.isoformat(), key))
        else:
            keep(conn, f"tried:{key}", now.isoformat())
        raise
    keep(conn, key, value, now)
    return row is None or json.loads(row["value"]) != value
