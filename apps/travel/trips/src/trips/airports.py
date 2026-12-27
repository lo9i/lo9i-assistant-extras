"""Airports by IATA code: where each is and its timezone, from airportsdata (MIT), which comes with the plugin, so
nothing is looked up online."""

import math
import unicodedata
from functools import cache

import airportsdata


@cache
def _all() -> dict[str, dict]:
    return {code: dict(airport) for code, airport in airportsdata.load("IATA").items()}


def find(code: str | None) -> dict | None:
    """The airport's name, city, country, lat, lon and tz, or None."""
    return _all().get((code or "").strip().upper())


@cache
def timezone(lat: float, lon: float) -> str:
    """The nearest airport's: right but for a few places by a border."""

    # Flat, but near enough to tell which is nearest.
    def far(a: dict) -> float:
        across = abs(a["lon"] - lon) % 360
        return (a["lat"] - lat) ** 2 + (min(across, 360 - across) * math.cos(math.radians(lat))) ** 2

    return min(_all().values(), key=far)["tz"]


def plain(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def search(text: str, most: int = 8) -> list[dict]:
    """Airports with that code first, then those whose city starts with the text, then whose city or name has it."""
    wanted = plain(text).strip()
    if len(wanted) < 2:
        return []
    ranked = []
    for code, airport in _all().items():
        city, name = plain(airport["city"]), plain(airport["name"])
        if code.lower() == wanted:
            rank = 0
        elif city.startswith(wanted):
            rank = 1
        elif wanted in city or wanted in name:
            rank = 2
        else:
            continue
        # Among a city's, the ones called international first: the small airfields rarely are.
        ranked.append((rank, "international" not in name, code))
    return [
        {"code": code, **{k: _all()[code][k] for k in ("name", "city", "country")}}
        for *_, code in sorted(ranked)[:most]
    ]
