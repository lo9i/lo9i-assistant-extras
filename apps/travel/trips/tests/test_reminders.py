from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from helpers import FLIGHT, HOTEL

from trips import db, reminders, service
from trips import today as today_list

# Check-in for FLIGHT opens on 4 January at 23:00 UTC, and it departs on the 6th at 23:00.
BEFORE, OPEN, LEFT = (datetime(2027, 1, *t, tzinfo=UTC) for t in ((4, 22, 59), (4, 23, 0), (6, 23, 0)))


@pytest.fixture
def flight(conn):
    service.add_trip(conn, name="Chile", start_date="2027-01-06", end_date="2027-01-10")
    return service.add_part(conn, "bookings", "chile", **FLIGHT | {"confirmation_code": "ABC123"})["id"]


def texts(conn, now):
    return [r.text for r in reminders.due(conn, now)]


def send_all(conn, now):
    for reminder in reminders.due(conn, now):
        reminders.record(conn, reminder, now)


def test_its_told_once_from_when_it_opens_until_it_departs(conn, flight):
    assert texts(conn, BEFORE) == [] and texts(conn, LEFT) == []
    assert texts(conn, OPEN) == ["✈️ Check-in is open: JetSMART AEP → SCL\nDeparts Wed 6 Jan 20:00\nCode: ABC123\nChile"]
    send_all(conn, OPEN)
    assert texts(conn, OPEN) == [] and service.get_part(conn, "bookings", flight)["checkin"]["reminder_sent"]


def test_a_flight_that_moves_takes_its_reminder_along(conn, flight):
    send_all(conn, OPEN)
    service.update_part(conn, "bookings", flight, start_date="2027-01-08", end_date="2027-01-08")
    assert texts(conn, OPEN) == [] and len(texts(conn, LEFT)) == 1
    service.remove_part(conn, "bookings", flight)
    assert texts(conn, LEFT) == []


def test_told_again_only_when_it_opens_later_than_was_told(conn, flight):
    send_all(conn, OPEN)
    service.set_airline_checkin(conn, "JetSMART", 72 * 60)
    assert texts(conn, OPEN) == []
    service.set_airline_checkin(conn, "JetSMART", 24 * 60)
    assert texts(conn, OPEN) == [] and len(texts(conn, datetime(2027, 1, 5, 23, 0, tzinfo=UTC))) == 1


def test_nothing_to_tell_once_checked_in(conn, flight):
    service.update_part(conn, "bookings", flight, checked_in=True)
    assert texts(conn, OPEN) == []


def test_a_stay_is_told_the_morning_it_starts_where_it_is(conn, flight):
    service.update_part(conn, "bookings", flight, checked_in=True, to_airport="MAD")
    service.add_part(conn, "bookings", "chile", **HOTEL | {"start_time": "15:00", "address": "Gran Vía 1"})
    db.set_setting(conn, "language", "es")
    # 9:00 in Madrid is 8:00 UTC.
    assert texts(conn, datetime(2027, 1, 6, 7, 59, tzinfo=UTC)) == []
    assert texts(conn, datetime(2027, 1, 6, 8, 0, tzinfo=UTC)) == [
        "🏨 Hoy: entrada en Plaza, desde las 15:00\nGran Vía 1\nChile"
    ]
    assert texts(conn, datetime(2027, 1, 6, 16, 0, tzinfo=UTC)) == []


def test_one_no_channel_took_is_tried_again(conn, flight):
    leaves = datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")) + timedelta(hours=30)
    day, time = leaves.date().isoformat(), leaves.strftime("%H:%M")
    service.update_part(conn, "bookings", flight, start_date=day, start_time=time, end_date=None, end_time=None)
    sent = []
    assert not reminders.tell(lambda text: False)
    for _ in range(2):
        assert reminders.tell(lambda text: sent.append(text) or True) and len(sent) == 1


ENV = {"LO9I_URL": "http://lo9i", "LO9I_PLUGIN": "trips", "LO9I_PLUGIN_TOKEN": "secret"}


@pytest.mark.parametrize(("oks", "went"), [([True, False], True), ([False, False], False)])
def test_a_notice_goes_through_lo9i_to_every_chat(monkeypatch, oks, went):
    asked = {}

    def post(url, **request):
        asked.update(request, url=url)
        deliveries = [{"channel": "telegram", "ok": ok, "detail": ""} for ok in oks]
        return httpx.Response(200, json={"deliveries": deliveries}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    assert reminders.send("Hi", ENV) is went
    assert asked["url"] == "http://lo9i/plugins/trips/notices"
    assert asked["headers"] == {"Authorization": "Bearer secret", "X-Lo9i-Client": "trips"}
    assert asked["json"] == {"text": "Hi", "channels": ["telegram", "slack", "whatsapp"]}
    assert reminders.channels({"TRIPS_CHANNELS": "Telegram, email"}) == ["telegram", "email"]


def test_a_notice_lo9i_refuses_isnt_sent(monkeypatch):
    refused = httpx.Response(403, request=httpx.Request("POST", "http://lo9i"))
    monkeypatch.setattr(httpx, "post", lambda *a, **k: refused)
    assert not reminders.send("Hi", ENV) and not reminders.send("Hi", {})


def test_the_days_list_says_what_to_check_in_for(conn, flight):
    service.add_part(conn, "bookings", "chile", **HOTEL)
    # Judged by the clock, as lo9i asks for today; the flight is ahead of it or gone, so only the day decides here.
    day = today_list.listed(conn, date(2027, 1, 6), "es")
    assert day["heading"] == "Viajes" and [i["title"] for i in day["items"]] == ["Plaza", "JetSMART AEP → SCL"]
    assert all(i["page_path"] == "trips/chile" and i["key"] for i in day["items"])
    assert today_list.listed(conn, date(2028, 1, 1), "en") == {
        "heading": "Trips",
        "items": [],
        "note": "No flights or check-ins today.",
    }
    assert db.setting(conn, "language") == "en"
