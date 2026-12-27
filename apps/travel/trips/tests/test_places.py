import pytest
from helpers import FLIGHT, HOTEL

from trips import airports, places, service

FOUND = {
    "Madrid": ("boundary", 40.4, -3.7),
    "Lisboa": ("place", 38.7, -9.1),
    "Madrid y Lisboa": ("highway", 40.5, -3.9),
    "Plaza, Madrid": ("tourism", 40.41, -3.71),
    # Somewhere else by the same name.
    "Prado": ("place", -34.8, -56.2),
}


@pytest.fixture
def search():
    asked = []

    def find(text):
        asked.append(text)
        category, lat, lon = FOUND.get(text, (None, None, None))
        return [{"category": category, "lat": str(lat), "lon": str(lon)}] if category else []

    find.asked = asked
    return find


@pytest.fixture
def trip(conn):
    service.add_trip(conn, name="T", destination="Madrid y Lisboa")
    service.add_part(conn, "bookings", "t", **HOTEL)
    service.add_part(conn, "bookings", "t", **FLIGHT)
    service.add_part(conn, "itinerary", "t", title="Museum", date="2027-01-07", time=None, place="Prado", notes="")
    return service.get_trip(conn, "t")


def test_places_are_looked_up_once_a_few_at_a_time(conn, trip, search):
    first = places.trip_map(conn, trip)
    # Airports come with the plugin.
    assert [p["title"] for p in first["points"]] == ["AEP", "SCL"] and first["pending"] and search.asked == []
    assert (first["routes"][0]["from"]["code"], first["routes"][0]["to"]["code"]) == ("AEP", "SCL")
    assert places.trip_map(conn, trip, search, 2)["pending"] and len(search.asked) == 2
    whole = places.trip_map(conn, trip, search, 20)
    assert not whole["pending"] and len(search.asked) == len(set(search.asked))
    assert places.trip_map(conn, trip) == whole


def test_a_street_isnt_a_destination_nor_a_far_place_the_trips(conn, trip, search):
    found = places.trip_map(conn, trip, search, 20)
    assert [(p["kind"], p["title"]) for p in found["points"]][:3] == [
        ("destination", "Madrid"), ("destination", "Lisboa"), ("hotel", "Plaza"),
    ]  # fmt: skip
    assert found["missing"] == ["Museum"]


def test_airports_are_found_by_code_city_or_name():
    assert airports.search("scl")[0]["code"] == "SCL"
    assert "GRU" in [a["code"] for a in airports.search("são paulo")]
    assert airports.search("x") == [] and airports.find("zzz9") is None


@pytest.mark.parametrize(
    ("code", "lat", "lon"),
    # As their countries publish them; Brussels' is one of those the list had elsewhere.
    [("AEP", -34.559, -58.416), ("EZE", -34.822, -58.536), ("SCL", -33.393, -70.786), ("BRU", 50.901, 4.484)],
)
def test_airports_are_where_they_are(code, lat, lon):
    found = airports.find(code)
    assert (found["lat"], found["lon"]) == pytest.approx((lat, lon), abs=0.005)
