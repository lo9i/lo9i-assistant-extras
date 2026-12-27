import sqlite3
from datetime import UTC, date, datetime

import pytest
from helpers import FLIGHT, HOTEL

from trips import db, service
from trips.service import ValidationError


@pytest.fixture
def trip(conn):
    return service.add_trip(conn, name="T", start_date="2027-01-06", end_date="2027-01-10", travelers=["Ana", "Juan"])


def add(conn, **fields):
    return service.add_part(conn, "bookings", "t", **FLIGHT | fields)


def test_it_opens_48_hours_before_by_the_departure_airports_clock(conn, trip):
    check = add(conn)["checkin"]
    assert (check["opens_at"], check["timezone"]) == ("2027-01-04T20:00", "America/Argentina/Buenos_Aires")
    # Real hours: Santiago's clock goes back between (4 April 2027), so it reads an hour later than two days before.
    assert (
        add(conn, from_airport="SCL", start_date="2027-04-05", start_time="10:00")["checkin"]["opens_at"]
        == "2027-04-03T11:00"
    )


def test_its_time_moves_with_the_flight_and_goes_back_to_the_airlines(conn, trip):
    id = add(conn, checkin_opens_at="2027-01-05T20:00")["id"]
    moved = service.update_part(conn, "bookings", id, start_date="2027-01-08", end_date="2027-01-08")
    assert moved["checkin"]["opens_at"] == "2027-01-07T20:00"
    service.set_airline_checkin(conn, "Jetsmart", 72 * 60)
    assert service.get_part(conn, "bookings", id)["checkin"]["hours_before"] == 24
    assert service.update_part(conn, "bookings", id, checkin_opens_at=None)["checkin"]["hours_before"] == 72
    service.set_airline_checkin(conn, "JetSMART", None)
    assert service.get_part(conn, "bookings", id)["checkin"]["hours_before"] == 48


@pytest.mark.parametrize(
    ("fields", "key"),
    [
        ({"checkin_opens_at": "2027-01-06T21:00"}, "checkin_after"),
        ({"checkin_opens_at": "tomorrow"}, "bad_time"),
        ({"checkin_opens_at": "2027-01-05T20:00", "start_time": None}, "time_alone"),
        ({"from_airport": "Santiago"}, "bad_airport"),
    ],
)
def test_a_wrong_check_in_or_airport_is_refused(conn, trip, fields, key):
    with pytest.raises(ValidationError) as e:
        add(conn, **fields)
    assert e.value.key == key


def test_its_state_goes_from_scheduled_to_departed(conn, trip):
    row = service._part_row(conn, "bookings", add(conn)["id"])

    def state(*at, **changes):
        return service._seen(conn, row | changes, datetime(2027, 1, *at, tzinfo=UTC))["checkin"]["state"]

    assert [state(4, 22, 59), state(4, 23, 0), state(6, 22, 59), state(6, 23, 0)] == [
        "scheduled",
        "open",
        "open",
        "departed",
    ]
    assert state(5, checked_in=1) == "checked_in"
    assert state(5, start_time=None) == "unknown"


def test_a_flight_that_moves_is_to_check_in_again(conn, trip):
    id = add(conn)["id"]
    assert service.update_part(conn, "bookings", id, checked_in=True)["checked_in"]
    assert service.update_part(conn, "bookings", id, notes="Seat 4A")["checked_in"]
    assert not service.update_part(conn, "bookings", id, start_time="21:00")["checked_in"]


def test_the_time_in_the_air_is_across_timezones(conn, trip):
    over_the_date_line = {"from_airport": "HND", "to_airport": "LAX", "start_time": "22:55", "end_time": "15:50"}
    assert add(conn, **over_the_date_line)["minutes_in_air"] == 595


def test_only_a_flight_has_a_flights_fields(conn, trip):
    id = add(conn)["id"]
    hotel = service.update_part(conn, "bookings", id, type="hotel")
    assert "checkin" not in hotel and "from_airport" not in hotel
    assert service._part_row(conn, "bookings", id)["from_airport"] is None
    assert "checkin" not in service.add_part(conn, "bookings", "t", **HOTEL)


def test_a_trips_phase_and_days(conn, trip):
    def phase(day):
        found = service.list_trips(conn, today=date.fromisoformat(day))[0]
        return found["phase"], found["days"]

    assert [phase(d) for d in ("2026-12-27", "2027-01-06", "2027-01-10", "2027-01-11")] == [
        ("upcoming", 10), ("ongoing", 1), ("ongoing", 5), ("past", None),
    ]  # fmt: skip


def test_documents_are_the_travelers_own_and_say_when_they_expire_too_soon(conn, trip):
    service.set_document(conn, "Ana", "Passport", "2027-01-09")
    service.set_document(conn, "juan", "Passport", "2027-05-01")
    assert [d["problem"] for d in service.get_trip(conn, "t")["documents"]] == ["expired", "soon"]
    service.set_document(conn, "Ana", "Passport", "2030-01-01")
    service.remove_document(conn, "Juan")
    assert [(d["document"], d["problem"]) for d in service.get_trip(conn, "t")["documents"]] == [
        ("Passport", None),
        (None, None),
    ]


def test_a_database_of_the_first_version_keeps_what_it_has(path):
    old = sqlite3.connect(path)
    old.executescript(db.SCHEMA)
    old.execute("INSERT INTO trips (id, name) VALUES ('t', 'T')")
    notes = ["AEP → SCL", "JA 3012 SCL → EZE, terminal 1", "ask QQQ - XXX"]
    old.executemany(
        "INSERT INTO bookings (trip_id, type, provider, notes) VALUES ('t', 'flight', 'X', ?)", [(n,) for n in notes]
    )
    old.commit()
    old.close()
    db.connect().close()
    conn = db.connect()
    flights = service.list_bookings(conn)
    assert [(f["from_airport"], f["to_airport"], f["notes"]) for f in flights] == [
        ("AEP", "SCL", ""), ("SCL", "EZE", notes[1]), (None, None, notes[2]),
    ]  # fmt: skip
    conn.close()


def test_a_database_of_the_second_version_keeps_its_bookings_and_what_was_told(path, monkeypatch):
    steps = db.MIGRATIONS
    monkeypatch.setattr(db, "MIGRATIONS", steps[:1])
    old = db.connect()
    old.execute("INSERT INTO trips (id, name) VALUES ('t', 'T')")
    old.execute(
        "INSERT INTO bookings (id, trip_id, type, provider, cost, currency, flight_number, checked_in)"
        " VALUES (7, 't', 'flight', 'X', 10, 'USD', 'XX1', 1)"
    )
    old.execute("INSERT INTO reminders VALUES (7, 'checkin', 'e', '2027-01-01T00:00:00+00:00')")
    old.commit()
    old.close()
    monkeypatch.setattr(db, "MIGRATIONS", steps)
    conn = db.connect()
    booking = service.get_part(conn, "bookings", 7)
    assert (booking["cost"], booking["flight_number"], booking["checked_in"]) == (10, "XX1", True)
    assert conn.execute("SELECT count(*) FROM reminders").fetchone()[0] == 1
    # What refers to a booking still goes with it.
    service.remove_trip(conn, "t")
    assert conn.execute("SELECT count(*) FROM reminders").fetchone()[0] == 0
    conn.close()
