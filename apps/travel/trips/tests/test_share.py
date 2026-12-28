import io
from pathlib import Path

import httpx
import pytest
from PIL import Image
from starlette.testclient import TestClient

from helpers import FLIGHT, HOTEL
from trips import mail, online, pdf, service, share
from trips.online import OnlineError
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


# --- The PDF, and sending it ---


@pytest.fixture
def tiles(monkeypatch):
    """OpenStreetMap's, blank."""
    out = io.BytesIO()
    Image.new("RGB", (256, 256), "white").save(out, "PNG")
    monkeypatch.setattr(pdf, "_tile", lambda z, x, y: out.getvalue())


@pytest.fixture
def written(monkeypatch):
    """Every text put in a PDF."""
    texts: list[str] = []
    plain = pdf.plain
    monkeypatch.setattr(pdf, "plain", lambda text: texts.append(text) or plain(text))
    return texts


def test_the_pdf_has_the_trip_its_map_and_nothing_private(conn, chile, tiles, written):
    file = TestClient(create_app()).get("/trips/chile/share/pdf")
    assert file.content.startswith(b"%PDF") and b"/Subtype /Image" in file.content
    assert file.headers["content-disposition"] == 'inline; filename="chile.pdf"'
    said = "\n".join(written)
    for shown in ("Chile", "Ana", "JetSMART", "20:00  AEP", "22:22  SCL", "Plaza", "Alameda 1", "Museo", "Centro"):
        assert shown in said, shown
    for hidden in ("SECRET", "98,765", "98765", "43,210", "43210"):
        assert hidden not in said, hidden


def test_without_internet_the_pdf_goes_without_its_map(conn, chile, monkeypatch):
    def offline(z, x, y):
        raise OnlineError("offline")

    monkeypatch.setattr(pdf, "_tile", offline)
    file = TestClient(create_app()).get("/trips/chile/share/pdf?download=1")
    assert file.content.startswith(b"%PDF") and b"/Subtype /Image" not in file.content
    assert file.headers["content-disposition"].startswith("attachment")


def test_the_pdfs_fonts_get_only_what_they_can_write():
    assert pdf.plain("✈️ Łódź → São Paulo 🎉") == "Lódz – São Paulo"


@pytest.fixture
def lo9i(monkeypatch):
    """The contacts plugin and lo9i's send_email: what was sent, and what it fails with."""
    ana = {"name": "Ana Paz", "emails": [{"label": "home", "value": "ana@example.com"}]}
    out = {"sent": [], "asked": [], "fails": None}

    def call(plugin, tool, arguments):
        if (plugin, tool) == ("contacts", "find_contact"):
            out["asked"].append(arguments["query"])
            return {"structured": {"result": [ana, {"name": "No email", "emails": []}]}}
        assert (plugin, tool) == ("lo9i", "send_email")
        if out["fails"]:
            raise OnlineError(out["fails"])
        file = Path(arguments["attachments"][0])
        out["sent"].append(arguments | {"attachments": [(file.name, file.read_bytes()[:4])], "path": file})
        return {"text": "sent"}

    monkeypatch.setattr(mail, "call", call)
    return out


def test_the_form_offers_the_travelers_and_whoever_is_looked_up(conn, chile, lo9i):
    client = TestClient(create_app())
    people = client.get("/trips/chile/share/people").text
    assert lo9i["asked"] == ["Ana"] and 'value="ana@example.com" ><span>Ana Paz' in people and "No email" not in people
    found = client.get("/trips/chile/share/people?typed=paz&to=juan@example.com").text
    assert lo9i["asked"][-1] == "paz" and 'value="juan@example.com" checked' in found and "Ana Paz" in found
    client.get("/trips/chile/share/people?typed=x@example.com")
    assert len(lo9i["asked"]) == 2


def test_the_pdf_is_sent_to_those_picked_and_typed(conn, chile, tiles, lo9i, path):
    client = TestClient(create_app())
    form = {"to": ["ana@example.com"], "typed": "Juan@example.com, ana@example.com", "note": "¡Miren!"}
    r = client.post("/trips/chile/share/send", data=form, headers={"X-Trips-Language": "es"})
    [email] = lo9i["sent"]
    assert email["to"] == ["ana@example.com", "Juan@example.com"] and email["attachments"] == [("chile.pdf", b"%PDF")]
    assert email["subject"] == "Chile (6 – 10 ene 2027)" and email["body"].startswith("¡Miren!\n\nTe comparto")
    # It says so in the popup, which stays until it's closed.
    assert "El PDF se envió a ana@example.com, Juan@example.com." in r.text and 'class="share-sent"' in r.text
    # In the plugin's data folder while it's sent, and gone after.
    assert email["path"].is_relative_to(path.parent) and not email["path"].parent.exists()


def test_what_wasnt_sent_is_said_and_the_form_stays(conn, chile, tiles, lo9i):
    client = TestClient(create_app())

    def post(**form):
        r = client.post("/trips/chile/share/send", data=form)
        assert r.headers["HX-Retarget"] == "#panel" and "HX-Trigger" not in r.headers
        return r.text

    assert "Pick who to send it to" in post(note="hi")
    assert "isn&#39;t an email address" in post(typed="ana")
    lo9i["fails"] = "No email account is set up."
    failed = post(to=["ana@example.com"], note="hi there")
    assert (
        "No email account is set up." in failed and "hi there" in failed and 'value="ana@example.com" checked' in failed
    )
    assert not lo9i["sent"]


def test_a_send_nobody_answered_in_time_isnt_said_to_have_failed(conn, chile, tiles, monkeypatch):
    for name, value in (("LO9I_URL", "http://lo9i"), ("LO9I_PLUGIN", "trips"), ("LO9I_PLUGIN_TOKEN", "x")):
        monkeypatch.setenv(name, value)
    fails = {
        httpx.ReadTimeout("slow"): "may have been sent",
        httpx.ConnectError("off"): "It wasn&#39;t sent.",
        httpx.Response(504, json={"detail": "took too long"}): "may have been sent",
        httpx.Response(
            200, json={"is_error": True, "text": "Sending failed: no"}
        ): "It wasn&#39;t sent. Sending failed",
    }
    for answer, said in fails.items():

        def post(*_, answer=answer, **__):
            if isinstance(answer, Exception):
                raise answer
            return answer

        monkeypatch.setattr(online.httpx, "post", post)
        page = TestClient(create_app()).post("/trips/chile/share/send", data={"to": ["ana@example.com"]}).text
        assert said in page and 'value="ana@example.com" checked' in page
        assert ('class="error"' in page) == ("wasn" in said)
