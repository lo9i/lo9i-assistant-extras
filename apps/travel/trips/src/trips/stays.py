"""Where a trip's nights are spent, and how far each place's clock is from home's. Nobody writes it: it comes from the
hotels, the flights and the destination, so it follows them as they change.

A night belongs to the place where one is at 4 in the morning after it: its hotel's, else where the last flight landed.
Nights at home, before the first flight or after the one back, aren't the trip's."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import NamedTuple
from zoneinfo import ZoneInfo

from . import airports
from .places import Point, km

# An airport, or a hotel, this near a destination is that destination's.
NEAR_KM = 70
MORNING = "04:00"


class Place(NamedTuple):
    # place, flight (a night on board) or unknown.
    kind: str
    name: str
    # The map's point it's at (places.py).
    key: str | None = None
    timezone: str | None = None
    country: str | None = None


ON_BOARD, UNKNOWN = Place("flight", ""), Place("unknown", "")


def of(trip: dict, found: dict, today: date | None = None) -> list[dict]:
    """The trip's places in order, each time it's in one, by what its map `found` (places.trip_map). Destinations no
    night is spent in yet come after, with 0 nights.

    `difference_minutes` is how far the place's clock is ahead of home's (behind, below zero) when they're there. Home
    is the city the first flight leaves from (`compared_to`); without one, wherever this computer is (None)."""
    where = _Where(trip, found)
    legs: list[dict] = []
    last = None
    for night in _nights(trip):
        place, hotel = where.at(night)
        if place is None:
            last = None
            continue
        if last != place:
            legs.append(_leg(place) | {"start_date": night.isoformat()})
        last, leg = place, legs[-1]
        leg["nights"] += 1
        leg["end_date"] = (night + timedelta(days=1)).isoformat()
        if hotel is None:
            leg["nights_without_hotel"] += 1
        elif hotel not in leg["hotels"]:
            leg["hotels"].append(hotel)
    slept = {leg["place"] for leg in legs}
    legs += [_leg(where.destination(name)) for name in found["destinations"] if name not in slept]
    for leg in legs:
        day = leg["start_date"] or trip["start_date"] or (today or date.today()).isoformat()
        leg["difference_minutes"] = _difference(day, leg["timezone"], where.home["tz"] if where.home else None)
        leg["home_country"] = where.home["country"] if where.home else None
        leg["compared_to"] = (where.home["city"] or where.home["iata"]) if where.home else None
    return legs


def _leg(place: Place) -> dict:
    return {
        "kind": place.kind, "place": place.name, "key": place.key, "timezone": place.timezone,
        "country": place.country, "nights": 0, "start_date": None, "end_date": None, "hotels": [],
        "nights_without_hotel": 0,
    }  # fmt: skip


def _nights(trip: dict) -> Iterator[date]:
    """The trip's, or, when it lacks a date, those its flights and hotels span."""
    first, last = trip["start_date"], trip["end_date"]
    if not (first and last):
        booked = [b for b in trip["bookings"] if b["type"] in ("flight", "hotel")]
        days = [d for b in [trip, *booked] for d in (b["start_date"], b["end_date"]) if d]
        if not days:
            return
        first, last = first or min(days), last or max(days)
    night = date.fromisoformat(first)
    while night < date.fromisoformat(last):
        yield night
        night += timedelta(days=1)


def nights_of(trip: dict) -> int:
    return sum(1 for _ in _nights(trip))


def _difference(day: str, there: str | None, home: str | None) -> int | None:
    if there is None:
        return None
    noon = datetime.fromisoformat(f"{day}T12:00")
    at_home = noon.replace(tzinfo=ZoneInfo(home)) if home else noon.astimezone()
    # The same clock reading comes earlier where the clock is ahead.
    ahead = at_home.astimezone(UTC) - noon.replace(tzinfo=ZoneInfo(there)).astimezone(UTC)
    return round(ahead.total_seconds() / 60)


class _Where:
    def __init__(self, trip: dict, found: dict) -> None:
        self.names: list[str] = found["destinations"]
        self.spots: dict[str, Point] = {p["key"]: (p["lat"], p["lon"]) for p in found["points"]}
        self.hotels = [b for b in trip["bookings"] if b["type"] == "hotel" and b["start_date"] and b["end_date"]]
        self.flights = [
            (f, start, end)
            for f in trip["bookings"]
            if f["type"] == "flight" and f["start_date"]
            and (start := airports.find(f["from_airport"])) and (end := airports.find(f["to_airport"]))
        ]  # fmt: skip
        self.home = None
        # One that only flies back leaves from its destination.
        if self.flights and not self._destination_of(_spot(self.flights[0][1]), self.flights[0][1]["city"]):
            self.home = self.flights[0][1]

    def at(self, night: date) -> tuple[Place | None, str | None]:
        """Where that night is spent (None at home), and its hotel."""
        day = night.isoformat()
        wakes = f"{(night + timedelta(days=1)).isoformat()}T{MORNING}"
        airport = self.flights[0][1] if self.flights else None
        on_board = False
        for flight, _, end in self.flights:
            if _moment(flight, "start") <= wakes:
                on_board = _moment(flight, "end") > wakes
                airport = airport if on_board else end
        hotel = next((h for h in reversed(self.hotels) if h["start_date"] <= day < h["end_date"]), None)
        if hotel:
            return self._hotel(hotel, airport), hotel["provider"]
        if on_board:
            return ON_BOARD, None
        if airport:
            return None if self._is_home(airport) else self._airport(airport), None
        return self.destination(self.names[0]) if len(self.names) == 1 else UNKNOWN, None

    def destination(self, name: str) -> Place:
        key = f"destination/{name}"
        spot = self.spots.get(key)
        return _placed(name, key, spot)

    def _hotel(self, hotel: dict, airport: dict | None) -> Place:
        key = f"bookings/{hotel['id']}"
        spot = self.spots.get(key)
        if spot and (name := self._destination_of(spot)):
            return self.destination(name)
        if airport and not self._is_home(airport) and (not spot or km(spot, _spot(airport)) <= NEAR_KM):
            return self._airport(airport)
        if not spot and len(self.names) == 1:
            return self.destination(self.names[0])
        return _placed(hotel["provider"], key, spot)

    def _airport(self, airport: dict) -> Place:
        name = self._destination_of(_spot(airport), airport["city"])
        if name:
            place = self.destination(name)
            return place if place.timezone else place._replace(timezone=airport["tz"], country=airport["country"])
        return Place(
            "place", airport["city"] or airport["iata"], f"airport/{airport['iata']}", airport["tz"], airport["country"]
        )

    def _is_home(self, airport: dict) -> bool:
        return self.home is not None and km(_spot(airport), _spot(self.home)) <= NEAR_KM

    def _destination_of(self, spot: Point, city: str = "") -> str | None:
        """The nearest destination to a spot, if it's near; by the city's name while the map hasn't found them."""
        near = [(km(spot, at), n) for n in self.names if (at := self.spots.get(f"destination/{n}"))]
        if near and min(near)[0] <= NEAR_KM:
            return min(near)[1]
        unplaced = [n for n in self.names if f"destination/{n}" not in self.spots]
        return next((n for n in unplaced if city and airports.plain(city) in airports.plain(n)), None)


def _placed(name: str, key: str, spot: Point | None) -> Place:
    near = airports.nearest(*spot) if spot else {"tz": None, "country": None}
    return Place("place", name, key, near["tz"], near["country"])


def _spot(airport: dict) -> Point:
    return airport["lat"], airport["lon"]


def _moment(flight: dict, end: str) -> str:
    """When it leaves or lands, by the clock there; what isn't known is taken as the same day, at noon."""
    return f"{flight[f'{end}_date'] or flight['start_date']}T{flight[f'{end}_time'] or '12:00'}"
