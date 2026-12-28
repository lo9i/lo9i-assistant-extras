"""The tours of a town's guide, and saving one. No network."""

import json
import re

import pytest
from fastapi.testclient import TestClient

from trips import places, service, sights, tours, view, wiki
from trips.online import OnlineError
from trips.web.app import create_app

TOWN = {"key": "k", "id": "Q1", "name": "Santiago", "wikidata": "Q1", "lat": -33.44, "lon": -70.65}
ES = """== Ver ==
* {{ver|nombre=Museo|descripción=Con visita guiada}}
== Hacer ==
* {{do
| name=Desvíos | url=https://desvios.example/es
| content=Caminatas guiadas y tours privados.
}}
* {{do|name=Nadar|content=En la piscina.}}
== Comer ==
* {{listado|nombre=Bar|descripción=Tour de cervezas}}
"""
EN = """==Get around==
===By tour bus===
* {{do | name=Hop on – Hop off | url=http://bus.example/ {{dead link|2018}} | hours=09:30–18:00 | price=19,000 pesos | content=A red bus.}}
==Go next==
* '''Cajón del Maipo''', some 75&nbsp;km away, day trip.
* '''[[Viña del Mar]]''' - by bus you get a full tour of the hills.
"""
SITEMAP = "".join(
    f"<loc>https://tours4tips.com/{p}/</loc>"
    for p in ("tours", "1000-santiago-free-tour", "private-tours", "free-tour-valparaiso")
)
PAGE = """<meta property="og:title" content="Tour Lado B: Free Walking Tour | Tours4Tips" />
<meta name="description" content="Por La Vega &amp; el Cementerio." />
<meta property="og:image" content="{image}" />
<h3 class="t4t-spec-subtitle">PRECIO</h3> <p class="t4t-spec-text">Paga-lo-que-quieras</p>
<h3 class="t4t-spec-subtitle">HORARIO</h3> <p class="t4t-spec-text">Comienza a las 10:00 hrs, termina alrededor de las 12:45</p>
<h3 class="t4t-spec-subtitle">PUNTO DE ENCUENTRO</h3>
<p class="t4t-spec-text"> Punto de inicio: Museo de Bellas Artes, en la calle José.<br><br> Punto de término: Cementerio. </p>
"""


@pytest.fixture
def web(monkeypatch):
    """Wikivoyage's guides, the operator's site and Nominatim, and what was asked of them."""
    asked = []

    class Answer:
        def __init__(self, text):
            self.text = text

    def read(url, *_):
        asked.append(url)
        return Answer(SITEMAP if "sitemap" in url else PAGE.replace("{image}", "https://tours4tips.com/a.webp"))

    def nominatim(what, params):
        asked.append(params.get("q"))
        museum = {"category": "tourism", "type": "museum", "name": "Museo", "lat": "-33.435", "lon": "-70.643",
                  "osm_type": "way", "osm_id": 1, "addresstype": "tourism"}  # fmt: skip
        return [museum] if params.get("q") == "Museo de Bellas Artes, Santiago" else []

    links = {"eswikivoyage": {"title": "Santiago de Chile"}, "enwikivoyage": {"title": "Santiago"}}
    monkeypatch.setattr(wiki, "entities", lambda ids, _: {id: {"sitelinks": links} for id in ids})
    monkeypatch.setattr(wiki, "wikitext", lambda lang, _: {"es": ES, "en": EN}[lang])
    monkeypatch.setattr(tours, "read", read)
    monkeypatch.setattr(places, "_read", nominatim)
    return asked


def test_tours_say_only_what_their_source_does(conn, web):
    found = tours.find(conn, TOWN, "es")
    by_name = {t["name"]: t for t in found["tours"]}
    # Not a museum with guided visits, a bar, nor a town in whose bus the hills are seen; nor another city's.
    assert list(by_name) == ["Tour Lado B", "Desvíos", "Hop on – Hop off", "Cajón del Maipo"] and not found["in_part"]
    walk = by_name["Tour Lado B"]
    assert (walk["hours"], walk["minutes"], walk["around"], walk["tips"]) == ("10:00–12:45", 165, True, True)
    assert (walk["meeting"], walk["address"]) == (
        "Museo de Bellas Artes, en la calle José", "Museo de Bellas Artes, Santiago"
    )  # fmt: skip
    assert (walk["lat"], walk["lon"], walk["summary"]) == (-33.435, -70.643, "Por La Vega & el Cementerio.")
    assert walk["website"] == "https://tours4tips.com/es/1000-santiago-free-tour/" and walk["image"]
    bus = by_name["Hop on – Hop off"]
    # Its link is dead.
    assert (bus["website"], bus["price"], bus["lang"], bus["tips"]) == ("", "19,000 pesos", "en", False)
    assert bus["url"] == "https://en.wikivoyage.org/wiki/Santiago#Get_around"
    assert by_name["Cajón del Maipo"]["day_trip"] and not bus["day_trip"]
    assert by_name["Desvíos"]["lat"] is None and by_name["Desvíos"]["address"] == ""
    assert by_name["Desvíos"]["website"] == "https://desvios.example/es"


def test_an_operators_page_that_changed_gives_no_made_up_details():
    page = '<meta property="og:title" content="Tour | X" /><meta property="og:image" content="javascript:x" />'
    tour = tours._page(page, "https://tours4tips.com/a/", "a", "en", "Santiago")
    assert [tour[k] for k in ("name", "hours", "minutes", "price", "meeting", "address", "image", "tips")] == [
        "Tour", "", 0, "", "", "", "", False
    ]  # fmt: skip
    assert tours._page("<html>", "u", "a", "en", "Santiago") is None


def test_cities_without_the_operator_dont_ask_it(conn, web):
    tours.find(conn, TOWN | {"lat": 42.88, "lon": -8.54}, "es")
    assert not [a for a in web if "tours4tips" in a]


def test_a_source_down_leaves_what_it_gave(conn, web, monkeypatch):
    before = tours.find(conn, TOWN, "es")["tours"]

    def refuse(*_):
        raise OnlineError("offline")

    monkeypatch.setattr(tours, "read", refuse)
    again = tours.find(conn, TOWN, "es", before)
    assert again == {"tours": before, "in_part": True}


def test_a_tour_is_saved_where_it_starts(conn, web, monkeypatch):
    monkeypatch.setattr(sights, "find", lambda *_: {"sights": [], "in_part": False})
    monkeypatch.setattr("trips.about.towns", lambda *_: [TOWN])
    service.add_trip(conn, name="T", destination="", start_date="2027-01-06", end_date="2027-01-10")
    client = TestClient(create_app(), headers={"X-Trips-Language": "es"})
    url = "/trips/t/sights?town=k"
    assert "read=true" in client.get(url).text
    view.prepare(conn, "t", "es")
    page = client.get(url).text
    assert 'data-show="tour"' in page or 'data-category="tour"' in page
    assert "≈ 2 h 45 min · 10:00–12:45 · Paga-lo-que-quieras" in page and "Con propina" in page
    assert "Parte en: Museo de Bellas Artes, en la calle José" in page and 'target="_blank"' in page
    walk, lost = "tour:1000-santiago-free-tour", "tour:desvios"
    for id in (walk, lost, walk):
        r = client.post(url, params={"town": "k", "sight": id})
        assert r.status_code == 200
    spots = sorted(service.get_trip(conn, "t")["spots"], key=lambda s: s["id"])
    assert [(s["name"], s["kind"], s["address"], s["lat"]) for s in spots] == [
        ("Tour Lado B", "tour", "Museo de Bellas Artes, Santiago", -33.435),
        ("Desvíos", "tour", "", None),
    ]
    assert spots[0]["notes"].endswith("https://tours4tips.com/es/1000-santiago-free-tour/")
    # The one that doesn't say where it starts isn't looked for by its name, on a day either.
    data = json.loads(re.search(r'id="map-data">(.*?)</script>', r.text, re.S)[1])
    assert [p["key"] for p in data["points"]] == ["spots/1"]
    service.plan_spot(conn, spots[1]["id"], "2027-01-07", trip_id="t")
    found = places.trip_map(conn, service.get_trip(conn, "t"), places.ask, 5)
    assert [p["key"] for p in found["points"]] == ["spots/1"] and not found["missing"]
    assert not [a for a in web if a and "Desv" in a]
