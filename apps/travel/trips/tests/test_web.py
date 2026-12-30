import json
import re
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from helpers import CALENDARS
from trips import calendar_sync, db, packing, places, service, suggestions, view
from trips.online import OnlineError
from trips.service import ValidationError
from trips.web.app import _timeline, create_app, parse_amount
from trips.words import TEXTS, Words


@pytest.fixture
def client(path):
    return TestClient(create_app())


@pytest.fixture
def trip(conn):
    return service.add_trip(conn, name="Madrid", start_date="2027-05-01", end_date="2027-05-10", status="booked")


FLIGHT = {"type": "flight", "provider": "Iberia", "confirmation_code": "ABC123", "from_airport": "eze",
          "to_airport": "MAD", "start_date": "2027-05-01", "start_time": "21:30", "cost": "1,200.50",
          "currency": "USD"}  # fmt: skip


def test_an_empty_page_offers_a_new_trip(client):
    page = client.get("/").text
    assert "No trips yet" in page and "New trip" in page
    assert 'hx-post="new"' in client.get("/new").text


def test_adding_a_trip_shows_it_and_tells_the_page(client, conn):
    r = client.post("/new", data={"name": "Río <b>", "travelers": "Ana, , Juan", "status": "planned"})
    assert r.headers["HX-Push-Url"] == "trips/rio-b" and "trips:told" in r.headers["HX-Trigger"]
    assert "Río &lt;b&gt;" in r.text and "<b>" not in r.text and "Ana, Juan" in r.text
    assert service.get_trip(conn, "rio-b")["travelers"] == ["Ana", "Juan"]


def test_a_refused_form_comes_back_in_the_popup_with_what_was_typed(client, conn):
    r = client.post("/new", data={"name": "X", "start_date": "2027-02-02", "end_date": "2027-02-01", "status": "idea"})
    assert (r.headers["HX-Retarget"], r.headers["HX-Reselect"]) == ("#panel", "#form")
    assert "The end date is before the start date." in r.text and 'value="2027-02-02"' in r.text
    assert service.list_trips(conn) == []


def test_every_form_opens_with_what_is_saved(client, conn, trip):
    service.update_trip(conn, "madrid", travelers=["Ana"], budget_usd=10)
    client.post("/trips/madrid/bookings/new", data=FLIGHT)
    client.post("/trips/madrid/itinerary/new", data={"title": "Prado", "date": "2027-05-02"})
    client.post("/trips/madrid/expenses/new", data={"description": "Taxi", "amount": "5", "currency": "USD"})
    for url, shown in {
        "edit": "Madrid", "budget": "10", "bookings/1": "2027-04-29T21:30", "itinerary/1": "Prado", "expenses/1": "Taxi",
        "document?traveler=Ana": "Ana", "itinerary/new?day=2027-05-04": "2027-05-04",
    }.items():  # fmt: skip
        assert f'value="{shown}"' in client.get(f"/trips/madrid/{url}").text, url
    assert re.search(r'type="submit" class="primary small" disabled', client.get("/trips/madrid/edit").text)


def test_a_booking_counts_as_spent(client, conn, trip):
    r = client.post("/trips/madrid/bookings/new", data=FLIGHT)
    assert "ABC123" in r.text and "Check-in opens Thu 29 Apr 21:30" in r.text and "USD 1,200.50" in r.text
    over = client.post("/trips/madrid/budget", data={"budget_usd": "1000", "budget_ars": ""}).text
    assert re.search(r'Over budget</span><span class="spacer"></span><span class="num">USD 200.50<', over)
    client.post("/trips/madrid/bookings/1", data=FLIGHT | {"cost": ""})
    assert service.get_part(conn, "bookings", 1)["cost"] is None
    assert "No flights, buses" in client.post("/trips/madrid/bookings/1/remove").text


def test_a_check_in_left_as_shown_moves_with_the_flight(client, conn, trip):
    def opens():
        return service.get_part(conn, "bookings", 1)["checkin"]["opens_at"]

    client.post("/trips/madrid/bookings/new", data=FLIGHT)
    shown = {"checkin_was": "2027-04-29T21:30", "checkin_opens_at": "2027-04-29T21:30"}
    client.post("/trips/madrid/bookings/1", data=FLIGHT | shown | {"start_date": "2027-05-03"})
    assert opens() == "2027-05-01T21:30"
    client.post(
        "/trips/madrid/bookings/1", data=FLIGHT | shown | {"checkin_opens_at": "2027-04-30T21:30", "whole_airline": "1"}
    )
    assert opens() == "2027-04-30T21:30"
    client.post("/trips/madrid/bookings/new", data=FLIGHT)
    assert service.get_part(conn, "bookings", 2)["checkin"]["hours_before"] == 24


def test_an_open_check_in_is_said_until_its_done(client, conn, trip):
    tomorrow = datetime.now(UTC) + timedelta(hours=30)
    soon = {"start_date": tomorrow.date().isoformat(), "start_time": tomorrow.strftime("%H:%M")}
    assert "Check-in open now" in client.post("/trips/madrid/bookings/new", data=FLIGHT | soon).text
    page = client.post("/trips/madrid/bookings/1/checked-in").text
    assert "Checked in" in page and "Check-in open now" not in page
    assert "Check-in open now" in client.post("/trips/madrid/bookings/1/checked-in?done=false").text


def test_the_itinerary_is_by_day_with_the_bookings_in_it(client, trip):
    client.post("/trips/madrid/itinerary/new", data={"title": "Late", "date": "2027-05-01", "time": "23:00"})
    client.post("/trips/madrid/itinerary/new", data={"title": "Early", "date": "2027-05-01", "time": "08:00"})
    text = client.post("/trips/madrid/bookings/new", data=FLIGHT).text
    days = text[text.index('id="itinerary"') : text.index('id="calendar"')]
    assert days.count("Sat 1 May") == 2  # The day, and its button's label.
    assert days.index("Early") < days.index("EZE → MAD") < days.index("Late")


def test_a_travelers_document(client, conn, trip):
    service.update_trip(conn, "madrid", travelers=["Ana"])
    r = client.post("/trips/madrid/document", data={"traveler": "Ana", "document": "Passport", "expires": "2027-05-05"})
    assert "expires 5 May 2027" in r.text and "Expires before the trip ends" in r.text
    assert "Add document" in client.post("/trips/madrid/document/remove", data={"traveler": "Ana"}).text
    assert client.post("/trips/madrid/document", data={"traveler": "Eve", "document": "Passport"}).status_code == 404


def test_the_map_looks_up_places_and_says_when_it_cant(client, conn, trip, monkeypatch):
    service.update_trip(conn, "madrid", destination="Madrid")
    monkeypatch.setattr(places, "ask", lambda text: (_ for _ in ()).throw(places.MapError("offline")))
    assert client.get("/trips/madrid/map").status_code == 502
    monkeypatch.setattr(places, "ask", lambda text: [{"category": "place", "lat": "40.4", "lon": "-3.7"}])
    found = client.get("/trips/madrid/map").json()
    assert not found["pending"] and found["points"][0]["lat"] == 40.4
    assert "40.4" in client.get("/trips/madrid").text


def test_the_map_says_what_each_thing_is_and_opens_its_form(client, conn, trip):
    service.update_trip(conn, "madrid", destination="Madrid")
    page = client.post("/trips/madrid/bookings/new", data=FLIGHT | {"end_date": "2027-05-02", "end_time": "14:30"}).text
    found = json.loads(re.search(r'id="map-data">(.*?)</script>', page, re.S)[1])
    route = found["routes"][0]
    assert (route["key"], route["edit"]) == ("bookings/1", "trips/madrid/bookings/1")
    assert route["lines"][1:] == ["12 h 00 min", "5 h ahead of EZE", "ABC123"]
    assert client.get("/" + route["edit"]).status_code == 200
    # Its row in the lists offers to show it, and the place says its nights and its clock.
    assert 'data-locate="bookings/1"' in page and "On arrival: 5 h ahead of EZE" in page
    strip = page[page.index('id="stays"') :]
    assert "On board" in strip and "5 h ahead of Ezeiza" in strip and "No hotel yet" in strip
    assert 'data-clock="Europe/Madrid"' in strip


def test_whats_gone_or_another_trips_isnt_found(client, conn, trip):
    service.add_trip(conn, name="Other")
    client.post("/trips/madrid/bookings/new", data=FLIGHT)
    assert client.get("/trips/nope").status_code == 404
    for url in ("bookings/1", "bookings/1/remove", "bookings/1/checked-in"):
        assert client.post(f"/trips/other/{url}", data=FLIGHT).status_code == 404
    assert client.post("/trips/madrid/trips/new", data={}).status_code == 422


def test_removing_the_trip(client, conn, trip):
    r = client.post("/trips/madrid/remove")
    assert "No trips yet" in r.text and r.headers["HX-Push-Url"] == "./"


def test_it_follows_the_apps_language_and_prefix(client, trip):
    page = client.get("/?lang=es", headers={"X-Forwarded-Prefix": "/trips"}).text
    assert '<base href="/trips/">' in page and "Nuevo viaje" in page and "1 – 10 may 2027" in page
    # lo9i drops cookies: the page says its language itself, and one that doesn't gets the last.
    assert "X-Trips-Language" in page and "Presupuesto" in client.get("/trips/madrid").text
    assert "Budget" in client.get("/trips/madrid", headers={"X-Trips-Language": "en"}).text


def test_the_map_comes_with_the_plugin(client):
    page = client.get("/").text
    assert "static/leaflet/leaflet.js" in page and not re.search(r'(src|href)="https?:', page)
    assert client.get("/static/leaflet/leaflet.js").status_code == 200
    assert client.get("/airports?q=Ezeiza").json()[0]["code"] == "EZE"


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


def test_the_packing_list_and_saved_places_on_the_page(client, conn, trip):
    assert "Passport" not in client.get("/trips/madrid").text
    assert "Underwear × 8" in client.post("/trips/madrid/packing/suggest").text
    client.post("/trips/madrid/packing/add", data={"item": "Book <b>"})
    items = packing.of(conn, "madrid")
    assert items[-1]["item"] == "Book <b>"
    assert "1/" in client.post(f"/trips/madrid/packing/{items[0]['id']}?done=true").text
    client.post("/trips/madrid/packing/templates/save", data={"name": "Summer"})
    client.post(f"/trips/madrid/packing/{items[0]['id']}/remove")
    assert "Summer" in client.get("/trips/madrid/packing/templates").text
    client.post("/trips/madrid/packing/templates/use", data={"name": "Summer"})
    assert len(packing.of(conn, "madrid")) == len(items)
    client.post("/trips/madrid/spots/new", data={"name": "Botín", "kind": "food", "address": "Cuchilleros 17"})
    assert "Put on a day" in client.get("/trips/madrid").text
    page = client.post("/trips/madrid/spots/1/day", data={"day": "2027-05-03"}).text
    assert "Put on a day" not in page and service.get_trip(conn, "madrid")["itinerary"][0]["date"] == "2027-05-03"
    assert client.post("/trips/other/spots/1/day", data={"day": "2027-05-03"}).status_code == 404


def test_every_day_of_a_short_trip_is_there(client, trip):
    assert client.get("/trips/madrid").text.count('class="day ') == 10


def test_the_page_asks_for_whats_missing_after(client, trip, monkeypatch):
    monkeypatch.setattr(view, "update", lambda conn, id, lang: True)
    assert client.get("/trips/madrid/fresh").json() == {"changed": True}


def test_the_calendar_button_says_what_it_did_and_whats_there(client, conn, trip, monkeypatch):
    calls = []

    def calling(plugin, tool, arguments):
        if tool == "list_calendars":
            return {"structured": {"calendars": CALENDARS}}
        calls.append(tool)
        return {"text": json.dumps({"id": f"e{len(calls)}"}), "structured": None}

    def press(on: str) -> tuple[str, str]:
        r = client.post(f"/trips/madrid/calendar?on={on}", headers={"X-Trips-Language": "es"})
        return r.text, json.loads(r.headers["HX-Trigger"])["trips:told"]

    monkeypatch.setattr(calendar_sync, "call", calling)
    # Which calendar is asked first, by its account, only those that can be written.
    assert 'hx-get="trips/madrid/calendar?adding=true"' in client.get("/").text
    form = client.get("/trips/madrid/calendar?adding=true").text
    assert "Work" in form and "Own" in form and "Holidays" not in form and "checked" not in form
    assert "Pick which calendar" in client.post("/trips/madrid/calendar?on=true").text and not calls
    assert "Pick which calendar" in client.post("/trips/madrid/calendar/pick", data={"calendar": "x"}).text
    r = client.post("/trips/madrid/calendar/pick", data={"calendar": "mac:OWN"})
    assert "Your trips go to Calendar (Own)." in r.headers["HX-Trigger"] and "Calendar (Own)" in r.text
    assert press("true")[1].startswith("Todavía no hay nada para agregar")
    assert press("false")[1] == "No había nada de este viaje en tu calendario."
    client.post("/trips/madrid/bookings/new", data=FLIGHT)
    client.post("/trips/madrid/itinerary/new", data={"title": "Prado", "date": "2027-05-02"})
    page, told = press("true")
    assert told == "Se agregaron 2 eventos a Calendar (Own)."
    assert "En tu calendario" in page and "1 vuelo, 0 hoteles, 1 actividad<" in page and ">Quitar</button>" in page
    r = client.post("/trips/madrid/calendar/pick", data={"calendar": "mac:WORK"})
    assert "events are now in Calendar (Work)" in r.headers["HX-Trigger"]
    page, told = press("false")
    assert told == "Se quitaron 2 eventos de tu calendario." and "Agregar al calendario" in page
    assert calls == (["create_event"] * 2 + ["delete_event"] * 2) * 2


def test_a_calendar_that_cant_be_changed_is_said(client, conn, trip, monkeypatch):
    def down(plugin, tool, arguments):
        raise OnlineError("calendar is off", 503)

    monkeypatch.setattr(calendar_sync, "call", down)
    assert "couldn&#39;t be read" in client.get("/trips/madrid/calendar").text
    db.set_setting(conn, "calendar", "mac:OWN")
    client.post("/trips/madrid/bookings/new", data=FLIGHT)
    r = client.post("/trips/madrid/calendar?on=true")
    assert "couldn't be updated now" in r.headers["HX-Trigger"] and "calendar is off" in r.text
    assert "0 flights, 0 hotels, 0 activities" in r.text


def test_a_shared_trip_says_so(client, conn, trip, monkeypatch):
    monkeypatch.setenv("TRIPS_SHARE_URL", "https://trips.example")
    assert "Shared by link" not in client.get("/").text
    assert "whoever has the link" in client.post("/trips/madrid/share?on=true").text
    assert "Shared by link" in client.get("/").text
    r = client.post("/trips/madrid/share?on=false")
    assert "no longer shared" in r.headers["HX-Trigger"] and "Shared by link" not in r.text


def test_a_past_trip_says_what_it_was(client, conn, trip):
    client.post("/trips/madrid/bookings/new", data=FLIGHT)
    assert 'class="summary"' not in client.get("/trips/madrid").text
    service.update_trip(conn, "madrid", status="done")
    assert 'class="summary"' in client.get("/trips/madrid").text


def test_the_ask_card_knows_the_picked_trip(client, conn, trip):
    service.update_trip(conn, "madrid", travelers=["Ana"])
    client.post("/trips/madrid/bookings/new", data=FLIGHT)
    page = client.get("/").text
    # Outside #screen, which is drawn again with each change.
    assert 'data-trip="madrid" data-name="' in page
    assert 'src="/_lo9i/ask-card.js"' in page and "static/ask.js?v=" in page
    context = client.get("/trips/madrid/ask-context").text
    assert context.startswith("The trip picked on the Trips page: Madrid (id: madrid).")
    assert "Travelers: Ana." in context and "Booking 1: flight, Iberia EZE to MAD, 2027-05-01 21:30." in context
    assert "ABC123" not in context
    assert client.get("/trips/nowhere/ask-context").status_code == 404


def test_the_page_knows_when_something_it_shows_changed(client, conn, trip):
    def stamp() -> str:
        return client.get("/changes").json()["stamp"]

    drawn = stamp()
    assert f'data-stamp="{drawn}"' in client.get("/").text and stamp() == drawn
    assert client.get("/changes").json()["trips"] == ["madrid"]
    service.update_trip(conn, "madrid", notes="Bring adapters")
    changed = stamp()
    assert changed != drawn
    client.post("/trips/madrid/packing/add", data={"item": "Socks"})
    assert stamp() != changed
    service.remove_trip(conn, "madrid")
    assert client.get("/changes").json()["trips"] == [] and client.get("/").status_code == 200


def test_every_number_of_the_budget_says_what_it_is(client, conn, trip):
    def card(lang: str, id: str = "budget") -> str:
        page = client.get("/trips/madrid", headers={"X-Trips-Language": lang}).text
        return re.sub(r"\s+", " ", page[page.index(f'id="{id}"') : page.index("</section>", page.index(f'id="{id}"'))])

    assert "No budget<" in card("en") and "Nothing spent yet." in card("en")
    client.post("/trips/madrid/bookings/new", data=FLIGHT)
    client.post("/trips/madrid/expenses/new", data={"description": "Taxi", "amount": "5", "currency": "USD"})
    without = card("es")

    def line(label: str, amount: str) -> str:
        return f'<span class="name">{label}</span><span class="spacer"></span><span class="num">{amount}</span>'

    # Each amount on the line that says what it is.
    assert "Sin presupuesto<" in without and 'class="bar' not in without and "over" not in without
    said = [line("Gastado", "USD 1.205,50"), line("Traslados (1 vuelo: Iberia)", "USD 1.200,50"),
            line("Reservas", "USD 0"), line("Otros gastos", "USD 5"), "Taxi"]  # fmt: skip
    assert [without.index(each) for each in said] == sorted(without.index(each) for each in said)
    bookings = card("es", "rides")
    assert "sin costo cargado" not in bookings
    assert "Total <strong>USD 1.200,50</strong>" in bookings and bookings.count("USD 1.200,50") == 2
    client.post("/trips/madrid/bookings/new", data=FLIGHT | {"provider": "SKY", "cost": ""})
    assert "sin costo cargado" in card("es", "rides") and "SKY" not in card("es")
    assert "¿Quitar “Taxi”?" in without and 'hx-post="trips/madrid/expenses/1/remove"' in without
    service.add_trip(conn, name="Rome")
    service.update_trip(conn, "madrid", budget_usd=2000, budget_ars=1000)
    both = card("en")
    for label, amount in (("Budget", "USD 2,000"), ("Spent", "USD 1,205.50"), ("Left", "USD 794.50"),
                          ("Budget", "ARS 1,000"), ("Spent", "ARS 0"), ("Left", "ARS 1,000")):  # fmt: skip
        assert line(label, amount) in both
    assert both.count('class="bar') == 2 and "No budget" not in both
    trips = client.get("/trips/madrid").text
    assert "<span>Spent USD 1,205.50</span>" in trips and ">Budget 2,000</span>" in trips


def test_what_moves_them_and_what_they_go_to_are_in_two_cards(client, conn, trip, monkeypatch):
    client.post("/trips/madrid/bookings/new", data=FLIGHT)
    bus = {"type": "bus", "provider": "Alsa", "from_place": "Madrid Sur", "to_place": "Toledo", "start_date": "2027-05-02",
           "start_time": "09:00", "cost": "10", "currency": "USD"}  # fmt: skip
    client.post("/trips/madrid/bookings/new", data=bus)
    museum = {"type": "museum", "provider": "Prado", "address": "Paseo del Prado", "start_date": "2027-05-03",
              "start_time": "10:00", "confirmation_code": "PR4D0", "cost": "15", "currency": "USD"}  # fmt: skip
    page = client.post("/trips/madrid/bookings/new", data=museum).text

    def card(id: str) -> str:
        start = page.index(f'id="{id}"')
        return page[start : page.index("</section>", start)]

    rides, bookings = card("rides"), card("bookings")
    assert "Iberia" in rides and "Alsa" in rides and "Prado" not in rides and "USD 1,210.50" in rides
    assert "Madrid Sur · Sun 2 May" in rides and "Toledo" in rides
    assert all(
        said in bookings for said in ("Prado", "Museum · 3 May 2027 10:00", "Paseo del Prado", "PR4D0", "USD 15")
    )
    assert "Iberia" not in bookings and "Alsa" not in bookings and "bookings/new?type=museum" in bookings
    budget = card("budget")
    assert "Transport (1 flight: Iberia; 1 bus: Alsa)" in budget and "Bookings (1 museum: Prado)" in budget
    assert "USD 1,225.50" in budget
    # On its day, with its pin in that day's color.
    monkeypatch.setattr(places, "ask", lambda text: [{"category": "tourism", "lat": "40.4", "lon": "-3.7"}])
    points = {p["title"]: p for p in client.get("/trips/madrid/map").json()["points"]}
    assert (points["Prado"]["kind"], points["Prado"]["day"]) == ("place", "2027-05-03")
    assert points["Alsa"]["kind"] == "bus"
    days = page[page.index('id="itinerary"') : page.index('id="calendar"')]
    assert "Museum · Paseo del Prado" in days and "Alsa Madrid Sur → Toledo" in days
    form = client.get("/trips/madrid/bookings/new?type=museum").text
    assert 'data-type="museum"' in form and '<option value="museum" selected>' in form


def test_the_form_hides_what_isnt_of_each_type(client):
    from trips.web.app import HERE

    css = (HERE / "static" / "app.css").read_text()
    for kind in service.BOOKING_TYPES:
        assert f'form[data-type="{kind}"] [data-for]:not([data-for~="{kind}"])' in css, kind


def test_a_place_suggested_is_saved_exactly_where_it_is(client, conn, trip, monkeypatch):
    found = [{"name": "Prado", "address": "Madrid", "lat": 40.41, "lon": -3.69}]
    monkeypatch.setattr(suggestions, "near", lambda conn, trip, text: found if text == "prad" else [])
    assert client.get("/trips/madrid/suggest?q=prad").json() == found
    assert client.get("/trips/nope/suggest?q=prad").status_code == 404
    assert 'data-suggest="trips/madrid/suggest"' in client.get("/trips/madrid/spots/new").text
    page = client.post("/trips/madrid/spots/new", data=found[0] | {"kind": "sight"}).text
    points = json.loads(re.search(r'id="map-data">(.*?)</script>', page, re.S)[1])["points"]
    assert [(p["key"], p["title"], p["lat"], p["lon"]) for p in points] == [("spots/1", "Prado", 40.41, -3.69)]
    # Its address changed by hand, which empties them (suggest.js), it's looked up again.
    client.post("/trips/madrid/spots/1", data={"name": "Prado", "kind": "sight", "address": "X", "lat": "", "lon": ""})
    assert service.get_part(conn, "spots", 1)["lat"] is None


DAY = {"title": "Trip", "date": "2027-05-02", "place": "Toledo"}


def pinned(conn):
    item = service.get_part(conn, "itinerary", 1)
    return item["lat"], item["lon"], item["osm"]


def test_a_town_picked_for_a_day_is_saved_exactly_where_it_is(client, conn, trip, monkeypatch):
    monkeypatch.setattr(suggestions, "towns", lambda conn, trip, text: [{"name": text}])
    assert client.get("/trips/madrid/suggest/towns?q=tole").json() == [{"name": "tole"}]
    monkeypatch.setattr(suggestions, "pin", lambda *_: pytest.fail("looked up again"))
    form = client.get("/trips/madrid/itinerary/new").text
    # Under the title and the place, the same.
    assert form.count('data-suggest="trips/madrid/suggest/towns"') == 2 and form.count('id="suggested"') == 1 and 'id="place-map"' in form
    page = client.post("/trips/madrid/itinerary/new", data=DAY | {"lat": "39.86", "lon": "-4.02", "osm": "R1"}).text
    points = json.loads(re.search(r'id="map-data">(.*?)</script>', page, re.S)[1])["points"]
    assert [(p["key"], p["lat"], p["lon"]) for p in points] == [("itinerary/1", 39.86, -4.02)]
    assert 'name="lat" value="39.86"' in client.get("/trips/madrid/itinerary/1").text
    # Written again as it was, it stays; by the assistant, another place isn't there.
    client.post("/trips/madrid/itinerary/1", data=DAY | {"title": "Day trip"})
    assert pinned(conn) == (39.86, -4.02, "R1")
    service.update_part(conn, "itinerary", 1, place="Segovia")
    assert pinned(conn) == (None, None, "")


def test_a_place_not_picked_is_a_town_of_the_country_or_is_asked_for(client, conn, trip, monkeypatch):
    monkeypatch.setattr(suggestions, "pin", lambda *_: {})
    monkeypatch.setattr(places, "guess", lambda *_: {"lat": 40.1, "lon": -3.1, "osm": "W2"})
    asked = client.post("/trips/madrid/itinerary/new", data=DAY)
    assert "Is this the place?" in asked.text and 'name="lat" value="40.1"' in asked.text
    assert asked.headers["HX-Retarget"] == "#panel" and not service.get_trip(conn, "madrid")["itinerary"]
    # Nowhere on the map, it's saved the second time.
    monkeypatch.setattr(places, "guess", lambda *_: None)
    asked = client.post("/trips/madrid/itinerary/new", data=DAY)
    assert "Not found on the map" in asked.text and 'name="asked" value="Toledo"' in asked.text
    client.post("/trips/madrid/itinerary/new", data=DAY | {"asked": "Toledo"})
    assert pinned(conn) == (None, None, "")
    monkeypatch.setattr(suggestions, "pin", lambda *_: {"lat": 39.4, "lon": -3.4, "osm": "R3"})
    client.post("/trips/madrid/itinerary/1", data=DAY | {"place": "Consuegra"})
    assert pinned(conn) == (39.4, -3.4, "R3")


def test_suggestions_that_cant_be_read_are_an_error(client, trip, monkeypatch):
    monkeypatch.setattr(suggestions, "near", lambda *_: (_ for _ in ()).throw(OnlineError("offline")))
    assert client.get("/trips/madrid/suggest?q=prad").status_code == 502


def test_each_day_has_its_color_in_the_itinerary_and_on_the_map(client, conn, trip, monkeypatch):
    monkeypatch.setattr(places, "ask", lambda text: [{"category": "tourism", "lat": "40.4", "lon": "-3.7"}])
    for day in ("2027-05-01", "2027-05-03"):
        service.add_part(conn, "itinerary", "madrid", title=day, date=day, time=None, place=f"Prado {day}", notes="")
    for name in ("Prado", "Retiro"):
        service.add_part(conn, "spots", "madrid", name=name, kind="sight", address="", notes="", lat=40.4, lon=-3.7)
    spots = {s["name"]: s["id"] for s in service.get_trip(conn, "madrid")["spots"]}
    service.plan_spot(conn, spots["Prado"], "2027-05-03", trip_id="madrid")
    found = client.get("/trips/madrid/map").json()
    colors = {d["date"]: d["color"] for d in found["days"]}
    # Those with nothing planned have theirs too, so a day's doesn't change with what others have.
    assert (colors["2027-05-01"], colors["2027-05-02"], colors["2027-05-03"]) == (0, 1, 2)
    days = {p["title"]: p["day"] for p in found["points"]}
    assert days["2027-05-01"] == "2027-05-01" and days["Prado"] == "2027-05-03" and days["Retiro"] is None
    page = client.get("/trips/madrid").text
    itinerary = page[page.index('id="itinerary"') :]
    assert itinerary.index("day on-day-0") < itinerary.index("day on-day-2")
    saved = page[page.index('id="spots"') :]
    # In the list, the one with a day has its color; the other stays yellow.
    assert saved.count("kind-spot on-day-2") == 1 and saved.count("kind-spot ") == 2


def test_every_days_color_is_in_the_styles(client):
    from trips.web.app import DAY_COLORS, HERE

    css = (HERE / "static" / "app.css").read_text()
    for n in range(DAY_COLORS):
        assert f".on-day-{n} " in css and css.count(f"--day-{n}: #") == 2
    assert f"--day-{DAY_COLORS}:" not in css


def test_every_card_is_the_grids_own_with_a_header_to_move_it_by(client, trip):
    client.post("/trips/madrid/bookings/new", data={"type": "flight", "provider": "Iberia", "start_date": "2027-05-01"})
    page = client.get("/trips/madrid").text
    parts = page[page.index('id="parts"') : page.index("<dialog")]
    cards = re.findall(r'<section class="card[^>]* data-card="(\w+)" data-columns="(full|half)">\s*<header', parts)
    assert [card for card, _ in cards] == [
        "map", "todos", "itinerary", "calendar", "rides", "bookings", "spots", "budget", "packing", "travelers",
    ]  # fmt: skip
    # None is inside another, or in a column of its own.
    for at in re.finditer(r'<section class="card', parts):
        before = parts[: at.start()]
        assert before.count("<section") == before.count("</section>") and before.count("<div") == before.count("</div>")
    assert "/_lo9i/cards.js" in page


def test_the_calendar_has_each_day_with_its_color_and_what_is_on_it(client, conn, monkeypatch):
    service.add_trip(conn, name="Lima", start_date="2027-01-30", end_date="2027-02-02")
    empty = {"confirmation_code": "SECRET", "cost": None, "currency": None, "notes": "SECRET"}
    flight = {"type": "flight", "provider": "Sky", "from_airport": "EZE", "to_airport": "LIM", "start_date": "2027-01-30",
              "start_time": "23:00", "end_date": "2027-01-31", "end_time": "02:00"}  # fmt: skip
    service.add_part(conn, "bookings", "lima", **empty | flight)
    hotel = {"type": "hotel", "provider": "Inn", "start_date": "2027-01-31", "start_time": None, "end_date": "2027-02-02",
             "end_time": None}  # fmt: skip
    service.add_part(conn, "bookings", "lima", **empty | hotel)
    client.post(
        "/trips/lima/itinerary/new", data={"title": "Larco", "date": "2027-02-01", "time": "10:00", "notes": "SECRET"}
    )
    trip, _ = view.get(conn, "lima")
    months = view.calendar(trip, _timeline(trip), date(2027, 1, 29))
    assert [m["month"] for m in months] == ["2027-01", "2027-02"] and all(len(m["days"]) % 7 == 0 for m in months)
    assert "SECRET" not in json.dumps(months)
    days = [d for m in months for d in m["days"] if d]
    # No day is there twice, though both months have a week of the other's.
    on = {d["date"]: d for d in days}
    assert len(on) == len(days)
    assert [d["date"] for d in days if d["trip"]] == ["2027-01-30", "2027-01-31", "2027-02-01", "2027-02-02"]
    assert len({on[d]["color"] for d in on if on[d]["trip"]}) == 4 and on["2027-01-29"]["color"] is None
    marks = {day: d["marks"] for day, d in on.items() if d["marks"]}
    assert marks == {
        "2027-01-28": ["checkin"], "2027-01-30": ["flight"], "2027-01-31": ["flight", "hotel"], "2027-02-01": ["hotel", "plan"],
    }  # fmt: skip
    assert [e["event"] for e in on["2027-02-02"]["entries"]] == ["check_out"]
    assert [d["date"] for d in days if d["today"]] == ["2027-01-29"]
    page = client.get("/trips/lima").text
    for day in on:
        assert page.count(f'data-on="{day}"') == page.count(f'data-about-day="{day}"') <= 1
    assert page.count("data-on=") == 5 and "Check-in opens" in page and "January 2027" in page
    # The flight's line has its day, for the calendar to show it.
    assert [r["day"] for r in client.get("/trips/lima/map").json()["routes"]] == ["2027-01-30"]


def test_the_calendar_brings_the_month_a_check_in_opens_in(client, conn):
    service.add_trip(conn, name="Lima", start_date="2027-03-01", end_date="2027-03-02")
    client.post("/trips/lima/bookings/new", data=FLIGHT | {"start_date": "2027-03-01"})
    trip, _ = view.get(conn, "lima")
    # 1 March is a Monday: the days before it are in no week of its month.
    assert [m["month"] for m in view.calendar(trip, _timeline(trip))] == ["2027-02", "2027-03"]
    service.add_trip(conn, name="No dates")
    trip, _ = view.get(conn, "no-dates")
    assert view.calendar(trip, _timeline(trip)) == [] and 'id="calendar"' not in client.get("/trips/no-dates").text
