import html
import io
import re
from pathlib import Path

import httpx
import pytest
from PIL import Image
from reportlab.platypus import Paragraph
from starlette.testclient import TestClient

from helpers import FLIGHT, HOTEL
from trips import country, db, mail, online, packing, pdf, pdf_map, photos, plugs, rates, service, share, webpage, wiki
from trips.online import OnlineError, keep
from trips.web.app import create_app, shared_page
from trips.words import Words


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
    # It has the codes, as the PDF; and no more than it.
    assert "attachment" in file.headers["content-disposition"] and "SECRET-code" in file.text
    assert "SECRET" not in file.text.replace("SECRET-code", "")


# --- The PDF, and sending it ---


@pytest.fixture
def tiles(monkeypatch):
    """OpenStreetMap's, blank."""
    out = io.BytesIO()
    Image.new("RGB", (256, 256), "white").save(out, "PNG")
    monkeypatch.setattr(pdf_map, "tile", lambda z, x, y: out.getvalue())


@pytest.fixture
def written(monkeypatch):
    """Every text put in a PDF."""
    texts: list[str] = []
    plain = pdf.plain
    monkeypatch.setattr(pdf, "plain", lambda text: texts.append(text) or plain(text))
    return texts


def test_the_pdf_has_the_trip_its_map_and_nothing_private(conn, chile, tiles, written):
    packing.add(conn, "chile", ["Sunscreen"])
    file = TestClient(create_app()).get("/trips/chile/share/pdf")
    assert file.content.startswith(b"%PDF") and b"/Subtype /Image" in file.content
    assert file.headers["content-disposition"] == 'inline; filename="chile.pdf"'
    said = "\n".join(written)
    service_shown = (
        "Chile",
        "Ana",
        "JetSMART",
        "20:00",
        "AEP",
        "22:22",
        "SCL",
        "Plaza",
        "Alameda 1",
        "Museo",
        "Centro",
    )
    # The map needs no title.
    assert "Map" not in written
    # Its codes too, which the link doesn't have: it goes only to who it's sent to.
    for shown in (*service_shown, "SECRET-code", "Sunscreen"):
        assert shown in said, shown
    for hidden in ("SECRET-notes", "SECRET-seat", "SECRET-plan", "SECRET-taxi", "SECRET-passport", "98,765", "98765",
                   "43,210", "43210"):  # fmt: skip
        assert hidden not in said, hidden


def test_without_internet_the_pdf_goes_without_its_map(conn, chile, monkeypatch):
    def offline(z, x, y):
        raise OnlineError("offline")

    monkeypatch.setattr(pdf_map, "tile", offline)
    file = TestClient(create_app()).get("/trips/chile/share/pdf?download=1")
    assert file.content.startswith(b"%PDF") and b"/Subtype /Image" not in file.content
    assert file.headers["content-disposition"].startswith("attachment")


def test_the_pdfs_fonts_get_only_what_they_can_write():
    assert pdf.plain("✈️ Łódź → São Paulo 🎉") == "Łódź → São Paulo"


def test_an_address_that_starts_with_the_places_name_says_it_once(conn, chile, tiles, written):
    service.add_part(
        conn,
        "itinerary",
        "chile",
        title="La Moneda",
        date="2027-01-08",
        time=None,
        notes=None,
        place="La Moneda, Morandé 130",
    )
    TestClient(create_app()).get("/trips/chile/share/pdf")
    assert "Morandé 130" in written and "La Moneda, Morandé 130" not in written


def test_a_days_color_is_the_pages():
    css = (Path(pdf.__file__).parent / "web" / "static" / "app.css").read_text()
    light = next(line for line in css.splitlines() if "light" in line and "--day-0" in line)
    assert re.findall(r"--day-\d: (#\w+)", light) == [f"#{c.hexval()[2:]}" for c in pdf.DAYS]


def test_a_long_code_is_written_whole(conn, chile, tiles, written, monkeypatch):
    lines = []
    draw = pdf.Canvas.drawString
    monkeypatch.setattr(
        pdf.Canvas, "drawString", lambda c, x, y, text, *a, **k: lines.append(text) or draw(c, x, y, text)
    )
    conn.execute("UPDATE bookings SET confirmation_code = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ-123' WHERE type = 'flight'")
    conn.commit()
    TestClient(create_app()).get("/trips/chile/share/pdf")
    assert "ABCDEFGHIJKLMNOPQRSTUVWXYZ-123" in lines


def test_the_map_is_of_where_the_places_are_with_the_flights_apart():
    def point(kind, key, lat, lon):
        return {"kind": kind, "key": key, "title": key, "lat": lat, "lon": lon}

    found = {
        "points": [point("destination", "d", -33.4, -70.6), point("place", "itinerary/1", -33.02, -71.55),
                   point("place", "itinerary/2", -33.44, -70.65), point("place", "itinerary/3", -33.41, -70.57),
                   point("spot", "spots/1", -33.4, -70.6), point("airport", "airport/AEP", -34.5, -58.4)],
        "routes": [{"from": {"code": "AEP", "lat": -34.5, "lon": -58.4}, "to": {"code": "SCL", "lat": -33.4, "lon": -70.8}}],
    }  # fmt: skip
    main, coast, flights = pdf_map.views(found, {"itinerary/2": "red"}, "Flights")
    # Places saved without a day aren't in the document.
    assert [p.name for p in main.pins] == ["itinerary/2", "itinerary/3"] and main.pins[0].color == "red"
    assert [p.name for p in coast.pins] == ["itinerary/1"]
    assert [p.name for p in flights.pins] == ["AEP", "SCL"] and len(flights.lines) == 1


def test_photos_are_read_once_with_whose_they_are(conn, path, monkeypatch):
    asked = []
    out = io.BytesIO()
    Image.new("RGB", (400, 300), "red").save(out, "PNG")

    class Answer:
        content = out.getvalue()

    claim = {"P18": [{"mainsnak": {"datavalue": {"value": "A_b.jpg"}}}]}
    info = {"thumburl": "https://thumb/1280px-A_b.jpg?utm=1", "descriptionurl": "https://commons/A",
            "extmetadata": {"Artist": {"value": "<a href='x'>Ana</a> &amp; co"}, "LicenseShortName": {"value": "CC BY 4.0"}}}  # fmt: skip
    monkeypatch.setattr(wiki, "entities", lambda ids, _: asked.append(ids) or {"Q1": {"claims": claim}, "Q2": {}})
    monkeypatch.setattr(wiki, "get", lambda *_: {"query": {"pages": [{"title": "File:A b.jpg", "imageinfo": [info]}]}})
    monkeypatch.setattr(photos, "read", lambda url: asked.append(url) or Answer())
    for _ in range(2):
        photos.update(conn, ["Q1", "Q2"])
    assert asked == [["Q1", "Q2"], "https://thumb/330px-A_b.jpg"]
    photo = photos.of(conn, "Q1")
    assert (photo["artist"], photo["license"]) == ("Ana & co", "CC BY 4.0") and photo[
        "path"
    ].parent == path.parent / "photos"
    assert photos.of(conn, "Q2") is None


def test_a_country_says_its_numbers_that_hold_now(conn, monkeypatch):
    def claim(value, rank="normal", **qualifiers):
        value = {"id": value} if value.startswith("Q") else value
        said = {k: [{"datavalue": {"value": {"id": v}}}] for k, v in qualifiers.items()}
        return {"rank": rank, "mainsnak": {"datavalue": {"value": value}}, "qualifiers": said}

    names = {"Q10": "133", "Q11": "policía", "Q12": "peso", "Q13": "escudo", "Q14": "Tipo L", "Q15": "español"}
    items = {id: {"labels": {"es": {"value": name}}} for id, name in names.items()}
    items["Q12"]["claims"] = {"P498": [claim("CLP")]}
    volts = claim("") | {"mainsnak": {"datavalue": {"value": {"amount": "+220", "unit": "V"}}}}
    volts["qualifiers"] = {"P2144": [{"datavalue": {"value": {"amount": "+50", "unit": "Hz"}}}]}
    items["Q1"] = {"claims": {"P17": [claim("Q2")]}}
    items["Q2"] = {"labels": {"es": {"value": "Chile"}}, "claims": {
        "P297": [claim("CL")], "P2852": [claim("Q10", P366="Q11")], "P38": [claim("Q13", P582="Q9"), claim("Q12")],
        "P2853": [claim("Q14")], "P37": [claim("Q15")], "P2884": [volts]}}  # fmt: skip
    monkeypatch.setattr(wiki, "entities", lambda ids, _: {i: items[i] for i in ids})
    country.update(conn, ["Q1"], "es")
    [chile] = country.of(conn, ["Q1"], "es", "AR")
    assert chile["emergency"] == [{"for": "policía", "number": "133"}] and chile["currency"] == "peso · CLP"
    assert (chile["plugs"], chile["languages"]) == ([{"item": "Q14", "name": "Tipo L"}], ["español"])
    assert (chile["money"], chile["power"]) == ("CLP", [{"volts": 220, "hertz": 50}])
    # At home there's nothing to tell.
    assert country.of(conn, ["Q1"], "es", "CL") == []


def test_the_dollar_and_the_sockets_of_where_they_go(conn, chile, tiles, written, monkeypatch):
    facts = {"name": "Chile", "code": "CL", "emergency": [], "currency": "peso · CLP", "money": "CLP", "languages": [],
             "power": [{"volts": 220, "hertz": 50}],
             "plugs": [{"item": i, "name": n} for i, n in (("Q1520890", "Type L"), ("Q1378312", "Europlug"), ("Q9", "odd"))]}  # fmt: skip
    monkeypatch.setattr(country, "of", lambda *_: [facts])
    paragraphs = []

    class Written(Paragraph):
        def __init__(self, text, style):
            paragraphs.append(text)
            super().__init__(text, style)

    monkeypatch.setattr(pdf, "Paragraph", Written)
    client = TestClient(create_app())
    # Its rate isn't known: the rest is said without it.
    assert client.get("/trips/chile/share/pdf").status_code == 200
    assert "Peso · CLP" in written and not any("1 USD" in p for p in paragraphs)
    keep(conn, rates.NOW, {"day": "2026-12-28", "usd": {"USD": 1, "CLP": 912.5}})
    client.get("/trips/chile/share/pdf")
    said = "\n".join(paragraphs)
    assert "1 USD = 912.50 CLP" in said and "1,000 CLP = 1.10 USD" in said
    assert "28 Dec 2026" in said and rates.SOURCE_PAGE in said
    assert {"220 V · 50 Hz", "Type C", "Type L", "Odd"} <= set(written)


def test_a_flight_says_what_each_of_its_times_is(conn, chile, tiles, written):
    client = TestClient(create_app())
    public = TestClient(share.create_app(shared_page))
    link = f"/t/{share.turn(conn, chile, True)}"

    def everywhere():
        written.clear()
        client.get("/trips/chile/share/pdf")
        return "\n".join(written), client.get("/trips/chile").text, public.get(link).text

    for text in everywhere():
        for said in ("Departure", "Flight time", "2 h 22 min", "Arrival", "Wed 6 Jan"):
            assert said in text, said
        assert "local times" in text.lower()
        # The day it lands is said only when it's another.
        assert "SCL · Wed" not in text
    # One that lands another day says which.
    conn.execute("UPDATE bookings SET end_date = '2027-01-08', end_time = '01:10' WHERE type = 'flight'")
    conn.commit()
    pdf_, page, shared = everywhere()
    assert "Fri 8 Jan" in pdf_ and "SCL · Fri 8 Jan" in page and "SCL · Fri 8 Jan" in shared
    db.set_setting(conn, "language", "es")
    assert all(s in client.get("/trips/chile").text for s in ("Salida", "Tiempo de vuelo", "Hora de llegada"))


def test_a_flight_in_the_itinerary_says_when_it_arrives_too(conn, chile, tiles, monkeypatch):
    rows = []
    legs = pdf._legs
    monkeypatch.setattr(pdf, "_legs", lambda flight, t, color: rows.append(t.legs(flight)) or legs(flight, t, color))
    client = TestClient(create_app())
    client.get("/trips/chile/share/pdf")
    assert rows == [[("Departure", "20:00", "AEP"), ("Flight time", "2 h 22 min", ""), ("Arrival", "22:22", "SCL")]]
    page = client.get("/trips/chile").text
    entry = page.split('class="legs"')[1].split("</button>")[0]
    for said in ("Departure", "20:00", "AEP", "Flight time", "2 h 22 min", "Arrival", "22:22", "SCL"):
        assert said in entry, said
    flight = {"from_airport": "AEP", "to_airport": None, "start_date": "2027-01-06", "start_time": None,
              "end_date": "2027-01-07", "end_time": "05:40", "minutes_in_air": None}  # fmt: skip
    assert Words("en").legs(flight) == [("Departure", "—", "AEP"), ("Arrival", "05:40", "Thu 7 Jan")]


def test_the_pdf_has_what_moves_them_apart_from_what_they_go_to(conn, chile, tiles, written):
    bus = {"type": "bus", "provider": "Turbus", "from_place": "Alameda", "to_place": "Viña", "start_date": "2027-01-08",
           "start_time": "09:00", "end_date": None}  # fmt: skip
    service.add_part(conn, "bookings", "chile", **HOTEL | bus)
    tour = {"type": "tour", "provider": "Cajón del Maipo", "address": "Plaza Italia", "start_date": "2027-01-09",
            "start_time": "08:00", "end_date": None, "confirmation_code": "T0UR", "cost": 77123, "currency": "CLP"}  # fmt: skip
    service.add_part(conn, "bookings", "chile", **HOTEL | tour)
    TestClient(create_app()).get("/trips/chile/share/pdf")
    order = [written.index(s) for s in ("Transport", "Itinerary", "Bookings")]
    assert order == sorted(order)
    assert "Turbus Alameda → Viña" in written and "Tour · 9 Jan 2027 08:00" in written and "T0UR" in written
    # A bus that doesn't say when it arrives says where.
    assert Words("en").legs(service.get_part(conn, "bookings", 3))[1] == ("Arrival", "—", "Viña")
    assert not any("77,123" in s or "77123" in s for s in written)


def test_the_pdfs_head_goes_from_home_to_the_last_place():
    def through(*legs):
        return [a["code"] for a in pdf._route({"flights": [{"from_airport": a, "to_airport": b} for a, b in legs]})]

    # Back to the other airport of the same city is back home.
    assert through(("AEP", "SCL"), ("SCL", "EZE")) == ["AEP", "SCL"]
    assert through(("EZE", "GRU"), ("GRU", "LIS"), ("OPO", "MAD")) == ["EZE", "MAD"]
    assert through(("EZE", "GRU"), ("GRU", "LIS")) == ["EZE", "GRU", "LIS"]
    assert through(("AEP", "SCL")) == ["AEP", "SCL"]
    # One that lacks an airport has no way to draw.
    assert through(("AEP", None)) == through() == []


def test_the_pdfs_head_has_the_flag_or_a_pennant(conn, chile, tiles, monkeypatch, tmp_path):
    drawn = []
    draw = pdf.Canvas.drawImage
    monkeypatch.setattr(pdf.Canvas, "drawImage", lambda c, *a, **k: drawn.append(a[3:5]) or draw(c, *a, **k))
    client = TestClient(create_app())
    client.get("/trips/chile/share/pdf")
    without = len(drawn)
    Image.new("RGB", (330, 220), "red").save(tmp_path / "flag.jpg")
    flag = {"path": tmp_path / "flag.jpg", "name": "Flag of Chile.svg", "artist": "", "license": "Public domain"}
    monkeypatch.setattr(country, "items", lambda *_: {"CL": "Q298"})
    monkeypatch.setattr(photos, "of", lambda _, item: flag if item == photos.flag("Q298") else None)
    drawn.clear()
    assert client.get("/trips/chile/share/pdf").status_code == 200
    assert len(drawn) == without + 1 and drawn[0] == pytest.approx(pdf._Title.FLAG)


def test_the_first_page_has_the_flights_there_and_back(conn, chile, tiles, monkeypatch):
    pages = []
    draw = pdf._Pass.draw
    monkeypatch.setattr(pdf._Pass, "draw", lambda card: pages.append(card.canv.getPageNumber()) or draw(card))
    back = dict(conn.execute("SELECT * FROM bookings WHERE type = 'flight'").fetchone())
    fields = {k: back[k] for k in service.get_part(conn, "bookings", back["id"]) if k in HOTEL}
    fields |= {"from_airport": "SCL", "to_airport": "EZE", "start_date": "2027-01-10", "end_date": "2027-01-10"}
    service.add_part(conn, "bookings", "chile", **HOTEL | fields)
    TestClient(create_app()).get("/trips/chile/share/pdf")
    assert pages == [1, 1]


def test_a_countrys_flag_is_the_one_it_has_now():
    def claim(name, **said):
        return {"mainsnak": {"datavalue": {"value": name}}, "qualifiers": said}

    entity = {"claims": {"P41": [claim("Old.svg", P582=[{}]), claim("Flag_of_Chile.svg")]}}
    assert photos._file(entity, flag=True) == "Flag of Chile.svg" and photos._file(entity) == ""


def test_the_page_and_the_pdf_are_made_of_the_same_parts(conn, chile, tiles, monkeypatch):
    packing.add(conn, "chile", ["Sunscreen"])
    bus = {"type": "bus", "provider": "Turbus", "from_place": "Alameda", "to_place": "Viña", "start_date": "2027-01-08"}
    service.add_part(conn, "bookings", "chile", **HOTEL | bus)
    facts = {"name": "Chile", "code": "CL", "emergency": [], "currency": "peso · CLP", "money": "CLP", "languages": [],
             "power": [{"volts": 220, "hertz": 50}], "plugs": [{"item": "Q1520890", "name": "Type L"}]}  # fmt: skip
    monkeypatch.setattr(country, "of", lambda *_: [facts])
    keep(conn, rates.NOW, {"day": "2026-12-28", "usd": {"USD": 1, "CLP": 912.5}})
    stories = []
    story = pdf.story
    monkeypatch.setattr(pdf, "story", lambda *a: stories.append(story(*a)) or list(stories[-1]))
    in_pdf = []
    for draw in ("drawString", "drawRightString"):
        real = getattr(pdf.Canvas, draw)
        monkeypatch.setattr(
            pdf.Canvas,
            draw,
            lambda c, x, y, text, *a, real=real, **k: in_pdf.append(text) or real(c, x, y, text, *a, **k),
        )
    client = TestClient(create_app())
    client.get("/trips/chile/share/pdf")
    page = client.get("/trips/chile/share/file").text
    first, second = ([type(part).__name__ for part in parts] for parts in stories)
    assert first == second and {"_Title", "_Summary", "Maps"} <= set(first)
    # What's drawn in the PDF is drawn in the page, but the foot of each sheet.
    wide = html.unescape(re.sub(r'<svg[^>]* class="narrow".*?</svg>', "", page, flags=re.DOTALL))
    drawn = [text for text in in_pdf if text and not text.startswith(("Page ", "Chile · "))]
    assert len(drawn) > 30 and [text for text in drawn if f">{text}<" not in wide] == []
    titles = re.findall(r"<h2[^>]*>(.*?)</h2>", page)
    assert titles == ["Transport", "Itinerary", "Bookings", "Calendar", "Good to know", "Packing list"]
    for said in ("Departure", "Flight time", "Arrival", "SECRET-code", "1 USD = 912.50 CLP", "220 V · 50 Hz", "Type L"):
        assert said in wide, said


def test_the_page_draws_every_kind_of_part_or_says_so():
    with pytest.raises(TypeError, match="can't draw a Flowable"):
        webpage.make([pdf.Flowable()], "x", Words("en"))


def test_the_page_needs_nothing_from_elsewhere_and_fits_a_phone(conn, chile, tiles):
    items = [f"Thing {n}" for n in range(1, 9)]
    packing.add(conn, "chile", items)
    page = TestClient(create_app()).get("/trips/chile/share/file").text
    # In one column there, so in the list's order.
    assert re.findall(r">(Thing \d)<", page) == items
    assert not re.search(r"<script|<link|src=|url\((?!data:|#)|href=\"(?!data:|https://)", page)
    assert page.count('class="wide"') == page.count('class="narrow"') > 4
    assert 'format("woff")' in page and len(page) < 1_000_000


def test_every_socket_with_a_letter_is_drawn():
    assert sorted(letter for letter, _ in plugs.TYPES.values()) == sorted(plugs.FACES)
    canvas = pdf.Canvas(io.BytesIO())
    for letter in plugs.FACES:
        plugs.draw(canvas, letter, 0, 0, 40, "white", "gray", "gray", "black")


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
