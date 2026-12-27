from datetime import UTC, datetime, timedelta

import pytest
from helpers import FLIGHT

from trips import service, status, view
from trips.online import OnlineError

LEFT = datetime(2027, 1, 6, 23, 0, tzinfo=UTC)


def leg(revised="2027-01-06 20:00-03:00", airport="AEP", state="Expected", **out):
    return {
        "status": state,
        "departure": {"airport": {"iata": airport}, "scheduledTime": {"local": "2027-01-06 20:00-03:00"},
                      "revisedTime": {"local": revised}} | out,
        "arrival": {"airport": {"iata": "SCL"}, "scheduledTime": {"local": "2027-01-06 22:22-03:00"}},
    }  # fmt: skip


@pytest.fixture
def flight(conn, monkeypatch):
    monkeypatch.setenv("TRIPS_FLIGHT_KEY", "k")
    service.add_trip(conn, name="Chile", start_date="2027-01-06", end_date="2027-01-10")
    return service.add_part(conn, "bookings", "chile", **FLIGHT | {"flight_number": "JA 123"})["id"]


class Watch:
    """The service's answer, and what was told."""

    def __init__(self):
        self.answer, self.asked, self.told, self.takes = [leg()], [], [], True

    def ask(self, number, day):
        self.asked.append((number, day))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def send(self, text):
        if self.takes:
            self.told.append(text)
        return self.takes

    def at(self, before: timedelta):
        return status.watch(self.send, self.ask, LEFT - before)


def test_its_looked_at_more_often_near_departure(conn, flight):
    w = Watch()
    w.at(timedelta(hours=25))
    assert not w.asked
    for hours in (24, 22, 20.9, 5.9, 5.8, 5.5):
        w.at(timedelta(hours=hours))
    assert w.asked == [("JA123", "2027-01-06")] * 4 and not w.told
    w.answer = [leg(state="Arrived")]
    w.at(-timedelta(hours=1))
    w.at(-timedelta(hours=2))
    assert len(w.asked) == 5


def test_what_changes_is_told_once_and_until_its_taken(conn, flight):
    w = Watch()
    w.at(timedelta(hours=20))
    w.answer, w.takes = [leg("2027-01-06 20:35-03:00", gate="12", terminal="A")], False
    assert not w.at(timedelta(hours=5))
    w.takes = True
    assert w.at(timedelta(hours=4, minutes=59)) and w.at(timedelta(hours=4, minutes=58))
    assert w.told == ["✈️ JetSMART JA 123 AEP → SCL\n🕒 Delayed 35 min: departs 20:35\n🚪 Gate 12\nChile"]
    # Five more minutes aren't news; ten are.
    w.answer = [leg("2027-01-06 20:40-03:00", gate="12", terminal="A")]
    w.at(timedelta(hours=4))
    assert len(w.told) == 1
    w.answer = [leg("2027-01-06 20:46-03:00", gate="12", terminal="B")]
    w.at(timedelta(hours=3))
    assert w.told[1] == "✈️ JetSMART JA 123 AEP → SCL\n🕒 Delayed 46 min: departs 20:46\n🚪 Now from terminal B\nChile"
    assert view.get(conn, "chile")[0]["bookings"][0]["status"]["delay"] == 46
    w.answer = [leg(state="Canceled", gate="14")]
    w.at(timedelta(hours=2))
    assert w.told[2] == "✈️ JetSMART JA 123 AEP → SCL\n❌ Canceled\nChile"


def test_only_the_leg_that_leaves_from_there(conn, flight):
    w = Watch()
    w.answer = [leg("2027-01-06 23:00-03:00", airport="COR"), leg()]
    w.at(timedelta(hours=5))
    assert not w.told


def test_it_says_why_flights_arent_watched(conn, flight, monkeypatch):
    w = Watch()
    w.answer = OnlineError("no", 403)
    assert not w.at(timedelta(hours=5)) and status.problem(conn) == "bad_key"
    w.answer = [leg()]
    assert w.at(timedelta(hours=5)) and status.problem(conn) is None
    monkeypatch.delenv("TRIPS_FLIGHT_KEY")
    assert status.problem(conn) == "no_key" and w.at(timedelta(hours=5))
    assert status.number({"flight_number": "123"}) is None


def test_one_that_moves_is_looked_at_as_another(conn, flight):
    w = Watch()
    w.answer = [leg("2027-01-06 20:35-03:00")]
    w.at(timedelta(hours=5))
    service.update_part(conn, "bookings", flight, start_time="21:00")
    assert view.get(conn, "chile")[0]["bookings"][0]["status"] is None
