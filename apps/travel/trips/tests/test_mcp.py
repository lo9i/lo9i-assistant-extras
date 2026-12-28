import asyncio
import json

import pytest
from mcp import Client

from helpers import CALENDARS
from trips import calendar_sync, rates
from trips.mcp_server import mcp
from trips.online import OnlineError

pytestmark = pytest.mark.usefixtures("path")


def call(*calls: tuple[str, dict]) -> list:
    """Run tool calls in order over one in-process session."""

    async def run():
        async with Client(mcp) as client:
            return [await client.call_tool(name, args) for name, args in calls]

    return asyncio.run(run())


def payload(result):
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


def test_a_trip_from_idea_to_its_flight_code():
    results = call(
        ("add_trip", {"name": "Madrid 2027", "travelers": ["Ana", "Juan"], "budget_usd": 3000}),
        ("add_booking", {"trip_id": "madrid-2027", "type": "flight", "provider": "Iberia", "confirmation_code": "ABC123",
                         "start_date": "2027-05-01", "start_time": "21:30", "cost": 1200, "currency": "USD"}),
        ("add_itinerary_item", {"trip_id": "madrid-2027", "title": "Prado", "date": "2027-05-03", "time": "10:00"}),
        ("add_expense", {"trip_id": "madrid-2027", "description": "Insurance", "amount": 90, "currency": "USD"}),
        ("update_trip", {"id": "madrid-2027", "status": "booked"}),
        ("get_trip", {"id": "madrid-2027"}),
        ("list_bookings", {"type": "flight"}),
    )  # fmt: skip
    trip = payload(results[5])
    assert (trip["status"], trip["travelers"], trip["page_path"]) == ("booked", ["Ana", "Juan"], "trips/madrid-2027")
    assert trip["budget"]["USD"].items() >= {"budget": 3000, "spent": 1290, "left": 1710}.items()
    assert [i["title"] for i in trip["itinerary"]] == ["Prado"]
    assert results[6].structured_content["result"][0]["confirmation_code"] == "ABC123"


def test_an_activity_and_a_ride_by_land_are_booked():
    results = call(
        ("add_trip", {"name": "X"}),
        ("add_booking", {"trip_id": "x", "type": "museum", "provider": "Prado", "start_date": "2027-05-03", "start_time": "10:00",
                         "address": "Paseo del Prado, Madrid", "confirmation_code": "M1", "cost": 15, "currency": "USD"}),
        ("add_booking", {"trip_id": "x", "type": "bus", "provider": "Alsa", "from_place": "Madrid", "to_place": "Toledo"}),
        ("add_booking", {"trip_id": "x", "type": "circus", "provider": "Y"}),
        ("get_trip", {"id": "x"}),
    )  # fmt: skip
    assert results[3].is_error
    museum, bus = sorted(payload(results[4])["bookings"], key=lambda b: b["type"], reverse=True)
    expected = {
        "type": "museum",
        "address": "Paseo del Prado, Madrid",
        "confirmation_code": "M1",
        "start_time": "10:00",
        "cost": 15,
    }
    assert museum.items() >= expected.items()
    assert (bus["from_place"], bus["to_place"]) == ("Madrid", "Toledo")
    assert payload(results[4])["budget"]["USD"]["spent"] == 15


def test_errors_reach_the_model_and_clear_empties_a_field():
    results = call(
        ("add_trip", {"name": "X", "start_date": "2027-01-01"}),
        ("add_expense", {"trip_id": "nope", "description": "a", "amount": 1, "currency": "ARS"}),
        ("update_trip", {"id": "x", "clear": ["start_date"]}),
        ("update_trip", {"id": "x", "clear": ["name"]}),
        ("remove_trip", {"id": "x"}),
        ("list_trips", {}),
    )
    assert results[1].is_error and "trips: ['x']" in results[1].content[0].text
    assert payload(results[2])["start_date"] is None
    assert results[3].is_error and "clearable fields" in results[3].content[0].text
    assert results[5].structured_content["result"] == []


def test_the_items_are_changed_and_removed():
    results = call(
        ("add_trip", {"name": "X"}),
        ("add_booking", {"trip_id": "x", "type": "hotel", "provider": "Inn"}),
        ("add_itinerary_item", {"trip_id": "x", "title": "Walk", "date": "2027-01-01", "time": "09:00"}),
        ("add_expense", {"trip_id": "x", "description": "Taxi", "amount": 5, "currency": "USD"}),
        ("update_booking", {"id": 1, "cost": 50, "currency": "ARS"}),
        ("update_itinerary_item", {"id": 1, "clear": ["time"]}),
        ("update_expense", {"id": 1, "amount": 6}),
        ("remove_booking", {"id": 1}),
        ("remove_itinerary_item", {"id": 1}),
        ("remove_expense", {"id": 1}),
        ("get_trip", {"id": "x"}),
    )
    assert payload(results[4])["cost"] == 50
    assert payload(results[5])["time"] is None
    assert payload(results[6])["amount"] == 6
    trip = payload(results[10])
    assert (trip["bookings"], trip["itinerary"], trip["expenses"]) == ([], [], [])


def test_a_flights_check_in_and_its_travelers_document():
    results = call(
        ("add_trip", {"name": "X", "start_date": "2027-01-06", "travelers": ["Ana"]}),
        ("add_booking", {"trip_id": "x", "type": "flight", "provider": "Sky", "from_airport": "SCL", "to_airport": "EZE",
                         "start_date": "2027-01-10", "start_time": "04:50"}),
        ("set_airline_checkin", {"airline": "Sky", "hours_before": 72}),
        ("list_bookings", {}),
        ("update_booking", {"id": 1, "checkin_opens_at": "2027-01-09T04:50", "checked_in": True}),
        ("update_booking", {"id": 1, "clear": ["checkin_opens_at"], "checked_in": False}),
        ("set_traveler_document", {"traveler": "Ana", "document": "Passport", "expires": "2027-01-01"}),
        ("get_trip", {"id": "x"}),
        ("badge", {"day": "2027-01-01"}),
        ("today", {"day": "2027-01-10"}),
    )  # fmt: skip
    assert payload(results[1])["checkin"]["opens_at"] == "2027-01-08T04:50"
    assert results[3].structured_content["result"][0]["checkin"]["opens_at"] == "2027-01-07T04:50"
    assert payload(results[4])["checkin"]["hours_before"] == 24 and payload(results[4])["checked_in"]
    assert payload(results[5])["checkin"]["hours_before"] == 72
    assert payload(results[7])["documents"][0]["problem"] == "expired"
    assert "count" in payload(results[8]) and payload(results[9])["items"][0]["title"] == "Sky SCL → EZE"


def test_only_read_tools_are_read_only():
    async def run():
        async with Client(mcp) as client:
            return (await client.list_tools()).tools

    read_only = {t.name for t in asyncio.run(run()) if t.annotations and t.annotations.read_only_hint}
    assert read_only == {"list_trips", "get_trip", "list_bookings", "today", "badge"}


def test_places_packing_and_other_currencies(monkeypatch):
    def offline(*_):
        raise OnlineError("offline")

    monkeypatch.setattr(rates, "read", offline)
    monkeypatch.delenv("TRIPS_SHARE_URL", raising=False)
    calendars = {"structured": {"calendars": CALENDARS}}
    monkeypatch.setattr(calendar_sync, "call", lambda *_: calendars)
    results = call(
        ("add_trip", {"name": "Chile", "start_date": "2027-01-06", "end_date": "2027-01-10"}),
        ("save_place", {"trip_id": "chile", "name": "Bar Liguria", "kind": "food"}),
        ("plan_place", {"id": 1, "date": "2027-01-07"}),
        ("add_to_packing_list", {"trip_id": "chile", "items": ["Libro"], "suggested": True}),
        ("update_packing_item", {"id": 1}),
        ("save_packing_template", {"trip_id": "chile", "name": "Summer"}),
        ("add_expense", {"trip_id": "chile", "description": "Dinner", "amount": 9500, "currency": "CLP"}),
        ("set_trip_calendar", {"trip_id": "chile", "on": True, "calendar": "mac:OWN"}),
        ("share_trip", {"trip_id": "chile"}),
        ("get_trip", {"id": "chile"}),
        ("remove_place", {"id": 1}),
    )
    trip = payload(results[9])
    assert not any(r.is_error for r in results)
    assert trip["spots"][0]["name"] == trip["itinerary"][0]["title"] == "Bar Liguria"
    assert trip["packing"][0] == {"id": 1, "item": "Libro", "done": True} and len(trip["packing"]) > 10
    assert trip["unconverted"] == {"CLP": 9500} and trip["calendar"] is True and trip["share_link"] == ""
    assert "no link" in results[8].content[0].text


def test_an_airlines_baggage_is_saved_by_the_assistant():
    results = call(
        ("add_trip", {"name": "X"}),
        ("add_booking", {"trip_id": "x", "type": "flight", "provider": "Sky", "fare": "Light"}),
        ("set_airline_baggage", {"airline": "Sky", "source": "https://sky.example", "carry_on": {"weight_kg": 12},
                                 "fares": [{"name": "Light", "includes": ["carry_on"]}]}),
        ("list_bookings", {}),
        ("set_airline_baggage", {"airline": "Sky", "source": "sky.example", "carry_on": {"weight_kg": 12}}),
    )  # fmt: skip
    assert payload(results[1])["baggage"] is None
    assert results[3].structured_content["result"][0]["baggage"]["bags"]["carry_on"]["included"] is True
    assert results[4].is_error
