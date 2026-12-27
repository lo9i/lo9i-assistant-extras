import re

import pytest
from fastapi.testclient import TestClient

from trips import service
from trips.service import ValidationError
from trips.web.app import create_app, parse_amount
from trips.web.texts import TEXTS, Words


@pytest.fixture
def client(path):
    return TestClient(create_app())


@pytest.fixture
def trip(conn):
    return service.add_trip(conn, name="Madrid", start_date="2027-05-01", end_date="2027-05-10", status="booked")


FLIGHT = {"type": "flight", "provider": "Iberia", "confirmation_code": "ABC123", "start_date": "2027-05-01",
          "start_time": "21:30", "cost": "1,200.50", "currency": "USD"}  # fmt: skip


def test_an_empty_page_offers_a_new_trip(client):
    page = client.get("/").text
    assert "No trips yet" in page and "New trip" in page and 'class="selected"' not in page


def test_adding_a_trip_shows_it(client, conn):
    r = client.post("/new", data={"name": "Río <b>", "travelers": "Ana, , Juan", "status": "planned"})
    assert r.headers["HX-Push-Url"] == "trips/rio-b"
    assert "Río &lt;b&gt;" in r.text and "<b>" not in r.text and 'value="Ana, Juan"' in r.text
    assert service.get_trip(conn, "rio-b")["travelers"] == ["Ana", "Juan"]


def test_a_refused_trip_keeps_what_was_typed(client, conn):
    r = client.post("/new", data={"name": "X", "start_date": "2027-02-02", "end_date": "2027-02-01", "status": "idea"})
    assert "The end date is before the start date." in r.text and 'value="2027-02-02"' in r.text
    assert service.list_trips(conn) == []


def test_saving_the_trip_draws_its_card_and_the_table(client, conn, trip):
    page = client.get("/trips/madrid").text
    assert re.search(r'type="submit" class="primary small" disabled', page)
    r = client.post("/trips/madrid", data={"name": "Madrid!", "status": "done"})
    assert 'id="trip"' in r.text and 'id="trips"' in r.text and "hx-swap-oob=true" in r.text
    assert 'id="bookings"' not in r.text and "trips:told" in r.headers["HX-Trigger"]
    assert service.get_trip(conn, "madrid")["status"] == "done"


def test_a_booking_counts_as_spent(client, conn, trip):
    r = client.post("/trips/madrid/bookings", data=FLIGHT)
    assert "ABC123" in r.text and "1 May 2027 21:30" in r.text
    assert 'id="figures" hx-swap-oob=true' in r.text and "USD 1,200.50" in r.text
    r = client.post("/trips/madrid/budget", data={"budget_usd": "1000", "budget_ars": ""})
    assert "200.50 over budget" in r.text
    r = client.post("/trips/madrid/bookings/1", data=FLIGHT | {"cost": ""})
    assert service.get_part(conn, "bookings", 1)["cost"] is None
    assert "bookings/1/remove" in r.text
    assert "No bookings yet" in client.post("/trips/madrid/bookings/1/remove").text


def test_a_refused_booking_is_open_to_send_again(client, trip):
    client.post("/trips/madrid/bookings", data=FLIGHT)
    r = client.post("/trips/madrid/bookings/1", data=FLIGHT | {"cost": "a lot"})
    assert 'name="booking" open' in r.text and "data-failed" in r.text and 'value="a lot"' in r.text


def test_the_itinerary_is_by_day(client, trip):
    client.post("/trips/madrid/itinerary", data={"title": "Late", "date": "2027-05-02", "time": "20:00"})
    client.post("/trips/madrid/itinerary", data={"title": "Early", "date": "2027-05-02", "time": "08:00"})
    r = client.post("/trips/madrid/itinerary", data={"title": "First", "date": "2027-05-01"})
    assert r.text.count("Sun 2 May 2027") == 1
    assert r.text.index("First") < r.text.index("Early") < r.text.index("Late")


def test_an_expense_is_added_and_changed(client, conn, trip):
    client.post("/trips/madrid/expenses", data={"description": "Taxi", "amount": "15.000", "currency": "ARS"})
    client.post("/trips/madrid/expenses/1", data={"description": "Taxi", "amount": "16000", "currency": "ARS"})
    assert service.get_trip(conn, "madrid")["budget"]["ARS"]["spent"] == 16000


def test_whats_gone_or_another_trips_isnt_found(client, conn, trip):
    service.add_trip(conn, name="Other")
    client.post("/trips/madrid/bookings", data=FLIGHT)
    assert client.get("/trips/nope").status_code == 404
    assert client.post("/trips/other/bookings/1", data=FLIGHT).status_code == 404
    assert client.post("/trips/other/bookings/1/remove").status_code == 404
    assert client.post("/trips/madrid/trips", data={}).status_code == 422


def test_removing_the_trip(client, conn, trip):
    r = client.post("/trips/madrid/remove")
    assert "No trips yet" in r.text and r.headers["HX-Push-Url"] == "./"


def test_it_follows_the_apps_language_and_prefix(client, trip):
    page = client.get("/?lang=es", headers={"X-Forwarded-Prefix": "/trips"}).text
    assert '<base href="/trips/">' in page and "Nuevo viaje" in page and "1 – 10 may 2027" in page
    cookies = {"lo9i-trips-lang": "es"}
    assert "Presupuesto" in client.get("/trips/madrid", headers={"X-Forwarded-Prefix": "/trips"}, cookies=cookies).text


def test_both_languages_have_the_same_words():
    assert TEXTS["en"].keys() == TEXTS["es"].keys()


@pytest.mark.parametrize(
    ("text", "amount"),
    [("", None), ("1234.5", 1234.5), ("1234,50", 1234.5), ("1.500", 1500), ("1,500", 1500), ("1.234.567", 1234567),
     ("1.234,50", 1234.5), ("1,234.50", 1234.5), ("1,234.5", 1234.5), ("0.5", 0.5), ("1 200", 1200)],
)  # fmt: skip
def test_amounts_are_read_either_way(text, amount):
    assert parse_amount(text) == amount


@pytest.mark.parametrize("text", ["-5", "1.2.3", "0.500", "1.234.50", "USD 5", "nan", "1e5"])
def test_what_isnt_an_amount_is_refused(text):
    with pytest.raises(ValidationError):
        parse_amount(text)


def test_an_amount_in_a_field_reads_back_the_same():
    for lang in TEXTS:
        for amount in (0.0, 0.5, 1234.5, 1000.0, 12.25):
            assert parse_amount(Words(lang).plain(amount)) == amount
