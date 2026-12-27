"""The weather on each day of a trip, where they are that day: Open-Meteo's forecast (free, no key), which reaches 15
days ahead, and until then what the same days were like the last three years, marked as usual."""

import sqlite3
from datetime import date, timedelta
from typing import Any

from .online import known, read, refresh

FORECAST = "https://api.open-meteo.com/v1/forecast"
ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
AHEAD = 15
LASTS = timedelta(hours=3)
YEARS = 3
# The days around each one that say what's usual on it.
AROUND = 2
# A day it usually rains more than this counts as rainy.
WET_MM = 1.0

Point = tuple[float, float]


def where(trip: dict, found: dict) -> dict[str, tuple[Point, str]]:
    """Where they are each day of the trip: its place on the map `found` (places.trip_map) and its name."""
    spots = {p["key"]: (round(p["lat"], 2), round(p["lon"], 2)) for p in found["points"]}
    stays = [s for s in trip["stays"] if s["start_date"] and s["key"] in spots]
    days: dict[str, tuple[Point, str]] = {}
    for stay in stays:
        day, last = date.fromisoformat(stay["start_date"]), date.fromisoformat(stay["end_date"])
        # The day they leave is the next place's, when there is one.
        while day <= last:
            days[day.isoformat()] = (spots[stay["key"]], stay["place"])
            day += timedelta(days=1)
    return days


def by_day(conn: sqlite3.Connection, trip: dict, found: dict) -> dict[str, dict]:
    """Each day's `high`, `low`, `rain` (its chance, %), `kind` (its icon) and `place`, with `usual` when it isn't a
    forecast; the days not known yet are left out."""
    out = {}
    for day, (point, place) in where(trip, found).items():
        said = (known(conn, _forecast_key(point)) or {}).get(day)
        found_day = said or known(conn, _usual_key(point, day))
        if found_day:
            out[day] = found_day | {"place": place, "usual": not said}
    return out


def update(conn: sqlite3.Connection, trip: dict, found: dict, today: date | None = None) -> bool:
    """Read what's missing or old. Whether anything changed. Raises OnlineError."""
    today = today or date.today()
    days = {d: point for d, (point, _) in where(trip, found).items() if date.fromisoformat(d) >= today}
    near = {p for d, p in days.items() if date.fromisoformat(d) <= today + timedelta(days=AHEAD)}
    changed = [refresh(conn, _forecast_key(p), LASTS, lambda p=p: _forecast(p)) for p in near]
    far = {(p, d) for d, p in days.items() if date.fromisoformat(d) > today + timedelta(days=AHEAD)}
    for point in {p for p, _ in far}:
        theirs = sorted(d for p, d in far if p == point)
        if any(known(conn, _usual_key(point, d)) is None for d in theirs):
            changed.append(_keep_usual(conn, point, theirs, today))
    return any(changed)


def _forecast_key(point: Point) -> str:
    return f"forecast:{point[0]},{point[1]}"


def _usual_key(point: Point, day: str) -> str:
    return f"usual:{point[0]},{point[1]}:{day[5:]}"


def _forecast(point: Point) -> dict[str, dict]:
    daily = _daily(FORECAST, point, "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                   forecast_days=AHEAD + 1)  # fmt: skip
    rows = zip(*(daily[k] for k in daily), strict=True)
    return {
        day: {"high": round(high), "low": round(low), "rain": rain, "kind": kind(code)}
        for day, code, high, low, rain in rows
        if high is not None and low is not None
    }


def _keep_usual(conn: sqlite3.Connection, point: Point, days: list[str], today: date) -> bool:
    """What the same days were like, a request per year; kept for good."""
    first, last = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
    seen: dict[str, tuple[float, float, float]] = {}
    # The archive is some days behind, so for the days just after today's last year may still be missing.
    whole = [b for b in range(1, YEARS + 2) if _years_before(last, b) + timedelta(days=AROUND + 7) <= today]
    for back in whole[:YEARS]:
        start, end = (_years_before(d, back) for d in (first, last))
        daily = _daily(
            ARCHIVE, point, "temperature_2m_max,temperature_2m_min,precipitation_sum",
            start_date=(start - timedelta(days=AROUND)).isoformat(), end_date=(end + timedelta(days=AROUND)).isoformat(),
        )  # fmt: skip
        for day, high, low, rain in zip(*(daily[k] for k in daily), strict=True):
            if high is not None and low is not None:
                seen[day] = (high, low, rain or 0)
    for day in days:
        near = [
            seen[d]
            for back in whole[:YEARS]
            for off in range(-AROUND, AROUND + 1)
            if (d := (_years_before(date.fromisoformat(day), back) + timedelta(days=off)).isoformat()) in seen
        ]
        if near:
            wet = round(100 * sum(r > WET_MM for *_, r in near) / len(near))
            high, low = (round(sum(v[i] for v in near) / len(near)) for i in (0, 1))
            value = {
                "high": high,
                "low": low,
                "rain": wet,
                "kind": "rain" if wet >= 50 else "partly" if wet >= 20 else "sun",
            }
            refresh(conn, _usual_key(point, day), None, lambda value=value: value)
    return bool(seen)


def _years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February.
        return day.replace(year=day.year - years, day=28)


def _daily(url: str, point: Point, what: str, **params: Any) -> dict[str, list]:
    asked = {"latitude": point[0], "longitude": point[1], "daily": what, "timezone": "auto"}
    return read(url, asked | params).json()["daily"]


def kind(code: int | None) -> str:
    """A WMO weather code as one of the page's icons."""
    for most, name in ((0, "sun"), (2, "partly"), (3, "cloud"), (48, "fog"), (67, "rain"), (77, "snow"), (82, "rain"),
                       (86, "snow")):  # fmt: skip
        if (code or 0) <= most:
            return name
    return "storm"
