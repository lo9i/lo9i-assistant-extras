import pytest

from trips import db, pdf_map, photos, places, rates, sights, suggestions, tours, wiki
from trips.online import OnlineError


@pytest.fixture(autouse=True)
def alone(monkeypatch):
    """No test reads outside: what it needs from there, it says."""

    def refuse(*_, **__):
        raise OnlineError("offline")

    for module, name in (
        (wiki, "read"),
        (sights, "read"),
        (tours, "read"),
        (photos, "read"),
        (pdf_map, "read"),
        (places, "_read"),
        (rates, "read"),
        (suggestions, "read"),
    ):
        monkeypatch.setattr(module, name, refuse)


@pytest.fixture
def path(tmp_path, monkeypatch):
    """The database the server and the page open."""
    path = tmp_path / "trips.db"
    monkeypatch.setenv("TRIPS_DB", str(path))
    return path


@pytest.fixture
def conn(path):
    conn = db.connect()
    yield conn
    conn.close()
