from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from helpers import FLIGHT
from trips import service
from trips.service import ValidationError
from trips.web.app import create_app

BAGS = {
    "personal_item": {"size_cm": [20, 45, 35]},
    "carry_on": {"size_cm": [55, 35, 25], "weight_kg": 12},
    "checked_bag": {"linear_cm": 158, "weight_kg": 23},
}
FARES = [
    {"name": "Basic", "includes": ["personal_item"]},
    {"name": "Light", "includes": ["personal_item", "carry_on"]},
]
URL = "https://airline.example/bags"


@pytest.fixture
def flight(conn):
    service.add_trip(conn, name="Chile", start_date="2027-01-06", end_date="2027-01-10")
    return service.add_part(conn, "bookings", "chile", **FLIGHT | {"provider": "SKY Airline"})["id"]


def included(conn, id):
    return {k: b["included"] for k, b in service.get_part(conn, "bookings", id)["baggage"]["bags"].items()}


def test_an_airlines_rules_are_all_its_flights_and_by_fare(conn, flight):
    assert service.get_part(conn, "bookings", flight)["baggage"] is None
    service.set_airline_baggage(conn, "Sky", URL, BAGS, FARES)
    assert included(conn, flight) == {"personal_item": True, "carry_on": None, "checked_bag": False}
    service.update_part(conn, "bookings", flight, fare="light")
    assert included(conn, flight) == {"personal_item": True, "carry_on": True, "checked_bag": False}
    # One the airline's page didn't have.
    service.update_part(conn, "bookings", flight, fare="Promo")
    assert set(included(conn, flight).values()) == {None}


def test_rules_say_when_they_are_old(conn, flight):
    day = (date.today() - timedelta(days=91)).isoformat()
    service.set_airline_baggage(conn, "SKY Airline", URL, BAGS, [], checked_on=day)
    assert service.get_part(conn, "bookings", flight)["baggage"]["old"]


@pytest.mark.parametrize(
    ("source", "bags", "fares"),
    [
        ("http://airline.example", BAGS, []),
        ("javascript:alert(1)", BAGS, []),
        (URL, {}, []),
        (URL, {"carry_on": {"size_cm": [55, 35]}}, []),
        (URL, {"carry_on": {"weight_kg": -1}}, []),
        (URL, BAGS, [{"name": " ", "includes": []}]),
    ],
)
def test_wrong_rules_are_refused(conn, source, bags, fares):
    with pytest.raises(ValidationError):
        service.set_airline_baggage(conn, "Sky", source, bags, fares)


def test_the_flights_card_says_them_or_that_they_lack(conn, flight):
    client = TestClient(create_app())
    assert "look up SKY Airline&#39;s baggage rules" in client.get("/trips/chile").text
    service.set_airline_baggage(conn, "Sky", URL, BAGS, FARES)
    service.update_part(conn, "bookings", flight, fare="Light")
    page = client.get("/trips/chile").text
    for shown in ("45×35×20 cm", "55×35×25 cm · 12 kg", "158 cm in all · 23 kg", "paid apart", URL):
        assert shown in page, shown
    assert '<option value="Light">' in client.get(f"/trips/chile/bookings/{flight}").text
