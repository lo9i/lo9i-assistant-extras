"""A trip's packing list: made from how long it is, its weather and whether it leaves the country, then the user's to
change; and the lists kept by name to use again on another trip."""

import json
import sqlite3
from typing import Any

from . import service
from .service import NotFound, ValidationError
from .words import Words

# More than this and they wash.
MOST_DAYS = 8
WARM, HOT, COLD, FREEZING = 22, 27, 14, 6
RAINY = 40


def suggested(t: Words, trip: dict, weather: dict[str, dict]) -> list[str]:
    """In the user's language, the documents first."""
    nights = max(t.nights(trip), sum(s["nights"] for s in trip["stays"])) or 3
    days = min(nights + 1, MOST_DAYS)
    highs, lows = [w["high"] for w in weather.values()], [w["low"] for w in weather.values()]
    abroad = any(s["country"] and s["country"] != s["home_country"] for s in trip["stays"])
    flies = any(b["type"] == "flight" for b in trip["bookings"])
    drives = any(b["type"] == "rental" for b in trip["bookings"])
    names = ["passport" if abroad else "id_card", "cards"]
    names += ["insurance", "adapter"] if abroad else []
    names += ["license"] if drives else []
    counted = {"underwear": days, "socks": days, "tshirts": days, "trousers": max(1, round(days / 3))}
    names += ["shoes", "sleepwear", "toiletries", "medicine", "charger", "power_bank", "headphones"]
    if not weather or max(highs) >= WARM:
        names += ["sunscreen", "sunglasses", "cap"]
        counted["shorts"] = max(1, round(days / 3))
    if weather and max(highs) >= HOT:
        names += ["swimsuit", "sandals"]
    if not weather or min(lows) < COLD + 4:
        names += ["sweater"]
    if weather and min(lows) < COLD:
        names += ["jacket"]
    if weather and min(lows) < FREEZING:
        names += ["thermals", "gloves", "beanie", "scarf"]
    if any((w["rain"] or 0) >= RAINY for w in weather.values()):
        names += ["raincoat", "umbrella"]
    if flies:
        names += ["neck_pillow", "liquids_bag"]
    clothes = [f"{t(f'pack_{n}')} × {many}" for n, many in counted.items()]
    documents = [n for n in names if n in ("passport", "id_card", "cards", "insurance", "license")]
    return [t(f"pack_{n}") for n in documents] + clothes + [t(f"pack_{n}") for n in names if n not in documents]


def of(conn: sqlite3.Connection, trip_id: str) -> list[dict]:
    rows = conn.execute("SELECT id, item, done FROM packing WHERE trip_id = ? ORDER BY id", (trip_id,))
    return [dict(r) | {"done": bool(r["done"])} for r in rows]


def add(conn: sqlite3.Connection, trip_id: str, items: list[str]) -> list[dict]:
    """Those it doesn't have yet."""
    service.get_trip(conn, trip_id)
    has = {service.slugify(p["item"]) for p in of(conn, trip_id)}
    with conn:
        for item in (" ".join(i.split())[:200] for i in items):
            if item and service.slugify(item) not in has:
                has.add(service.slugify(item))
                conn.execute("INSERT INTO packing (trip_id, item) VALUES (?, ?)", (trip_id, item))
    return of(conn, trip_id)


def mark(conn: sqlite3.Connection, id: int, done: bool, trip_id: str | None = None) -> None:
    _change(conn, "UPDATE packing SET done = :done WHERE id = :id", id, trip_id, done=int(done))


def remove(conn: sqlite3.Connection, id: int, trip_id: str | None = None) -> None:
    _change(conn, "DELETE FROM packing WHERE id = :id", id, trip_id)


def _change(conn: sqlite3.Connection, statement: str, id: int, trip_id: str | None, **values: Any) -> None:
    with conn:
        where = " AND (:trip IS NULL OR trip_id = :trip)"
        if not conn.execute(statement + where, {"id": id, "trip": trip_id, **values}).rowcount:
            raise NotFound(f"no packing item {id}; get_trip lists each trip's")


def templates(conn: sqlite3.Connection) -> list[str]:
    return [r["name"] for r in conn.execute("SELECT name FROM packing_templates ORDER BY name")]


def save_template(conn: sqlite3.Connection, trip_id: str, name: str) -> None:
    """The trip's list, to use on others; it replaces the one by that name."""
    items = [p["item"] for p in of(conn, trip_id)]
    if not name.strip() or not items:
        raise ValidationError("a template needs a name and a trip with a packing list", "required")
    with conn:
        conn.execute("INSERT OR REPLACE INTO packing_templates VALUES (?, ?)", (name.strip()[:60], json.dumps(items)))


def template(conn: sqlite3.Connection, name: str) -> list[str]:
    row = conn.execute("SELECT items FROM packing_templates WHERE name = ?", (name,)).fetchone()
    if not row:
        raise NotFound(f"no packing template {name!r}, templates: {templates(conn)}")
    return json.loads(row["items"])


def remove_template(conn: sqlite3.Connection, name: str) -> None:
    template(conn, name)
    with conn:
        conn.execute("DELETE FROM packing_templates WHERE name = ?", (name,))
