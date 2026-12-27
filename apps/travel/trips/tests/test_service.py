from datetime import date

import pytest

from trips import service
from trips.service import NotFound, ValidationError


def booking(conn, trip="t", **fields):
    return service.add_part(conn, "bookings", trip, **BOOKING | fields)


EMPTY = ("confirmation_code", "start_date", "start_time", "end_date", "end_time", "cost", "currency", "notes")
BOOKING = {"type": "flight", "provider": "Aerolíneas"} | dict.fromkeys(EMPTY)


@pytest.fixture
def trip(conn):
    return service.add_trip(conn, name="T", start_date="2027-03-05", end_date="2027-03-12")


def test_ids_are_slugs_that_never_repeat(conn):
    ids = [service.add_trip(conn, name=n)["id"] for n in ("Semana en Córdoba", "Semana en Córdoba", "東京")]
    assert ids == ["semana-en-cordoba", "semana-en-cordoba-2", "trip"]


def test_the_next_trips_come_first_then_undated_then_past(conn):
    for name, start, end, status in (
        ("later", "2027-06-01", "2027-06-05", "planned"),
        ("old", "2025-01-01", "2025-01-05", "booked"),
        ("idea", None, None, "idea"),
        ("now", "2027-01-01", "2027-01-10", "booked"),
        ("recent", "2026-10-01", "2026-10-05", "done"),
    ):
        service.add_trip(conn, name=name, start_date=start, end_date=end, status=status)
    names = [t["name"] for t in service.list_trips(conn, today=date(2027, 1, 5))]
    assert names == ["now", "later", "idea", "recent", "old"]
    assert [t["name"] for t in service.list_trips(conn, "idea")] == ["idea"]


def test_spent_is_bookings_and_expenses_by_currency(conn, trip):
    service.update_trip(conn, "t", budget_usd=1000, budget_ars=20000)
    booking(conn, cost=800.1, currency="USD")
    booking(conn)
    service.add_part(conn, "expenses", "t", description="Tours", amount=300.2, currency="USD", date=None)
    service.add_part(conn, "expenses", "t", description="Taxi", amount=15000, currency="ARS", date="2027-03-05")
    assert service.get_trip(conn, "t")["budget"] == {
        "ARS": {"budget": 20000, "spent": 15000, "of_it": {"bookings": 0, "expenses": 15000}, "left": 5000},
        "USD": {"budget": 1000, "spent": 1100.3, "of_it": {"bookings": 800.1, "expenses": 300.2}, "left": -100.3},
    }


@pytest.mark.parametrize(
    ("fields", "key"),
    [
        ({"start_time": "10:00"}, "time_alone"),
        ({"start_date": "2027-3-5"}, "bad_date"),
        ({"start_date": "2027-03-05", "start_time": "25:00"}, "bad_time"),
        ({"cost": -1, "currency": "USD"}, "bad_amount"),
        ({"cost": 10}, ""),
        ({"cost": 10, "currency": "XYZ"}, ""),
        ({"provider": " "}, "required"),
        ({"type": "hotel", "start_date": "2027-03-05", "end_date": "2027-03-04"}, "end_before_start"),
    ],
)
def test_a_wrong_booking_is_refused(conn, trip, fields, key):
    with pytest.raises(ValidationError) as e:
        booking(conn, **fields)
    assert e.value.key == key
    assert service.list_bookings(conn) == []


def test_a_flight_can_land_the_day_before_it_left(conn, trip):
    assert booking(conn, start_date="2027-03-05", end_date="2027-03-04")["end_date"] == "2027-03-04"


def test_a_change_is_checked_with_what_it_leaves(conn, trip):
    with pytest.raises(ValidationError):
        service.update_trip(conn, "t", end_date="2027-03-01")
    b = booking(conn, cost=10, currency="ARS")
    assert service.update_part(conn, "bookings", b["id"], cost=None)["currency"] is None


def test_bookings_from_a_day_on_keep_the_ones_going_on(conn, trip):
    booking(conn, provider="past", start_date="2027-03-05")
    booking(conn, provider="stay", type="hotel", start_date="2027-03-05", end_date="2027-03-12")
    booking(conn, provider="undated")
    found = service.list_bookings(conn, from_date="2027-03-06")
    assert [b["provider"] for b in found] == ["stay", "undated"]
    assert found[0]["trip_name"] == "T"


def test_removing_a_trip_removes_what_it_has(conn, trip):
    booking(conn)
    service.remove_trip(conn, "t")
    assert service.list_bookings(conn) == []
    with pytest.raises(NotFound, match="no trip 't'"):
        service.get_trip(conn, "t")
