import threading
import time

import pytest

from trips import places, service, suggestions


def feature(name, lat, lon, **more):
    return {"properties": {"name": name, "country": "Chile"} | more, "geometry": {"coordinates": [lon, lat]}}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    suggestions._kept.clear()
    monkeypatch.setattr(suggestions, "INTERVAL", 0)


@pytest.fixture
def trip(conn):
    service.add_trip(conn, name="T", destination="Santiago")
    found = [{"category": "boundary", "lat": "-33.44", "lon": "-70.65"}]
    places.trip_map(conn, service.get_trip(conn, "t"), lambda text: found, 5)
    return service.get_trip(conn, "t")


def test_places_near_the_destination_once_each_and_kept(conn, trip):
    asked = []

    def search(params):
        asked.append(params)
        return [
            feature("Las Condes", -33.41, -70.57, city="Santiago", state="Santiago", osm_type="R", osm_id=1),
            feature("Las Condes", -33.411, -70.571, osm_value="bus_stop"),
            feature("Las Condes", 40.0, -3.0),
            feature(None, -33.4, -70.5, street="Apoquindo", housenumber="3400"),
        ]

    found = suggestions.near(conn, trip, " Las  cond", search)
    assert found == [
        {"name": "Las Condes", "address": "Santiago, Chile", "lat": -33.41, "lon": -70.57, "osm": "R1"},
        {"name": "Apoquindo 3400", "address": "Chile", "lat": -33.4, "lon": -70.5, "osm": ""},
    ]
    assert (asked[0]["lat"], asked[0]["lon"]) == (-33.44, -70.65) and "bbox" in asked[0]
    assert suggestions.near(conn, trip, "las cond", search) == found and len(asked) == 1
    assert suggestions.near(conn, trip, "la", search) == [] and len(asked) == 1


def test_only_the_last_text_typed_is_asked_for_and_not_too_soon(conn, trip, path, monkeypatch):
    from trips import db

    monkeypatch.setattr(suggestions, "INTERVAL", 0.3)
    asked = []

    def search(params):
        asked.append((params["q"], time.monotonic()))
        return []

    def typed(text):
        own = db.connect()
        suggestions.near(own, trip, text, search)
        own.close()

    typed("cost")
    threads = [threading.Thread(target=typed, args=(text,)) for text in ("costa", "costan", "costane")]
    for thread in threads:
        thread.start()
        time.sleep(0.03)
    for thread in threads:
        thread.join()
    assert [text for text, _ in asked] == ["cost", "costane"] and asked[1][1] - asked[0][1] >= 0.3
