from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from helpers import FLIGHT, HOTEL

from trips import packing, service, todos, view
from trips.web.app import create_app


def day(n):
    return (date.today() + timedelta(days=n)).isoformat()


@pytest.fixture
def chile(conn):
    service.add_trip(
        conn, name="Chile", destination="Santiago", start_date=day(20), end_date=day(24), travelers=["Ana"]
    )
    dates = {"start_date": day(20), "end_date": day(20)}
    service.add_part(conn, "bookings", "chile", **FLIGHT | dates)
    return "chile"


def kinds(conn):
    return [t["kind"] for t in view.get(conn, "chile")[0]["todos"]["open"]]


def test_what_it_lacks_goes_once_its_there(conn, chile):
    assert kinds(conn) == ["flight", "checkin", "hotel", "document"]
    service.update_part(conn, "bookings", 1, flight_number="JA 1", confirmation_code="ABC", checked_in=True)
    service.add_part(conn, "bookings", chile, **HOTEL | {"start_date": day(20), "end_date": day(23)})
    service.set_document(conn, "Ana", "Passport", day(10))
    found = view.get(conn, chile)[0]["todos"]["open"]
    assert [(t["kind"], t.get("nights"), t.get("problem")) for t in found] == [
        ("hotel", 1, None), ("document", None, "expired"),
    ]  # fmt: skip
    service.update_trip(conn, chile, status="done")
    assert kinds(conn) == []


def test_packing_counts_only_near_the_trip(conn, chile):
    service.update_trip(conn, chile, start_date=day(2))
    assert "packing" in kinds(conn)
    item = packing.add(conn, chile, ["Book"])[0]
    packing.mark(conn, item["id"], True)
    assert "packing" not in kinds(conn)


def test_one_that_isnt_needed_is_hidden_and_comes_back(conn, chile):
    client = TestClient(create_app())
    page = client.get("/trips/chile").text
    assert "Book a hotel in Santiago" in page and "Add its flight number, confirmation code" in page
    assert "Book a hotel" not in client.post("/trips/chile/todos/dismiss", data={"key": "hotel/Santiago"}).text
    assert "Book a hotel" in client.post("/trips/chile/todos/restore").text
    form = client.get(f"/trips/chile/bookings/new?type=hotel&start={day(20)}&end={day(24)}").text
    assert 'data-type="hotel"' in form and f'value="{day(24)}"' in form
    todos.dismiss(conn, chile, "packing")
    service.remove_trip(conn, chile)
    assert not conn.execute("SELECT 1 FROM dismissed").fetchone()


def test_the_trips_are_listed_only_when_there_are_several(conn, chile):
    client = TestClient(create_app())
    assert 'class="trips"' not in client.get("/").text
    service.add_trip(conn, name="Madrid")
    assert 'class="trips"' in client.get("/").text
