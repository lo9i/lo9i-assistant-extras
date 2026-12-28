"""What a place on the map is: its type, opening hours and website, OpenStreetMap's, and a summary in the
page's language, Wikipedia's or Wikivoyage's (wiki.py). Read once it's saved, after the page is drawn (view.py's update) or when
its details are opened, and kept."""

import re
import sqlite3
import threading
from datetime import timedelta

from . import places, wiki
from .online import known, refresh

LASTS = timedelta(days=30)
# The map's points it tells about (places.trip_map).
KINDS = ("destination", "place", "spot")
TOWNS = {"city", "town", "village", "municipality"}
# Something by the same name this near is the same place.
SAME_KM = 1

_reading = threading.Lock()


def of(conn: sqlite3.Connection, point: dict, lang: str) -> dict | None:
    """What's kept about a point of the map; None when it wasn't read yet."""
    record = known(conn, f"osm:{point['source']}") if point["kind"] in KINDS else None
    if record is None:
        return None
    id = _item(point, record)
    article = known(conn, f"about:{lang}:{id}") if id else {}
    if article is None:
        return None
    website = record.get("website") or ""
    return {
        "type": record.get("type", ""),
        "town": record.get("addresstype") in TOWNS or record.get("place") in TOWNS,
        "hours": record.get("hours", ""),
        # Anyone writes it in OpenStreetMap: only an address of the web is a link.
        "website": website if re.match(r"https?://", website) else "",
        **{k: article.get(k, "") for k in ("description", "summary", "url", "source")},
    }


def update(conn: sqlite3.Connection, points: list[dict], lang: str) -> bool:
    """Read what isn't kept of them, or is old. Whether anything changed. Raises OnlineError."""
    changed = False
    # Two readings at once (a place added after another) would ask for the same.
    with _reading:
        for point in points:
            if point["kind"] not in KINDS:
                continue
            key = f"osm:{point['source']}"
            changed |= refresh(conn, key, LASTS, lambda p=point: _record(p))
            if id := _item(point, known(conn, key) or {}):
                changed |= refresh(conn, f"about:{lang}:{id}", LASTS, lambda id=id: wiki.article(id, lang))
    return changed


def towns(conn: sqlite3.Connection, points: list[dict]) -> list[dict]:
    """The cities and towns among them, once each: `key` (the map's), `id`, `name`, `wikidata`, `lat`, `lon`."""
    found: dict[str, dict] = {}
    for p in points:
        record = known(conn, f"osm:{p['source']}") if p["kind"] in KINDS else None
        if record and (record.get("addresstype") in TOWNS or record.get("place") in TOWNS):
            item = _item(p, record)
            town = {"key": p["key"], "id": item or record["osm"], "name": record.get("name") or p["title"]}
            found.setdefault(town["id"], town | {"wikidata": item, "lat": p["lat"], "lon": p["lon"]})
    return list(found.values())


def item(conn: sqlite3.Connection, point: dict) -> str:
    """Wikidata's of a point of the map, by what's kept; "" without one."""
    return _item(point, known(conn, f"osm:{point['source']}") or {})


def _item(point: dict, record: dict) -> str:
    return point.get("wikidata") or record.get("wikidata") or ""


def _record(point: dict) -> dict:
    """OpenStreetMap's of a point: by its id there, or by the text it was found with. {} when it has none."""
    how, _, text = point["source"].partition(":")
    if how == "id":
        found = places.lookup(text)
    elif how == "at":
        found = [
            r for r in places.ask(", ".join(filter(None, (point["title"], point["detail"]))))
            if places.km((float(r["lat"]), float(r["lon"])), (point["lat"], point["lon"])) <= SAME_KM
        ]  # fmt: skip
    else:
        found = places.fitting(places.ask(text), how == "destination")
    return places.record(found[0]) if found else {}
