"""Places suggested while one is typed, OpenStreetMap's, by Photon: any near the trip's destinations for a saved place
(_spots_form.html), and towns and regions, the trip's country's first, for the itinerary (_itinerary_form.html).
Not by Nominatim, which places.py asks: its usage policy forbids searching as one types, which Photon is made for.

Photon asks for a fair use: a request a second at most, only for the last text typed, and the answers kept a while."""

import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from . import places
from .airports import plain
from .online import OnlineError, keep, known, read

PHOTON = "https://photon.komoot.io/api/"
REVERSE = "https://photon.komoot.io/reverse"
INTERVAL = 1.0
SHORTEST = 3
MOST = 5
KEPT = 500
# The same place is there more than once, as a building, its stop and its mall.
SAME_KM = 0.5
# Photon's kinds of what isn't a street, a shop or a sight, those more likely meant first.
TOWNS = ("city", "state", "county", "district")
# Photon's nearest first isn't the trip's country's first: "Valparaiso" has five elsewhere before Chile's.
RANKED = 50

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
    text = " ".join(text.lower().split())
    if len(text) < SHORTEST:
        return []
    around = _spots(conn, trip, "destination")
    params: dict[str, Any] = {"q": text, "limit": 15} | _toward(around)
    if len(around) == 1:
        params["bbox"] = _box(around[0])
    return _answer((text, *around), lambda: _listed((search or ask)(params), around))


def towns(
    conn: sqlite3.Connection, trip: dict, text: str, search: Search | None = None, typed: bool = True
) -> list[dict]:
    """The towns and regions a text may be, as `near`'s with the `place` to write for each, its `kind` (Photon's) and
    whether it's in a country of the trip or near its places (`fits`); those first, then by name, kind and distance. Raises
    OnlineError. `typed`: while it's being typed, so only the last one counts."""
    text = " ".join(text.lower().split())
    if len(text) < SHORTEST:
        return []
    destinations = _spots(conn, trip, "destination")
    around = destinations + _spots(conn, trip, "place")
    params = {"q": text, "limit": RANKED, "layer": list(TOWNS)} | _toward(destinations)

    def found() -> list[dict]:
        return _ranked((search or ask)(params), text, around, _countries(conn, destinations))

    return _answer(("towns", text, *around), found, typed)


def pin(conn: sqlite3.Connection, trip: dict, text: str, search: Search | None = None) -> dict:
    """Exactly where a text that wasn't picked from the suggestions is, when it names a city or a region of the trip's
    country or near its places: `lat`, `lon`, `osm`. {} when it doesn't, or it can't be asked."""
    try:
        found = towns(conn, trip, text, search, typed=False)
    except OnlineError:
        return {}
    for f in found:
        if f["fits"] and f["kind"] in ("city", "state") and plain(f["name"]) == _name(text):
            return {k: f[k] for k in ("lat", "lon", "osm")}
    return {}


def _spots(conn: sqlite3.Connection, trip: dict, kind: str) -> list[places.Point]:
    return [(p["lat"], p["lon"]) for p in places.trip_map(conn, trip)["points"] if p["kind"] == kind]


def _toward(around: list[places.Point]) -> dict[str, float]:
    return {"lat": around[0][0], "lon": around[0][1]} if around else {}


def _name(text: str) -> str:
    return " ".join(plain(text.split(",")[0]).split())


def _answer(key: tuple, found: Callable[[], list[dict]], typed: bool = True) -> list[dict]:
    """What's kept for the key, or what's `found` now, at Photon's pace."""
    global _last, _typed
    _typed += typed
    turn = _typed
    with _pace:
        if key in _kept:
            _kept.move_to_end(key)
            return _kept[key]
        time.sleep(max(0.0, _last + INTERVAL - time.monotonic()))
        if typed and turn != _typed:
            return []
        try:
            answer = found()
        finally:
            _last = time.monotonic()
        _kept[key] = answer
        if len(_kept) > KEPT:
            _kept.popitem(last=False)
        return answer


def _countries(conn: sqlite3.Connection, around: list[places.Point]) -> set[str]:
    """The countries (ISO) the destinations are in, asked once for each; without those that can't be asked."""
    codes = set()
    for lat, lon in around:
        key = f"country-at:{lat:.3f},{lon:.3f}"
        code = known(conn, key)
        if code is None:
            time.sleep(INTERVAL)
            try:
                features = read(REVERSE, {"lat": lat, "lon": lon}).json()["features"]
            except OnlineError:
                continue
            code = features[0]["properties"].get("countrycode", "") if features else ""
            keep(conn, key, code)
        codes.add(code)
    return codes - {""}


def _ranked(features: list[dict], text: str, around: list[places.Point], countries: set[str]) -> list[dict]:
    found: list[tuple[tuple, dict]] = []
    for feature in features:
        p = feature["properties"]
        lon, lat = feature["geometry"]["coordinates"]
        name, kind = p.get("name"), p.get("type")
        if not name or kind not in TOWNS:
            continue
        away = min((places.km((lat, lon), at) for at in around), default=0.0)
        fits = p.get("countrycode") in countries or (bool(around) and away <= places.NEAR_KM)
        parts = (p.get("county") if kind == "district" else None, p.get("state"), p.get("country"))
        address = ", ".join(dict.fromkeys(part for part in parts if part and part != name))
        one = {
            "name": name, "address": address, "place": ", ".join(filter(None, (name, address))), "lat": lat, "lon": lon,
            "osm": f"{p.get('osm_type', '')}{p.get('osm_id', '')}", "kind": kind, "fits": fits,
        }  # fmt: skip
        order = (not fits, not plain(name).startswith(_name(text)), TOWNS.index(kind), away)
        found.append((order, one))
    # The same town may be there twice, as its area and its municipality's.
    best: dict[str, dict] = {}
    for _, one in sorted(found, key=lambda f: f[0]):
        best.setdefault(one["place"], one)
    return list(best.values())[:MOST]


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
