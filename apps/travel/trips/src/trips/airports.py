"""Airports by IATA code: where each is and its timezone, from airportsdata (MIT), which comes with the plugin, so
nothing is looked up online."""

import math
import unicodedata
from functools import cache

import airportsdata


# Where airportsdata is 5 km off or more, or has an airport where it was before it moved: its large and medium ones
# compared with OurAirports' (ourairports.com/data, public domain) on 2026-12-27.
_MOVED = {
    "ANR": (51.1907, 4.4632),
    "BRU": (50.9014, 4.4844),
    "CIF": (42.1597, 118.841),
    "CRL": (50.462, 4.4596),
    "DLZ": (43.6086, 104.3677),
    "ENO": (-27.2275, -55.8376),
    "ENY": (36.4794, 109.4641),
    "EOR": (6.7157, -61.6388),
    "EOZ": (7.0597, -69.4967),
    "FKQ": (-2.9205, 132.267),
    "FON": (10.4693, -84.5791),
    "GAE": (33.7337, 9.9194),
    "GDO": (7.2108, -70.7564),
    "GWD": (25.2967, 62.4988),
    "HET": (40.4797, 111.5731),
    "HNY": (26.7221, 112.618),
    "HZG": (33.1335, 107.2038),
    "IMQ": (39.1913, 44.9285),
    "IQM": (38.2345, 85.4655),
    "ISG": (24.3964, 124.245),
    "JNZ": (40.936, 121.2771),
    "KHT": (33.2846, 69.8073),
    "KJK": (50.8189, 3.2096),
    "KMG": (25.1103, 102.9367),
    "KRL": (41.615, 86.1408),
    "LGG": (50.6386, 5.4439),
    "LYG": (34.4141, 119.179),
    "LZO": (29.0304, 105.4684),
    "MYQ": (12.2298, 76.6537),
    "NAM": (-3.1432, 126.9765),
    "NEU": (20.4184, 104.067),
    "OHS": (24.386, 56.6254),
    "OST": (51.1998, 2.8747),
    "OZG": (30.2658, -5.8608),
    "RIB": (-11.0094, -66.0755),
    "SHS": (30.2928, 112.4485),
    "TMO": (7.2494, -61.5289),
    "TNH": (42.0484, 125.734),
    "WCH": (-42.7819, -72.835),
    "ZAT": (27.2058, 103.6915),
    "ZHA": (21.4817, 110.5903),
    "ZKP": (65.7485, 150.8889),
    "ZYI": (27.8107, 107.2472),
}


@cache
def _all() -> dict[str, dict]:
    found = {code: dict(airport) for code, airport in airportsdata.load("IATA").items()}
    for code, (lat, lon) in _MOVED.items():
        found[code] |= {"lat": lat, "lon": lon}
    return found


def find(code: str | None) -> dict | None:
    """The airport's name, city, country, lat, lon and tz, or None."""
    return _all().get((code or "").strip().upper())


@cache
def countries() -> list[str]:
    """Their two-letter codes."""
    return sorted({a["country"] for a in _all().values() if a["country"]})


@cache
def nearest(lat: float, lon: float) -> dict:
    """Whose timezone and country a place has: right but for a few by a border."""

    # Flat, but near enough to tell which is nearest.
    def far(a: dict) -> float:
        across = abs(a["lon"] - lon) % 360
        return (a["lat"] - lat) ** 2 + (min(across, 360 - across) * math.cos(math.radians(lat))) ** 2

    return min(_all().values(), key=far)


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
