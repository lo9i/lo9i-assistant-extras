from datetime import date

import pytest
from helpers import FLIGHT, HOTEL

from trips import airports, places, service, stays

SPOTS = {
    "Madrid": (40.4, -3.7),
    "Lisboa": (38.7, -9.1),
    "Santiago de Chile": (-33.4, -70.6),
    "Rua Augusta 1": (38.71, -9.14),
}


def trip(conn, destination, *bookings, start="2027-01-06", end="2027-01-10"):
    service.add_trip(conn, name="T", destination=destination, start_date=start, end_date=end)
    for b in bookings:
        service.add_part(conn, "bookings", "t", **b)

    def search(text):
        lat, lon = SPOTS.get(text, (None, None))
        return [{"category": "place", "lat": lat, "lon": lon}] if lat else []

    before = service.get_trip(conn, "t")["stays"]
    places.trip_map(conn, service.get_trip(conn, "t"), search, 20)
    return before, service.get_trip(conn, "t")["stays"]


def nights(found):
    return [(s["place"], s["nights"], s["start_date"], s["end_date"]) for s in found]


def flight(start, day, end, land=None, leaves="12:00", lands="14:00"):
    return FLIGHT | {
        "from_airport": start, "to_airport": end, "start_date": day, "start_time": leaves, "end_date": land or day, "end_time": lands,
    }  # fmt: skip


def hotel(name, start, end, address=""):
    return HOTEL | {"provider": name, "start_date": start, "end_date": end, "address": address}


def test_a_round_trip_is_all_in_its_destination(conn):
    back = flight("SCL", "2027-01-10", "EZE", leaves="04:50", lands="06:55")
    before, after = trip(conn, "Santiago de Chile", FLIGHT, back, hotel("Plaza", "2027-01-06", "2027-01-09"))
    # The same by the city's name, before the map has found it.
    for found in (before, after):
        assert nights(found) == [("Santiago de Chile", 4, "2027-01-06", "2027-01-10")]
        assert (found[0]["hotels"], found[0]["nights_without_hotel"]) == (["Plaza"], 1)
        assert (found[0]["difference_minutes"], found[0]["compared_to"]) == (0, "Buenos Aires")


def test_two_cities_a_night_on_board_and_the_way_home(conn):
    _, found = trip(
        conn, "Madrid y Lisboa",
        flight("EZE", "2027-01-06", "MAD", "2027-01-07", "22:00", "14:00"),
        hotel("Baixa", "2027-01-09", "2027-01-11", "Rua Augusta 1"),
        flight("LIS", "2027-01-11", "AEP", leaves="12:00", lands="21:00"),
        end="2027-01-12",
    )  # fmt: skip
    # The last night, back at the other airport of the city they left from, isn't the trip's.
    assert [(s["kind"], *n) for s, n in zip(found, nights(found), strict=True)] == [
        ("flight", "", 1, "2027-01-06", "2027-01-07"),
        ("place", "Madrid", 2, "2027-01-07", "2027-01-09"),
        ("place", "Lisboa", 2, "2027-01-09", "2027-01-11"),
    ]
    assert [s["difference_minutes"] for s in found] == [None, 240, 180]


def test_a_destination_without_nights_is_still_there(conn):
    _, found = trip(conn, "Madrid; Lisboa", flight("EZE", "2027-01-06", "MAD"))
    assert nights(found) == [("Madrid", 4, "2027-01-06", "2027-01-10"), ("Lisboa", 0, None, None)]


def test_a_stop_that_isnt_a_destination_is_its_airports_city(conn):
    _, found = trip(conn, "Madrid", flight("EZE", "2027-01-06", "GRU"), flight("GRU", "2027-01-08", "MAD"))
    assert [(s["place"], s["nights"], s["key"]) for s in found] == [
        ("Sao Paulo", 2, "airport/GRU"),
        ("Madrid", 2, "destination/Madrid"),
    ]


def test_without_flights_its_the_destination_or_not_known(conn):
    _, found = trip(conn, "Madrid")
    assert nights(found) == [("Madrid", 4, "2027-01-06", "2027-01-10")] and found[0]["compared_to"] is None
    service.update_trip(conn, "t", destination="Madrid; Lisboa")
    assert [(s["kind"], s["nights"]) for s in service.get_trip(conn, "t")["stays"]] == [
        ("unknown", 4),
        ("place", 0),
        ("place", 0),
    ]


def test_a_trip_without_dates_only_has_the_difference(conn):
    _, found = trip(conn, "Madrid", start=None, end=None)
    assert nights(found) == [("Madrid", 0, None, None)] and found[0]["timezone"] == "Europe/Madrid"


def test_one_that_only_flies_back_was_at_its_destination(conn):
    _, found = trip(conn, "Santiago de Chile", flight("SCL", "2027-01-10", "EZE"))
    assert nights(found) == [("Santiago de Chile", 4, "2027-01-06", "2027-01-10")]


def test_the_difference_is_that_of_the_day(conn):
    # Santiago is an hour behind Buenos Aires in its winter only.
    out = flight("AEP", "2027-07-06", "SCL")
    _, found = trip(conn, "Santiago de Chile", out, start="2027-07-06", end="2027-07-10")
    assert found[0]["difference_minutes"] == -60
    assert service.get_part(conn, "bookings", 1)["time_difference_minutes"] == -60
    assert stays._difference(date(2027, 1, 6).isoformat(), "Asia/Kolkata", "UTC") == 330


@pytest.mark.parametrize(("spot", "zone"), [((-33.4, -70.6), "America/Santiago"), ((-17.8, 179.9), "Pacific/Fiji")])
def test_a_places_timezone_is_its_nearest_airports(spot, zone):
    assert airports.nearest(*spot)["tz"] == zone
