"""Where a trip's places are, for its map: airports from the plugin's own list (airports.py), the rest from
OpenStreetMap's Nominatim, once: what it answers is kept (the `places` table), so the map needs it only the first time.

Its usage policy asks for an application that says who it is, a request a second at most, and answers kept."""

import math
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx

from . import airports
from .online import USER_AGENT, OnlineError, keep

# The bookings that go from one place to another by land, and those of something they go to (service.BOOKING_TYPES).
BY_LAND = ("bus", "train", "transfer")
ACTIVITIES = ("museum", "tour", "restaurant", "show", "other")

NOMINATIM = "https://nominatim.openstreetmap.org"
INTERVAL = 1.1
# Looked up in one go, so the page's request is answered in a few seconds; it asks again for the rest.
MOST = 6
# A place OpenStreetMap didn't know may have been added since.
ASK_AGAIN = timedelta(days=30)
# A place found by its name alone counts only this near the destination: the name may be anywhere's.
NEAR_KM = 400
# What's still a visit in a town, from its centre.
TOWN_KM = 30
# What a destination can be: not a street or a shop called like it.
_DESTINATIONS = {"boundary", "place", "natural"}
# Between destinations; a comma only when the whole isn't one place ("Bariloche, Argentina" is).
_LIST = re.compile(r"\s*(?:[;/+→]|->)\s*")
_MAYBE_LIST = re.compile(r"\s*(?:,|&|\s(?:y|e|and)\s)\s*")

Point = tuple[float, float]
# What it finds for a text, as Nominatim lists it.
Search = Callable[[str], list[dict]]

_pace = threading.Lock()
_last = 0.0


class MapError(OnlineError):
    """OpenStreetMap couldn't be asked."""


def ask(text: str) -> list[dict]:
    return _read("search", {"q": text, "limit": 5})


def lookup(id: str) -> list[dict]:
    """One by its id in OpenStreetMap: N123, W123 or R123."""
    return _read("lookup", {"osm_ids": id})


def _read(what: str, params: dict) -> list[dict]:
    global _last
    with _pace:
        time.sleep(max(0.0, _last + INTERVAL - time.monotonic()))
        try:
            answer = httpx.get(
                f"{NOMINATIM}/{what}",
                params=params | {"format": "jsonv2", "extratags": 1},
                headers={"User-Agent": USER_AGENT},
                timeout=10,
            )
            answer.raise_for_status()
            return answer.json()
        except (httpx.HTTPError, ValueError) as e:
            raise MapError(str(e)) from e
        finally:
            _last = time.monotonic()


def record(found: dict) -> dict:
    """What's kept of a place Nominatim answers, for about.py."""
    tags = found.get("extratags") or {}
    return {
        "osm": f"{str(found.get('osm_type') or ' ')[0].upper()}{found.get('osm_id', '')}".strip(),
        "type": found.get("type", ""),
        "addresstype": found.get("addresstype", ""),
        "place": tags.get("linked_place") or tags.get("place") or "",
        "name": found.get("name", ""),
        "hours": tags.get("opening_hours", ""),
        "website": tags.get("website") or tags.get("contact:website") or "",
        "wikidata": tags.get("wikidata", "") if re.fullmatch(r"Q\d+", tags.get("wikidata", "")) else "",
    }


def fitting(found: list[dict], destination: bool) -> list[dict]:
    return [r for r in found if not destination or r.get("category") in _DESTINATIONS]


def _key(text: str, destination: bool = False) -> str:
    # A destination's answer is only of some kinds, so it's kept apart.
    return f"{'destination' if destination else 'place'}:{' '.join(text.lower().split())}"


class _Finder:
    """The places kept, asking for at most `left` new ones."""

    def __init__(self, conn: sqlite3.Connection, search: Search, left: int) -> None:
        self.conn, self.search, self.left = conn, search, left
        # Whether a place was asked for that isn't looked up yet.
        self.pending = False

    def find(self, text: str, destination: bool = False) -> Point | None:
        """None when OpenStreetMap doesn't know it. Raises _Waiting when it's still to be asked."""
        key = _key(text, destination)
        row = self.conn.execute("SELECT * FROM places WHERE query = ?", (key,)).fetchone()
        if row and row["lat"] is not None:
            return row["lat"], row["lon"]
        if row and datetime.fromisoformat(row["looked_at"]) > datetime.now(UTC) - ASK_AGAIN:
            return None
        if self.left <= 0:
            self.pending = True
            raise _Waiting
        self.left -= 1
        found = fitting(self.search(text), destination)
        point = (float(found[0]["lat"]), float(found[0]["lon"])) if found else None
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO places VALUES (?, ?, ?, ?)",
                (key, *(point or (None, None)), datetime.now(UTC).isoformat()),
            )
        if found:
            keep(self.conn, f"osm:{key}", record(found[0]))
        return point


class _Waiting(Exception):
    pass


def kept(conn: sqlite3.Connection, text: str) -> Point | None:
    """Where a place is, when it was looked up already."""
    try:
        return _Finder(conn, ask, 0).find(text)
    except _Waiting:
        return None


def locate(conn: sqlite3.Connection, text: str, search: Search = ask) -> Point | None:
    return _Finder(conn, search, 1).find(text)


def trip_map(conn: sqlite3.Connection, trip: dict, search: Search = ask, most: int = 0) -> dict:
    """What the map shows: `points` (key, kind, title, detail, lat, lon), `routes` between airports, the names of the
    `destinations`, the places not found (`missing`), and `pending` when some weren't looked up yet. It looks up to
    `most` new ones; with 0, none. A `key` is what it's of: bookings/3, itinerary/5, destination/Madrid, airport/MAD. A
    saved place put on a day is that day's point, with its own key in `also`. `source`
    is how it was found, for about.py: a text's key, or its id in OpenStreetMap (id:N123); without one, at:lat,lon."""
    finder = _Finder(conn, search, most)
    points, missing, routes, used = [], [], [], {}
    names = _destinations(finder, trip["destination"])
    cities: list[Point] = []

    def add(
        key: str, kind: str, title: str, detail: str, texts: list[str], spot: dict | None = None, also: str = ""
    ) -> None:
        """Exactly where the saved place is, when it says so, else at the first of the texts that's found (near a
        destination, but for the destinations themselves)."""
        of = {"key": key, "kind": kind, "title": title, "detail": detail} | ({"also": also} if also else {})
        if spot and spot["lat"] is not None:
            at = {k: spot[k] for k in ("lat", "lon", "wikidata")}
            source = f"id:{spot['osm']}" if spot["osm"] else f"at:{spot['lat']},{spot['lon']}"
            points.append(of | at | {"source": source})
            return
        try:
            for text in dict.fromkeys(texts):
                point = finder.find(text, destination=kind == "destination")
                if point and (kind == "destination" or not cities or min(km(point, c) for c in cities) <= NEAR_KM):
                    source = _key(text, kind == "destination")
                    points.append(of | {"lat": point[0], "lon": point[1], "source": source})
                    return
            missing.append(title)
        except _Waiting:
            pass

    def there(place: str) -> list[str]:
        """One that says its city or country is that one's, before one by its name in the destination."""
        return ([place] if "," in place else []) + [f"{place}, {n}" for n in names] + [place]

    for name in names:
        add(f"destination/{name}", "destination", name, "", [name])
    cities += [(p["lat"], p["lon"]) for p in points]
    for b in trip["bookings"]:
        if b["type"] == "flight":
            ends = [airports.find(b["from_airport"]), airports.find(b["to_airport"])]
            used |= {a["iata"]: a for a in ends if a}
            if ends[0] and ends[1]:
                label = f"{b['provider']} {b['flight_number']}".strip()
                routes.append({"key": f"bookings/{b['id']}", "label": label, "from": _at(ends[0]), "to": _at(ends[1])})
        elif b["type"] in BY_LAND:
            # Where it leaves from, or where it arrives when that's far from where they go.
            if ends := [p for p in (b["from_place"], b["to_place"]) if p]:
                add(
                    f"bookings/{b['id']}",
                    b["type"],
                    b["provider"],
                    " → ".join(ends),
                    [x for p in ends for x in there(p)],
                )
        elif b["type"] in ACTIVITIES:
            # A place of its day, as one of the itinerary. A tour's or a show's name isn't a place to look for.
            texts = there(b["address"]) if b["address"] else []
            texts += [f"{b['provider']}, {n}" for n in names] if b["type"] in ("museum", "restaurant") else []
            if texts:
                add(f"bookings/{b['id']}", "place", b["provider"], b["address"], texts)
        else:
            texts = [b["address"]] if b["address"] else []
            add(
                f"bookings/{b['id']}",
                b["type"],
                b["provider"],
                b["address"],
                texts + [f"{b['provider']}, {n}" for n in names],
            )
    saved = {(s["name"], s["address"] or s["name"]): s for s in trip["spots"]}
    planned = set()
    for i in trip["itinerary"]:
        if i["place"]:
            spot = saved.get((i["title"], i["place"]))
            if spot and spot["kind"] == "tour" and not spot["address"] and spot["lat"] is None:
                planned.add(spot["id"])
                continue
            first = spot is not None and spot["id"] not in planned
            planned |= {spot["id"]} if spot else set()
            add(
                f"itinerary/{i['id']}",
                "place",
                i["title"],
                i["place"],
                there(i["place"]),
                spot,
                f"spots/{spot['id']}" if spot and first else "",
            )
    # Saved places, but those already on a day.
    for s in trip["spots"]:
        if s["id"] not in planned:
            texts = [s["address"]] if s["address"] else []
            if s["kind"] != "tour":
                texts += [f"{s['name']}, {n}" for n in names]
            elif not texts and s["lat"] is None:
                # A tour that doesn't say where it starts: its name isn't a place to look for.
                continue
            add(f"spots/{s['id']}", "spot", s["name"], s["address"], texts, s)
    points += [
        {
            "key": f"airport/{k}",
            "kind": "airport",
            "title": k,
            "detail": a["name"],
            "lat": a["lat"],
            "lon": a["lon"],
            "source": "",
        }
        for k, a in used.items()
    ]
    return {
        "points": points, "routes": routes, "destinations": names, "missing": missing, "pending": finder.pending,
    }  # fmt: skip


def _destinations(finder: _Finder, text: str) -> list[str]:
    """The places a trip's destination names: "Madrid; Lisboa", or "Madrid y Lisboa" when that isn't one place."""
    names = []
    for name in filter(None, _LIST.split(text.strip())):
        parts = [p for p in _MAYBE_LIST.split(name) if p]
        try:
            one = len(parts) < 2 or finder.find(name, destination=True) is not None
        except _Waiting:
            one = True
        names += [name] if one else parts
    return names


def _at(airport: dict) -> dict:
    return {"code": airport["iata"], "lat": airport["lat"], "lon": airport["lon"]}


def km(a: Point, b: Point) -> float:
    (lat1, lon1), (lat2, lon2) = [(math.radians(p[0]), math.radians(p[1])) for p in (a, b)]
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))
