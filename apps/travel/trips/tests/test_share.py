import pytest
from helpers import FLIGHT, HOTEL
from starlette.testclient import TestClient

from trips import service, share
from trips.web.app import create_app, shared_page


@pytest.fixture
def chile(conn):
    service.add_trip(conn, name="Chile", start_date="2027-01-06", end_date="2027-01-10", travelers=["Ana"],
                     notes="SECRET-notes", budget_usd=98765)  # fmt: skip
    hidden = {"confirmation_code": "SECRET-code", "cost": 43210, "currency": "USD", "notes": "SECRET-seat"}
    service.add_part(conn, "bookings", "chile", **FLIGHT | hidden)
    service.add_part(conn, "bookings", "chile", **HOTEL | hidden | {"address": "Alameda 1"})
    service.add_part(conn, "itinerary", "chile", title="Museo", date="2027-01-07", time="10:00", place="Centro",
                     notes="SECRET-plan")  # fmt: skip
    service.add_part(conn, "expenses", "chile", description="SECRET-taxi", amount=5, currency="USD", date=None)
    service.set_document(conn, "Ana", "SECRET-passport")
    return "chile"


def test_the_link_shows_the_trip_and_nothing_private(conn, chile):
    public = TestClient(share.create_app(shared_page))
    token = share.turn(conn, chile, True)
    page = public.get(f"/t/{token}")
    for shown in ("Chile", "Ana", "JetSMART", "AEP", "22:22", "Plaza", "Alameda 1", "Museo", "10:00"):
        assert shown in page.text, shown
    for hidden in ("SECRET", "98,765", "98765", "43,210", "43210", "<script"):
        assert hidden not in page.text, hidden
    assert page.headers["cache-control"] == "no-store" and "noindex" in page.headers["x-robots-tag"]


def test_it_stops_for_good_and_nothing_else_is_served(conn, chile):
    public = TestClient(share.create_app(shared_page))
    first = share.turn(conn, chile, True)
    share.turn(conn, chile, False)
    second = share.turn(conn, chile, True)
    assert first != second and public.get(f"/t/{first}").status_code == 404
    for path in ("/", "/trips/chile", "/t/", "/t/None", "/t/chile", f"/t/{second}/x", "/static/app.css"):
        assert public.get(path).status_code == 404, path
    assert public.post(f"/t/{second}").status_code == 405


def test_the_page_makes_a_link_only_with_a_public_address(conn, chile, monkeypatch):
    client = TestClient(create_app())
    assert "Create link" not in client.get("/trips/chile/share").text
    monkeypatch.setenv("TRIPS_SHARE_URL", "http://insecure.example")
    assert share.base() == ""
    monkeypatch.setenv("TRIPS_SHARE_URL", "https://family.example/")
    assert "Create link" in client.get("/trips/chile/share").text
    shared = client.post("/trips/chile/share?on=true").text
    assert share.link(share.token_of(conn, chile)) in shared and "https://family.example/t/" in shared
    file = client.get("/trips/chile/share/file")
    assert "attachment" in file.headers["content-disposition"] and "SECRET" not in file.text
