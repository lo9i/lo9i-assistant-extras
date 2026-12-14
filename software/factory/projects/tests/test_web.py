from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from lo9i_projects import store
from lo9i_projects.web.app import LANG_COOKIE, create_app, home_relative
from lo9i_projects.web.texts import Words


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "projects.db"
    monkeypatch.setenv("PROJECTS_DB", str(path))
    return path


@pytest.fixture
def client(db):
    return TestClient(create_app())


def projects(db):
    conn = store.connect(str(db))
    try:
        return {p["name"]: p for p in store.list_all(conn)}
    finally:
        conn.close()


def test_the_table_shows_each_project_with_its_git_state(client, repo, tmp_path):
    (repo / "b.txt").write_text("new")
    client.post("/new", data={"name": "App", "path": str(repo), "host": "web1", "description": "the app"})
    client.post("/new", data={"name": "Plain", "path": str(tmp_path)})
    page = client.get("/").text
    assert "2 projects" in page
    assert ">main<" in page and "1 changed" in page and "first" in page and "just now" in page
    assert "web1" in page and "the app" in page
    assert "not a git repository" in page
    # Work on it asks lo9i's web app for a conversation handed to Claude Code in the folder.
    assert f'data-folder="{repo}"' in page and '"lo9i:hand-to-agent"' in page and 'command: "claude"' in page


def test_adding_checks_the_form_and_refreshes_the_page(client, db, repo, tmp_path):
    assert 'name="path"' in client.get("/new").text
    missing = client.post("/new", data={"name": "App", "path": str(tmp_path / "nope")})
    assert "no folder at" in missing.text and 'value="App"' in missing.text
    assert client.post("/new", data={"name": " ", "path": str(repo)}).text.count("needs a name") == 1
    added = client.post("/new", data={"name": "App", "path": str(repo)})
    assert added.headers["HX-Refresh"] == "true"
    assert projects(db)["App"]["remote"].endswith("origin.git")
    taken = client.post("/new", data={"name": "app", "path": str(repo)})
    assert "already a project named app" in taken.text and len(projects(db)) == 1


def test_editing_a_row_in_place(client, db, repo, tmp_path):
    client.post("/new", data={"name": "App", "path": str(repo), "host": "web1"})
    form = client.get("/edit", params={"name": "app"}).text
    assert 'name="original" value="App"' in form and 'value="web1"' in form
    row = client.post("/edit", data={"original": "App", "name": "Shop", "path": str(repo), "description": "a shop"})
    assert "Shop" in row.text and "<form" not in row.text
    saved = projects(db)["Shop"]
    # Emptied, the host is cleared and the remote read from origin again.
    assert (saved["host"], saved["description"]) == (None, "a shop") and saved["remote"].endswith("origin.git")
    bad = client.post("/edit", data={"original": "Shop", "name": "Shop", "path": str(tmp_path / "gone")})
    assert "no folder at" in bad.text and 'name="original" value="Shop"' in bad.text
    assert "Shop" in client.get("/row", params={"name": "Shop"}).text


def test_removing_only_forgets_the_project(client, db, repo):
    client.post("/new", data={"name": "App", "path": str(repo)})
    assert "Its files stay" in client.get("/").text
    assert client.post("/remove", data={"name": "App"}).status_code == 200
    assert projects(db) == {} and (repo / "a.txt").exists()
    gone = client.post("/remove", data={"name": "App"})
    assert gone.status_code == 404 and "no project named" in gone.text


def test_the_page_speaks_the_apps_language_and_keeps_it(client, repo):
    client.post("/new", data={"name": "App", "path": str(repo)})
    first = client.get("/?lang=es")
    assert "Proyectos" in first.text and "Trabajar en él" in first.text and '<html lang="es">' in first.text
    assert first.cookies[LANG_COOKIE] == "es"
    assert "Proyectos" in client.get("/").text
    assert "Projects" in client.get("/?lang=en").text
    assert "Ya hay un proyecto" in client.post("/new?lang=es", data={"name": "App", "path": str(repo)}).text


def test_served_under_lo9i(client, repo):
    page = client.get("/", headers={"X-Forwarded-Prefix": "/projects"}).text
    assert '<base href="/projects/">' in page and "static/app.css?v=" in page
    assert client.get("/static/theme.js", headers={"X-Forwarded-Prefix": "/projects"}).status_code == 200
    assert '<base href="/">' in client.get("/", headers={"X-Forwarded-Prefix": "/../x"}).text


def test_how_long_ago_and_home_folders(monkeypatch, tmp_path):
    now = datetime(2026, 12, 14, 12, tzinfo=UTC)
    en, es = Words("en"), Words("es")
    assert en.ago("2026-12-14T11:30:00+00:00", now) == "30 min ago"
    assert en.ago("2026-12-13T11:00:00+00:00", now) == "yesterday"
    assert es.ago("2026-12-04T12:00:00+00:00", now) == "hace 10 días"
    assert en.ago("2026-06-14T12:00:00+00:00", now) == "6 months ago"
    assert Words("fr")("title") == "Projects"
    monkeypatch.setenv("HOME", str(tmp_path))
    assert home_relative(str(tmp_path / "app")) == "~/app"
    assert home_relative("/srv/app") == "/srv/app"
