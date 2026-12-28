"""Places suggested while one is typed (_spots_form.html), near the trip's destinations: OpenStreetMap's, by Photon.
Not by Nominatim, which places.py asks: its usage policy forbids searching as one types, which Photon is made for.

Photon asks for a fair use: a request a second at most, only for the last text typed, and the answers kept a while."""

import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from . import places
from .online import read

PHOTON = "https://photon.komoot.io/api/"
INTERVAL = 1.0
SHORTEST = 3
MOST = 5
KEPT = 500
# The same place is there more than once, as a building, its stop and its mall.
SAME_KM = 0.5

Search = Callable[[dict[str, Any]], list[dict]]

_pace = threading.Lock()
_last = 0.0
_typed = 0
_kept: OrderedDict[tuple, list[dict]] = OrderedDict()


def ask(params: dict[str, Any]) -> list[dict]:
    return read(PHOTON, params).json()["features"]


def near(conn: sqlite3.Connection, trip: dict, text: str, search: Search | None = None) -> list[dict]:
    """The places a text may be (`name`, `address`, `lat`, `lon`, `osm`), those within places.NEAR_KM of a destination when the
    map found any. Raises OnlineError.
    A text that another one, typed after it, left behind gets none."""
    global _last, _typed
    text = " ".join(text.lower().split())
    if len(text) < SHORTEST:
        return []
    around = [
        (p["lat"], p["lon"]) for p in places.trip_map(conn, trip)["points"] if p["kind"] == "destination"
    ]  # fmt: skip
    key = (text, *around)
    _typed += 1
    turn = _typed
    with _pace:
        if key in _kept:
            _kept.move_to_end(key)
            return _kept[key]
        time.sleep(max(0.0, _last + INTERVAL - time.monotonic()))
        if turn != _typed:
            return []
        params: dict[str, Any] = {"q": text, "limit": 15}
        if around:
            params |= {"lat": around[0][0], "lon": around[0][1]}
        if len(around) == 1:
            params["bbox"] = _box(around[0])
        try:
            found = _listed((search or ask)(params), around)
        finally:
            _last = time.monotonic()
        _kept[key] = found
        if len(_kept) > KEPT:
            _kept.popitem(last=False)
        return found


def _box(at: places.Point) -> str:
    """Around a destination, some 400 km each way up and down; wider than it needs across, `_listed` measures it."""
    (lat, lon), up, across = at, 4, 8
    west, east = max(-180, lon - across), min(180, lon + across)
    return f"{west:.4f},{max(-90, lat - up):.4f},{east:.4f},{min(90, lat + up):.4f}"


def _listed(features: list[dict], around: list[places.Point]) -> list[dict]:
    found: list[dict] = []
    for feature in features:
        p = feature["properties"]
        lon, lat = feature["geometry"]["coordinates"]
        street = " ".join(filter(None, (p.get("street"), p.get("housenumber"))))
        name = p.get("name") or street
        if not name or (around and min(places.km((lat, lon), c) for c in around) > places.NEAR_KM):
            continue
        if any(f["name"] == name and places.km((lat, lon), (f["lat"], f["lon"])) < SAME_KM for f in found):
            continue
        parts = (street, p.get("district"), p.get("city"), p.get("state"), p.get("country"))
        address = ", ".join(dict.fromkeys(part for part in parts if part and part != name))
        osm = f"{p.get('osm_type', '')}{p.get('osm_id', '')}"
        found.append({"name": name, "address": address, "lat": lat, "lon": lon, "osm": osm})
    return found[:MOST]
