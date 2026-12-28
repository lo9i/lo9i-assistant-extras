import json

import pytest

from helpers import CALENDARS, FLIGHT, HOTEL
from trips import calendar_sync, service
from trips.online import OnlineError
from trips.service import ValidationError


class Calendar:
    """The calendar plugin's tools, as lo9i answers for them."""

    def __init__(self):
        self.events, self.calls, self.down = {}, [], False

    def __call__(self, plugin, tool, arguments):
        assert plugin == "calendar"
        if self.down:
            raise OnlineError("calendar is off", 503)
        if tool == "list_calendars":
            return {"structured": {"calendars": CALENDARS}}
        self.calls.append(tool)
        id = arguments.get("id")
        if tool == "create_event":
            id = f"e{len(self.calls)}"
        elif id not in self.events:
            raise OnlineError("There's no event with that id: list_events gives the ids.")
        if tool == "delete_event":
            del self.events[id]
        else:
            assert (tool == "create_event") == ("calendar" in arguments)
            self.events[id] = self.events.get(id, {}) | {k: v for k, v in arguments.items() if k != "id"}
        return {"text": json.dumps({"id": id}), "structured": None}

    def titles(self):
        return sorted(e["title"] for e in self.events.values())


@pytest.fixture
def calendar(conn):
    service.add_trip(conn, name="Chile", start_date="2027-01-06", end_date="2027-01-10")
    service.add_part(conn, "bookings", "chile", **FLIGHT | {"confirmation_code": "ABC123", "to_airport": "MAD"})
    service.add_part(conn, "bookings", "chile", **HOTEL)
    service.add_part(conn, "itinerary", "chile", title="Museo", date="2027-01-07", time="10:00", place="", notes="")
    calendar = Calendar()
    calendar_sync.pick(conn, "mac:OWN", calendar)
    return calendar


def test_only_the_trips_turned_on_are_in_it_and_follow_the_trip(conn, calendar):
    assert calendar_sync.sync(calendar) and not calendar.events
    calendar_sync.turn(conn, "chile", True)
    calendar_sync.sync(calendar)
    calendar_sync.sync(calendar)
    assert calendar.calls == ["create_event"] * 3
    assert calendar.titles() == ["Museo", "✈️ JetSMART AEP → MAD", "🏨 Plaza"]
    flight = next(e for e in calendar.events.values() if "✈️" in e["title"])
    # It lands at 22:22 in Madrid, 18:22 where it left: the same day, before it leaves, isn't an hour it can take.
    assert flight["start"] == "2027-01-06T20:00" and "ABC123" in flight["notes"]
    assert flight["timezone"] == "America/Argentina/Buenos_Aires"
    service.update_part(conn, "itinerary", 1, time="11:00")
    service.remove_part(conn, "bookings", 2)
    calendar_sync.sync(calendar)
    assert calendar.calls[3:] == ["delete_event", "update_event"]
    calendar_sync.turn(conn, "chile", False)
    calendar_sync.sync(calendar)
    assert not calendar.events


def test_what_goes_by_land_and_the_activities_are_in_it_at_their_time(conn, calendar):
    bus = {"type": "bus", "provider": "Turbus", "from_place": "Alameda", "to_place": "Viña", "start_date": "2027-01-08",
           "start_time": "09:00", "end_date": "2027-01-08", "end_time": "10:45"}  # fmt: skip
    service.add_part(conn, "bookings", "chile", **HOTEL | bus)
    show = {"type": "show", "provider": "Carmen", "address": "Teatro", "start_date": "2027-01-09", "end_date": None}
    service.add_part(conn, "bookings", "chile", **HOTEL | show | {"start_time": "20:00"})
    events = calendar_sync.events(calendar_sync.Words("en"), service.get_trip(conn, "chile"))
    ride, night = events["bookings/3"], events["bookings/4"]
    assert (ride["title"], ride["location"]) == ("🚌 Turbus Alameda → Viña", "Alameda")
    assert (ride["start"], ride["end"]) == ("2027-01-08T09:00", "2027-01-08T10:45")
    assert (night["title"], night["location"], night["end"]) == ("🎭 Carmen", "Teatro", "2027-01-09T21:00")
    calendar_sync.turn(conn, "chile", True)
    calendar_sync.sync(calendar)
    there = calendar_sync.there(conn, service.get_trip(conn, "chile"))
    assert there == {"flights": 1, "hotels": 1, "activities": 2, "rides": 1}


def test_a_landing_is_on_the_departures_clock(conn, calendar):
    service.update_part(conn, "bookings", 1, end_date="2027-01-07", end_time="12:30")
    events = calendar_sync.events(calendar_sync.Words("en"), service.get_trip(conn, "chile"))
    assert events["bookings/1"]["end"] == "2027-01-07T08:30"


def test_a_removed_trips_events_go_too(conn, calendar):
    calendar_sync.turn(conn, "chile", True)
    calendar_sync.sync(calendar)
    service.remove_trip(conn, "chile")
    calendar_sync.sync(calendar)
    assert not calendar.events


def test_an_event_the_user_deleted_comes_back_only_when_its_changed(conn, calendar):
    calendar_sync.turn(conn, "chile", True)
    calendar_sync.sync(calendar)
    calendar.events.clear()
    calendar_sync.sync(calendar)
    assert not calendar.events
    service.update_part(conn, "itinerary", 1, title="Museo Fonck")
    calendar_sync.sync(calendar)
    assert calendar.titles() == ["Museo Fonck"]
    calendar.events.clear()
    calendar_sync.turn(conn, "chile", False)
    assert calendar_sync.sync(calendar)


def test_a_calendar_thats_off_is_said_and_tried_again(conn, calendar):
    calendar_sync.turn(conn, "chile", True)
    calendar.down = True
    assert not calendar_sync.sync(calendar) and calendar_sync.problem(conn) == "calendar is off"
    calendar.down = False
    assert calendar_sync.sync(calendar) and calendar_sync.problem(conn) is None and len(calendar.events) == 3


def test_nothing_goes_to_a_calendar_the_user_didnt_pick(conn, calendar):
    for id in ("mac:HOLIDAYS", "mac:GONE", ""):
        with pytest.raises(ValidationError):
            calendar_sync.pick(conn, id, calendar)
    conn.execute("DELETE FROM settings")
    conn.commit()
    with pytest.raises(ValidationError):
        calendar_sync.turn(conn, "chile", True)
    # One turned on before calendars were picked.
    conn.execute("UPDATE trips SET calendar = 1")
    conn.commit()
    assert not calendar_sync.sync(calendar) and not calendar.calls
    assert calendar_sync.problem(conn) == "Pick which calendar your trips go to."


def test_picking_another_calendar_moves_the_events(conn, calendar):
    calendar_sync.turn(conn, "chile", True)
    calendar_sync.sync(calendar)
    assert {e["calendar"] for e in calendar.events.values()} == {"mac:OWN"}
    calendar_sync.pick(conn, "mac:WORK", calendar)
    assert calendar_sync.sync(calendar) and calendar_sync.picked_name(conn) == "Calendar (Work)"
    assert calendar.calls[3:] == ["delete_event"] * 3 + ["create_event"] * 3
    assert [e["calendar"] for e in calendar.events.values()] == ["mac:WORK"] * 3
    calendar_sync.sync(calendar)
    assert len(calendar.calls) == 9
