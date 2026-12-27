import pytest

from trips import db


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
