"""What the user is told without asking, through lo9i's plugin notices (lo9i's docs/plugin-notices.md): a flight's
web check-in opening, when to leave for its airport (leave.py), and, the morning of a hotel or rental, its code and
address. The server.yaml declares `notify: true`, so lo9i gives the plugin's processes its address and a token for this
alone, and sends each notice to the user's own chat on the channels named.

Nothing is scheduled ahead: background.py looks every minute at what's due by the bookings as they are (`tell`). So a
flight that's added, moved or removed has its reminder added, moved or removed with it, and one due while the computer
slept goes out when it wakes, if it's still of use. What was sent is kept (the `reminders` table), so it's told once;
one no channel took is tried again."""

import logging
import os
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from . import checkin, db, leave, service
from .words import Words

log = logging.getLogger(__name__)

TIMEOUT = 90.0
# Unless the settings say others. WhatsApp's is the user's chat with themself, which doesn't ring.
CHANNELS = ("telegram",)
# A stay's reminder: from when on its day, and how long it's still of use.
STAY_HOUR = "09:00"
STAY_USEFUL = timedelta(hours=8)
# How long after it was time to leave it still says so.
LEAVE_USEFUL = timedelta(hours=1)


@dataclass(frozen=True)
class Reminder:
    booking_id: int
    kind: str
    # What it's about: the departure, or the stay's day.
    event: str
    text: str


def due(conn: sqlite3.Connection, now: datetime | None = None) -> list[Reminder]:
    """What's to be told now and wasn't."""
    now = now or datetime.now(UTC)
    t = Words(db.setting(conn, "language"))
    # A day before, since the day may have started elsewhere.
    since = (now - timedelta(days=1)).date().isoformat()
    found = []
    rows = conn.execute(
        "SELECT b.*, t.name AS trip_name FROM bookings b JOIN trips t ON t.id = b.trip_id WHERE b.start_date >= ?",
        (since,),
    ).fetchall()
    for row in map(dict, rows):
        if row["type"] == "flight":
            found += _to_leave(conn, t, row, now)
            at, until = checkin.opening(conn, row, service.slugify(row["provider"])), checkin.departure(row)
            if row["checked_in"] or not at:
                continue
            reminder = Reminder(row["id"], "checkin", service.departure_key(row), t.checkin_notice(row))
        elif row["type"] in ("hotel", "rental"):
            at = checkin.at_airport(row["start_date"], STAY_HOUR, _arrived_at(conn, row))
            until = at + STAY_USEFUL
            reminder = Reminder(row["id"], "stay", row["start_date"], t.stay_notice(row))
        else:
            continue
        if until and at <= now < until and not _told(conn, reminder, at):
            found.append(reminder)
    return found


def _to_leave(conn: sqlite3.Connection, t: Words, flight: dict, now: datetime) -> list[Reminder]:
    left = checkin.departure(flight)
    if not left or not left - timedelta(days=1) <= now < left:
        return []
    planned = leave.plan(conn, service.get_trip(conn, flight["trip_id"]), flight)
    if not planned or not leave.reminder_at(planned) <= now < planned["leave_at"] + LEAVE_USEFUL:
        return []
    # Told once a departure, though the drive is read again and comes out a little different.
    event = service.departure_key(flight)
    reminder = Reminder(flight["id"], "leave", event, t.leave_notice(flight, planned))
    return [] if _told(conn, reminder, left - timedelta(days=2)) else [reminder]


def _arrived_at(conn: sqlite3.Connection, stay: dict) -> str | None:
    """The airport of the trip's last flight to land by the stay's day: whose clock the stay goes by."""
    row = conn.execute(
        """SELECT to_airport FROM bookings WHERE trip_id = ? AND type = 'flight' AND to_airport IS NOT NULL
           AND COALESCE(end_date, start_date) <= ? ORDER BY start_date DESC, start_time DESC LIMIT 1""",
        (stay["trip_id"], stay["start_date"]),
    ).fetchone()
    return row["to_airport"] if row else None


def _told(conn: sqlite3.Connection, reminder: Reminder, at: datetime) -> bool:
    """Told since `at`: when check-in turned out to open later than was told, it's told again then."""
    row = conn.execute(
        "SELECT sent_at FROM reminders WHERE booking_id = ? AND kind = ? AND event = ?",
        (reminder.booking_id, reminder.kind, reminder.event),
    ).fetchone()
    return row is not None and datetime.fromisoformat(row["sent_at"]) >= at


def record(conn: sqlite3.Connection, reminder: Reminder, now: datetime | None = None) -> None:
    sent = (now or datetime.now(UTC)).isoformat()
    with conn:
        # Not one of a booking removed while it was being sent.
        conn.execute(
            "INSERT OR REPLACE INTO reminders SELECT id, ?, ?, ? FROM bookings WHERE id = ?",
            (reminder.kind, reminder.event, sent, reminder.booking_id),
        )


def channels(env: Mapping[str, str]) -> list[str]:
    named = [c.strip().lower() for c in env.get("TRIPS_CHANNELS", "").split(",") if c.strip()]
    return named or list(CHANNELS)


def send(text: str, env: Mapping[str, str] | None = None) -> bool:
    """Whether a channel took it. Never raises: what went wrong is logged."""
    env = os.environ if env is None else env
    url, plugin, token = env.get("LO9I_URL"), env.get("LO9I_PLUGIN"), env.get("LO9I_PLUGIN_TOKEN")
    if not (url and plugin and token):
        log.warning("lo9i gave this plugin no way to send notices")
        return False
    try:
        answer = httpx.post(
            f"{url}/plugins/{plugin}/notices",
            json={"text": text, "channels": channels(env)},
            headers={"Authorization": f"Bearer {token}", "X-Lo9i-Client": plugin},
            timeout=TIMEOUT,
        )
        answer.raise_for_status()
        deliveries = answer.json()["deliveries"]
    except (httpx.HTTPError, ValueError, KeyError) as e:
        log.warning("The reminder wasn't sent: %s", e)
        return False
    if not any(d["ok"] for d in deliveries):
        log.warning("No channel took the reminder: %s", "; ".join(f"{d['channel']}: {d['detail']}" for d in deliveries))
        return False
    return True


def tell(sender: Callable[[str], bool] = send) -> bool:
    """Send what's due. False when one wasn't taken."""
    conn = db.connect()
    try:
        for reminder in due(conn):
            if not sender(reminder.text):
                return False
            record(conn, reminder)
        return True
    finally:
        conn.close()
