"""What's told about the places of a trip, and what to visit in its towns. No network."""

import json
import re

import pytest
from fastapi.testclient import TestClient

from trips import about, places, service, sights, view, wiki
from trips.online import OnlineError
from trips.web.app import create_app
from trips.words import Words

CITY = {
    "category": "boundary", "type": "administrative", "addresstype": "city", "osm_type": "relation", "osm_id": 7,
    "name": "Viña del Mar", "lat": "-33.0244", "lon": "-71.5517",
    "extratags": {"wikidata": "Q1", "opening_hours": "Mo-Fr 09:00-18:00; PH off", "website": "javascript:alert(1)"},
}  # fmt: skip
GUIDE = """== Llegar ==
* '''No''' - es un bus
== Ver ==
Cerca está el [[w:Cerro Castillo (Viña)|cerro]] y [[w:Valparaíso]].
* {{listado | nombre = Quinta [[w:Vergara|Vergara]] | wikidata = Q2 | descripción = Un ''parque'' {{nota|x|y}} <ref>z</ref>}}
* {{listado | nombre = Museo Fonck | dirección = 4 Norte 784 | lat = -33.02 | long = -71.55 }}
* '''Reloj de Flores''' - el símbolo de la ciudad
=== Playas ===
* '''Reñaca'''
== Comer ==
* '''Tampoco'''
"""


@pytest.fixture
def web(monkeypatch):
    """Wikimedia, OpenStreetMap and what was asked of them."""
    asked = []

    def nominatim(what, params):
        asked.append(params.get("q") or params["osm_ids"])
        return [CITY] if "viña del mar, chile" == str(params.get("q")).lower() else []

    def get(url, params=None):
        params = params or {}
        asked.append(url)
        if "summary" in url:
            return {"type": "standard", "extract": "Es una ciudad."}
        if params["action"] == "wbgetentities":
            entity = {"descriptions": {"es": {"value": "algo"}}, "sitelinks": {"eswiki": {"title": "X"}}}
            entity["sitelinks"]["eswikivoyage"] = {"title": "Viña del Mar"}
            at = {"mainsnak": {"datavalue": {"value": {"latitude": -33.03, "longitude": -71.54}}}}
            found = {id: entity | {"claims": {"P625": [at]}} for id in params["ids"].split("|")}
            if "Q5" in found:
                del found["Q5"]["claims"]
            if "Q3" in found:
                found["Q3"] = entity | {"sitelinks": {"eswiki": {"title": "X"}}}
            return {"entities": found}
        if params["action"] == "parse":
            return {"parse": {"wikitext": GUIDE}}
        if "extracts" in params["prop"]:
            image = {"thumbnail": {"source": "https://thumb/x.jpg"}, "pageimage": "x.jpg"}
            return {"query": {"pages": [{"title": "X", "extract": "Es un\u200b parque grande."} | image]}}
        ids = {"Cerro Castillo (Viña)": "Q3", "Valparaíso": "Q4"}
        at = [{"lat": -33.02, "lon": -71.56}]
        pages = [
            {"title": t, "pageprops": {"wikibase_item": ids[t]}, "coordinates": at} for t in params["titles"].split("|")
        ]
        return {"query": {"pages": pages}}

    class Attractions:
        def json(self):
            tags = {"name": "Museo Fonck", "tourism": "museum", "opening_hours": "Tu-Su 10:00-18:00", "fee": "no"}
            # Its tag is of who's buried there, who is nowhere.
            person = {"name": "Mausoleo", "tourism": "attraction", "wikidata": "Q5"}
            far = {"name": "Lejos", "tourism": "museum"}
            return {"elements": [
                {"type": "node", "id": 9, "lat": -33.0201, "lon": -71.5501, "tags": tags},
                {"type": "node", "id": 11, "lat": -33.021, "lon": -71.551, "tags": person},
                {"type": "way", "id": 10, "center": {"lat": -30, "lon": -71}, "tags": far},
            ]}  # fmt: skip

    monkeypatch.setattr(places, "_read", nominatim)
    monkeypatch.setattr(wiki, "get", get)
    monkeypatch.setattr(sights, "read", lambda *_: Attractions())
    return asked


@pytest.fixture
def trip(conn, web):
    service.add_trip(conn, name="T", start_date="2027-01-06", end_date="2027-01-10")
    service.add_part(
        conn, "itinerary", "t", title="Día", date="2027-01-07", time=None, place="Viña del Mar, Chile", notes=""
    )
    places.trip_map(conn, service.get_trip(conn, "t"), places.ask, 5)
    return service.get_trip(conn, "t")


def test_a_place_is_told_about_once_in_the_pages_language(conn, trip, web):
    points = places.trip_map(conn, trip)["points"]
    assert about.of(conn, points[0], "es") is None
    assert about.update(conn, points, "es")
    told = about.of(conn, points[0], "es")
    assert (told["summary"], told["description"], told["source"]) == ("Es una ciudad.", "algo", "Wikipedia")
    assert told["town"] and told["website"] == "" and told["url"] == "https://es.wikipedia.org/wiki/X"
    n = len(web)
    assert not about.update(conn, points, "es") and len(web) == n
    # What the map found it with is enough: OpenStreetMap isn't asked again.
    assert web.count("Viña del Mar, Chile") == 1


def test_opening_hours_in_words():
    assert Words("es").hours("Mo-Fr 09:00-18:00; PH off") == "lun-vie 09:00-18:00 · feriados cerrado"
    assert Words("en").hours("24/7") == "Always open"


def test_a_place_that_names_its_city_isnt_looked_for_in_the_destination_first(conn, web):
    service.add_trip(conn, name="S", destination="Santiago")
    service.add_part(
        conn, "itinerary", "s", title="Día", date="2027-01-07", time=None, place="Viña del Mar, Chile", notes=""
    )
    places.trip_map(conn, service.get_trip(conn, "s"), places.ask, 9)
    assert web == ["Santiago", "Viña del Mar, Chile"]


def test_what_a_guide_lists_and_what_the_map_has_once_each(conn, trip):
    about.update(conn, places.trip_map(conn, trip)["points"], "es")
    town = about.towns(conn, places.trip_map(conn, trip)["points"])[0]
    assert sights.of(conn, trip, town, "es") is None
    sights.update(conn, town, "es")
    found = {s["name"]: s for s in sights.of(conn, trip, town, "es")}
    assert list(found) == ["Quinta Vergara", "Museo Fonck", "Reloj de Flores", "Reñaca", "Cerro Castillo"]
    vergara, fonck = found["Quinta Vergara"], found["Museo Fonck"]
    # Wikipedia's words and picture, over the guide's few.
    assert (vergara["lat"], vergara["summary"], vergara["lang"]) == (-33.03, "Es un parque grande.", "es")
    assert (vergara["image"], vergara["photo"]) == (
        "https://thumb/x.jpg",
        "https://commons.wikimedia.org/wiki/File:x.jpg",
    )
    assert (vergara["category"], fonck["category"], found["Cerro Castillo"]["category"]) == ("park", "museum", "park")
    assert (fonck["hours"], fonck["free"], fonck["image"]) == ("Tu-Su 10:00-18:00", True, "")
    assert found["Reloj de Flores"]["summary"] == "el símbolo de la ciudad"
    assert found["Museo Fonck"]["osm"] == "N9" and found["Museo Fonck"]["address"] == "4 Norte 784, Viña del Mar"


def test_how_far_each_is_from_the_hotel_or_the_centre(conn, trip):
    points = places.trip_map(conn, trip)["points"]
    about.update(conn, points, "es")
    town = about.towns(conn, points)[0]
    sights.update(conn, town, "es")
    fonck = next(s for s in sights.of(conn, trip, town, "es", points) if s["osm"] == "N9")
    assert not fonck["from_hotel"] and fonck["km"] == pytest.approx(0.5, abs=0.1)
    hotel = {"kind": "hotel", "lat": -33.0201, "lon": -71.5601}
    away = {"kind": "hotel", "lat": -33.44, "lon": -70.65}
    fonck = next(s for s in sights.of(conn, trip, town, "es", [*points, away, hotel]) if s["osm"] == "N9")
    assert fonck["from_hotel"] and fonck["km"] == pytest.approx(0.93, abs=0.05)
    assert (Words("es").distance(1.24), Words("en").distance(0.93), Words("es").distance(0.02)) == (
        "1,2 km", "950 m", "50 m",
    )  # fmt: skip


@pytest.mark.parametrize(
    ("name", "tagged", "summary", "category"),
    [("Santuario X", "museum", "", "church"), ("La Chascona", "museum", "", "museum"), ("Plaza de Armas", "", "", "square"),
     ("Ascensor", "", "El ascensor es uno de los que hay en el barrio y la plaza", "other"),
     ("Plaza Sucre", "park", "", "square"), ("Palacio de Cerro Castillo", "", "", "building"),
     ("Santa Lucía", "", "Santa Lucía es un cerro del centro", "park")],
)  # fmt: skip
def test_what_kind_of_sight_it_is(name, tagged, summary, category):
    assert sights._category({"name": name, "category": tagged, "summary": summary, "description": ""}) == category


def test_the_guide_is_there_before_its_opened(conn, trip):
    client = TestClient(create_app(), headers={"X-Trips-Language": "es"})
    view.update(conn, "t", lang="es")
    assert client.post("/trips/t/prepare").status_code == 204
    page = client.get("/trips/t/sights?town=itinerary/1").text
    assert "read=true" not in page and 'loading="lazy"' in page and "Es un parque grande." in page
    assert "del centro" in page and "mar-dom 10:00-18:00 · Gratis" in page and 'data-show="museum"' in page


def test_one_source_down_is_only_in_part(conn, trip, monkeypatch):
    town = {"key": "k", "id": "Q1", "name": "Viña del Mar", "wikidata": "Q1", "lat": -33.02, "lon": -71.55}

    def refuse(*_):
        raise OnlineError("offline")

    monkeypatch.setattr(sights, "read", refuse)
    assert sights.find(town, "es")["in_part"] and sights.find(town, "es")["sights"]
    monkeypatch.setattr(wiki, "get", refuse)
    with pytest.raises(OnlineError):
        sights.find(town, "es")


def test_a_click_saves_one_where_it_is_and_it_shows_on_the_map(conn, trip):
    client = TestClient(create_app(), headers={"X-Trips-Language": "es"})
    view.update(conn, "t", lang="es")
    page = client.get("/trips/t").text
    assert "sights?town=itinerary/1" in page and "Es una ciudad." in page
    assert "Es una ciudad." in client.get("/trips/t/about?key=itinerary/1").text
    url = "/trips/t/sights?town=itinerary/1"
    assert "read=true" in client.get(url).text
    assert "Quinta Vergara" in client.get(url + "&read=true").text
    for _ in range(2):
        r = client.post(url + "&sight=Q2")
    # The popup stays open, for more, and a second click saves nothing.
    assert "HX-Trigger" not in r.headers and len(service.get_trip(conn, "t")["spots"]) == 1
    points = json.loads(re.search(r'id="map-data">(.*?)</script>', r.text, re.S)[1])["points"]
    pin = next(p for p in points if p["key"] == "spots/1")
    assert (pin["title"], pin["lat"], pin["lon"]) == ("Quinta Vergara", -33.03, -71.54)
    assert " disabled" in client.get(url).text
    assert client.post(url + "&sight=nope").status_code == 404
    assert client.get("/trips/t/sights?town=spots/9").status_code == 404
