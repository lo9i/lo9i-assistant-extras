"""What goes with a trip and comes from elsewhere: rates, weather, the drive to the airport, entry notes. No network."""

import json
from datetime import UTC, date, datetime, timedelta

import pytest

from helpers import FLIGHT, HOTEL
from trips import entry, leave, online, packing, places, rates, reminders, service, view, weather
from trips.online import OnlineError, keep
from trips.words import Words


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def refuse(*_, **__):
        raise OnlineError("offline")

    for module in (weather, rates, entry, leave):
        monkeypatch.setattr(module, "read", refuse)
    monkeypatch.setattr(leave, "call", refuse)


@pytest.fixture
def chile(conn):
    found = {"Santiago": (-33.44, -70.65), "Home": (-34.4, -58.65), "Alameda 1": (-33.45, -70.66)}
    found["Alameda 1, Santiago"] = found["Alameda 1"]
    for name, (lat, lon) in found.items():
        for kind in ("place", "destination"):
            key = f"{kind}:{name.lower()}"
            conn.execute("INSERT INTO places VALUES (?, ?, ?, ?)", (key, lat, lon, datetime.now(UTC).isoformat()))
    conn.commit()
    service.add_trip(conn, name="Chile", destination="Santiago", start_date="2027-01-06", end_date="2027-01-10",
                     travelers=["Ana"], budget_usd=1000)  # fmt: skip
    service.add_part(conn, "bookings", "chile", **FLIGHT)
    service.add_part(conn, "bookings", "chile", **HOTEL | {"address": "Alameda 1"})
    back = {"from_airport": "SCL", "to_airport": "EZE", "start_date": "2027-01-10", "end_date": "2027-01-10",
            "start_time": "04:50", "end_time": "06:55"}  # fmt: skip
    service.add_part(conn, "bookings", "chile", **FLIGHT | back)
    return "chile"


def flights(conn):
    return [b for b in view.get(conn, "chile")[0]["bookings"] if b["type"] == "flight"]


def rate(conn, day, **usd):
    online.keep(conn, f"rates:{day}", {"day": day, "usd": {"USD": 1} | usd})


def test_an_expense_in_another_currency_counts_at_its_days_rate(conn, chile):
    paid = {"description": "Cena", "amount": 9500, "currency": "CLP", "date": "2026-12-01"}
    added = service.add_part(conn, "expenses", chile, **paid)
    assert added["converted"] is None and service.get_trip(conn, chile)["unconverted"] == {"CLP": 9500}
    assert service.days_to_price(conn, chile) == {"2026-12-01"}
    rate(conn, "2026-12-01", CLP=950)
    trip = service.get_trip(conn, chile)
    assert (trip["expenses"][0]["amount"], trip["expenses"][0]["currency"]) == (9500, "CLP")
    assert trip["expenses"][0]["converted"] == {"amount": 10, "currency": "USD", "rate": 950, "rate_date": "2026-12-01"}
    assert trip["budget"]["USD"]["spent"] == 10 and not trip["unconverted"]


def test_a_cost_keeps_the_rate_of_the_day_it_was_written(conn, chile):
    today = date.today().isoformat()
    added = service.add_part(conn, "bookings", chile, **HOTEL | {"cost": 100, "currency": "EUR"})
    conn.execute("UPDATE bookings SET priced_on = '2026-11-01' WHERE id = ?", (added["id"],))
    conn.commit()
    service.update_part(conn, "bookings", added["id"], notes="Late arrival")
    assert service.days_to_price(conn, chile) == {"2026-11-01"}
    service.update_part(conn, "bookings", added["id"], cost=120)
    assert service.days_to_price(conn, chile) == {today}


def test_a_days_rates_fall_back_to_the_day_before(conn, monkeypatch):
    class Answer:
        def json(self):
            return {"usd": {"usd": 1, "clp": 950, "xxx": 2}}

    def read(url):
        if "2026-12-02" in url:
            raise OnlineError("404", 404)
        return Answer()

    monkeypatch.setattr(rates, "read", read)
    assert rates.update(conn, {"2026-12-02"})
    assert rates.convert(conn, 950, "CLP", "USD", "2026-12-02") == {
        "amount": 1, "currency": "USD", "rate": 950, "rate_date": "2026-12-01",
    }  # fmt: skip


def test_the_last_rate_with_the_dollar_either_way(conn, monkeypatch):
    asked = []

    class Answer:
        def json(self):
            return {"usd": {"usd": 1, "clp": 912.5, "eur": 0.8, "ron": 4.4}}

    monkeypatch.setattr(rates, "read", lambda url: asked.append(url) or Answer())
    for _ in range(2):
        rates.update_now(conn)
    today = date.today().isoformat()
    assert len(asked) == 1 and today in asked[0]
    clp = rates.with_dollar(conn, "CLP")
    assert (clp["rate"], clp["amount"], round(clp["dollars"], 2), clp["day"]) == (912.5, 1000, 1.1, today)
    assert rates.with_dollar(conn, "EUR") | {"day": ""} == {"rate": 0.8, "amount": 1, "dollars": 1.25, "day": ""}
    # One nothing can be spent in here has it too; the dollar needs none.
    assert rates.with_dollar(conn, "RON")["amount"] == 10
    keep(conn, rates.NOW, {"day": today, "usd": {"USD": 1, "CLP": 1014.57}})
    assert rates.with_dollar(conn, "CLP")["amount"] == 1000
    assert rates.with_dollar(conn, "USD") is None and rates.with_dollar(conn, "") is None


def test_each_day_has_the_forecast_where_they_are_or_whats_usual(conn, chile, monkeypatch):
    asked = []

    def read(url, params):
        asked.append(url)
        if url == weather.FORECAST:
            daily = {"time": ["2027-01-06", "2027-01-07"], "weather_code": [0, 63], "temperature_2m_max": [30.4, 25],
                     "temperature_2m_min": [13, 12], "precipitation_probability_max": [0, 80]}  # fmt: skip
        else:
            start = date.fromisoformat(params["start_date"])
            days = [(start + timedelta(days=n)).isoformat() for n in range(9)]
            daily = {"time": days, "temperature_2m_max": [29] * 9, "temperature_2m_min": [12] * 9,
                     "precipitation_sum": [0] * 9}  # fmt: skip
        return type("Answer", (), {"json": lambda self: {"daily": daily}})()

    monkeypatch.setattr(weather, "read", read)
    trip = service.get_trip(conn, chile)
    found = places.trip_map(conn, trip)
    assert weather.update(conn, trip, found, date(2026, 12, 23))
    days = weather.by_day(conn, trip, found)
    assert (days["2027-01-07"]["kind"], days["2027-01-07"]["usual"]) == ("rain", False)
    assert (days["2027-01-10"]["high"], days["2027-01-10"]["usual"]) == (29, True)
    assert not weather.update(conn, trip, found, date(2026, 12, 23))
    assert asked.count(weather.ARCHIVE) == weather.YEARS
    assert Words("en").forecast([days["2027-01-06"], days["2027-01-07"]]) == "12° – 30° · rain on 1 day"


def test_when_to_leave_counts_the_drive_and_the_time_at_the_airport(conn, chile, monkeypatch):
    monkeypatch.setenv("TRIPS_HOME", "Home")
    monkeypatch.setattr(leave, "call", lambda *_: {"text": "Driving from A to B: 35 km, about 31 min without traffic."})
    assert flights(conn)[0]["leave"] is None
    assert leave.update(conn, service.get_trip(conn, chile))
    out, back = flights(conn)
    # 31 min, half again for traffic: 50; and 2.5 h there.
    assert out["leave"] == {"leave_at": "2027-01-06T16:40", "origin": None, "drive": 50, "there": 150}
    assert (back["leave"]["origin"], back["leave"]["leave_at"]) == ("Plaza", "2027-01-10T01:30")
    service.update_part(conn, "bookings", out["id"], airport_hours=1)
    assert flights(conn)[0]["leave"]["leave_at"] == "2027-01-06T18:10"
    # Told half an hour before, once.
    at = datetime(2027, 1, 6, 20, 40, tzinfo=UTC)
    assert not [r for r in reminders.due(conn, at - timedelta(minutes=1)) if r.kind == "leave"]
    told = next(r for r in reminders.due(conn, at) if r.kind == "leave")
    assert told.text.startswith("🚗 Leave from home at 18:10 for JetSMART AEP → SCL")
    reminders.record(conn, told, at)
    assert not [r for r in reminders.due(conn, at) if r.kind == "leave"]


def test_the_open_router_answers_when_maps_is_off(conn, monkeypatch):
    answer = {"code": "Ok", "routes": [{"duration": 1860}]}
    monkeypatch.setattr(leave, "read", lambda *_: type("A", (), {"json": lambda self: answer})())
    assert leave._drive((1, 2), (3, 4)) == 31


def test_what_a_traveler_needs_is_by_nationality(conn, chile, monkeypatch):
    listed = "Passport,Destination,Requirement\nAR,CL,90\nAR,US,visa required\nBR,CL,visa free\n"
    monkeypatch.setattr(entry, "read", lambda _: type("A", (), {"text": listed})())
    assert not entry.update(conn, service.get_trip(conn, chile))
    service.set_document(conn, "Ana", "Passport", "2030-01-01", nationality="ar")
    trip = service.get_trip(conn, chile)
    assert entry.update(conn, trip)
    assert entry.notes(conn, trip) == [{"traveler": "Ana", "country": "CL", "needs": "free", "days": 90}]


def test_the_packing_list_follows_the_trip_and_becomes_a_template(conn, chile):
    trip = view.get(conn, chile)[0]
    cold = {"d": {"high": 8, "low": 2, "rain": 60}}
    items = packing.suggested(Words("es"), trip, cold)
    assert items[0] == "Pasaporte" and {"Campera", "Guantes", "Piloto", "Medias × 5"} <= set(items)
    assert "Traje de baño" not in items
    listed = packing.add(conn, chile, ["Libro", "libro", *items])
    assert len(listed) == len(items) + 1
    packing.mark(conn, listed[0]["id"], True)
    packing.save_template(conn, chile, "Frío")
    service.add_trip(conn, name="Other")
    assert packing.add(conn, "other", packing.template(conn, "Frío"))[0] == {"id": len(listed) + 1, "item": "Libro",
                                                                             "done": False}  # fmt: skip


def test_a_saved_place_is_a_pin_until_its_put_on_a_day(conn, chile):
    spot = service.add_part(conn, "spots", chile, name="Bar", kind="food", address="Alameda 1", notes="Pisco")

    def pins():
        return {p["key"] for p in places.trip_map(conn, service.get_trip(conn, chile))["points"]}

    assert f"spots/{spot['id']}" in pins()
    item = service.plan_spot(conn, spot["id"], "2027-01-07")
    assert (item["title"], item["place"], item["notes"]) == ("Bar", "Alameda 1", "Pisco")
    assert f"spots/{spot['id']}" not in pins() and f"itinerary/{item['id']}" in pins()
    # One pin for both, which either row shows.
    points = places.trip_map(conn, service.get_trip(conn, chile))["points"]
    assert [p["also"] for p in points if "also" in p] == [f"spots/{spot['id']}"]


def test_a_place_picked_is_exactly_there_without_asking(conn, chile):
    exact = {"lat": -33.4085, "lon": 0}
    spot = service.add_part(conn, "spots", chile, name="Las Condes", kind="sight", address="Santiago", **exact)

    def point(key):
        found = places.trip_map(conn, service.get_trip(conn, chile))
        assert not found["pending"]
        return next({k: p[k] for k in exact} for p in found["points"] if p["key"] == key)

    assert point(f"spots/{spot['id']}") == exact
    assert point(f"itinerary/{service.plan_spot(conn, spot['id'], '2027-01-07')['id']}") == exact
    with pytest.raises(service.ValidationError):
        service.update_part(conn, "spots", spot["id"], lat="91")


def test_a_trip_thats_over_says_what_it_was(conn, chile):
    service.update_trip(conn, chile, status="done")
    summary = view.get(conn, chile)[0]["summary"]
    assert (summary["nights"], summary["cities"], summary["countries"], summary["flights"]) == (
        4,
        ["Santiago"],
        ["CL"],
        2,
    )
    assert 2200 < summary["km"] < 2350


def test_one_source_down_doesnt_stop_the_rest_and_isnt_asked_at_once_again(conn, chile, monkeypatch):
    asked = []

    def refuse(*_, **__):
        asked.append(1)
        raise OnlineError("down")

    monkeypatch.setattr(weather, "read", refuse)
    listed = "Passport,Destination,Requirement\nAR,CL,90\n"
    monkeypatch.setattr(entry, "read", lambda _: type("A", (), {"text": listed})())
    service.set_document(conn, "Ana", "Passport", nationality="AR")
    assert view.update(conn, chile) and asked
    before = len(asked)
    view.update(conn, chile)
    assert len(asked) <= before + 1 and json.loads(json.dumps(view.get(conn, chile)[0]["entry"]))
