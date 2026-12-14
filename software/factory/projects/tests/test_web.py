import re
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


def set_host(db, name, host):
    """The host, as the assistant sets it (the page has no field for it)."""
    conn = store.connect(str(db))
    try:
        store.update(conn, name, {"host": host})
    finally:
        conn.close()


def test_the_table_shows_each_project_with_its_git_state(client, db, repo, tmp_path):
    (repo / "b.txt").write_text("new")
    client.post("/new", data={"name": "App", "path": str(repo), "description": "the app"})
    set_host(db, "App", "web1")
    client.post("/new", data={"name": "Plain", "path": str(tmp_path)})
    page = client.get("/").text
    assert "2 projects" in page
    assert ">main<" in page and "1 changed" in page and "first" in page and "just now" in page
    assert "web1" in page and "the app" in page
    assert "not a git repository" in page
    # Work on it asks lo9i's web app for a conversation handed to Claude Code in the folder.
    assert f'data-folder="{repo}"' in page and '"lo9i:hand-to-agent"' in page and 'command: "claude"' in page


def test_adding_checks_the_form_and_refreshes_the_page(client, db, repo, tmp_path):
    choose = client.get("/new").text
    assert 'onclick="pickRepo(this)"' in choose and 'hx-get="new/create"' in choose
    missing = client.post("/new", data={"name": "App", "path": str(tmp_path / "nope")})
    assert "no folder at" in missing.text and 'value="App"' in missing.text
    assert client.post("/new", data={"name": " ", "path": str(repo)}).text.count("needs a name") == 1
    added = client.post("/new", data={"name": "App", "path": str(repo)})
    assert added.headers["HX-Refresh"] == "true"
    assert projects(db)["App"]["remote"].endswith("origin.git")
    taken = client.post("/new", data={"name": "app", "path": str(repo)})
    assert "already a project named app" in taken.text and len(projects(db)) == 1


def test_editing_in_a_popup_leaves_the_host_as_it_is(client, db, repo, tmp_path):
    client.post("/new", data={"name": "App", "path": str(repo)})
    set_host(db, "App", "web1")
    page = client.get("/").text
    # A modal dialog: it opens when its panel fills; Esc and the backdrop close it, which empties it.
    assert '<dialog id="dialog" class="modal"' in page and '<div id="panel"></div></dialog>' in page
    assert "dialog.showModal()" in page and 'addEventListener("close"' in page and "e.target === dialog" in page
    assert 'hx-target="#panel"' in page
    form = client.get("/edit", params={"name": "app"}).text
    assert 'name="original" value="App"' in form and "Edit App" in form
    assert 'name="host"' not in form and "web1" not in form
    # Its folder shown whole, changed in place through lo9i's picker.
    assert f'name="path" value="{repo}"' in form and 'onclick="changeFolder(this)"' in form and "<tr" not in form
    saved_edit = client.post(
        "/edit", data={"original": "App", "name": "Shop", "path": str(repo), "description": "a shop"}
    )
    assert saved_edit.headers["HX-Refresh"] == "true"
    saved = projects(db)["Shop"]
    # The host stays as it was; an emptied remote is read from origin again.
    assert (saved["host"], saved["description"]) == ("web1", "a shop") and saved["remote"].endswith("origin.git")
    bad = client.post("/edit", data={"original": "Shop", "name": "Shop", "path": str(tmp_path / "gone")})
    assert "no folder at" in bad.text and 'name="original" value="Shop"' in bad.text
    gone = client.get("/edit", params={"name": "nope", "lang": "es"})
    assert gone.status_code == 404 and "ya no está en la lista" in gone.text


def labels(form: str) -> list[str]:
    """The form's labels in order, without their hints."""
    return [
        re.sub(r"<span.*", "", m).strip() for m in re.findall(r'class="field-label"[^>]*>(.*?)</(?:label|span)>', form)
    ]


def test_the_forms_have_a_label_per_field_in_order_in_both_languages(client, home, repo):
    client.post("/new", data={"name": "App", "path": str(repo)})
    pick = client.get("/new/pick", params={"path": str(repo), "lang": "es"}).text
    assert labels(pick) == ["Carpeta", "Nombre", "Remoto git", "Descripción"]
    assert "(opcional)" in pick and 'name="host"' not in pick
    assert ">Cambiar<" in pick and ">Cancelar<" in pick and ">Guardar<" in pick
    create = client.get("/new/create").text  # the cookie keeps Spanish
    assert labels(create) == ["Nombre", "Carpeta padre", "Descripción"] and ">Elegir<" in create
    assert ">Crear<" in create and 'name="host"' not in create
    assert "Agregar un proyecto" in client.get("/new").text
    edit = client.get("/edit", params={"name": "App", "lang": "en"}).text
    assert labels(edit) == ["Folder", "Name", "Git remote", "Description"]
    assert "(optional)" in edit and ">Change<" in edit and ">Save<" in edit
    # No English left on the Spanish page and its forms.
    for path in ("/?lang=es", "/new", "/new/create", f"/new/pick?path={repo}", "/edit?name=App"):
        text = client.get(path).text
        for english in ("Change", "Cancel", "Save", "Description", "Folder", "Name", "Choose", "optional", "Remove"):
            assert not re.search(rf">\s*\(?{english}\b", text), (path, english)


def test_removing_only_forgets_the_project(client, db, repo):
    client.post("/new", data={"name": "App", "path": str(repo)})
    assert "Its files stay" in client.get("/").text
    assert client.post("/remove", data={"name": "App"}).status_code == 200
    assert projects(db) == {} and (repo / "a.txt").exists()
    gone = client.post("/remove", data={"name": "App"})
    assert gone.status_code == 404 and "isn't in the list any more" in gone.text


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


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "projects").mkdir()
    return tmp_path.resolve()


def test_adding_an_existing_repo_picked_in_lo9is_folder_picker(client, db, home, repo):
    page = client.get("/").text
    # The page asks lo9i's web app, its frame, for a folder and takes back only its answer.
    assert '"lo9i:pick-folder"' in page and '"lo9i:folder-picked"' in page and "e.source !== window.parent" in page
    form = client.get("/new/pick", params={"path": str(repo)}).text
    assert 'value="app"' in form and "origin.git" in form and f'name="path" value="{repo}"' in form
    assert 'onclick="pickRepo(this)"' in form
    assert f'data-start="{repo.parent}"' in form
    added = client.post("/new", data={"name": "My app", "path": str(repo), "remote": "git@x:me/app.git"})
    assert added.headers["HX-Refresh"] == "true"
    assert projects(db)["My app"]["remote"] == "git@x:me/app.git"


def test_a_picked_folder_must_be_a_git_repo(client, home):
    not_repo = client.get("/new/pick", params={"path": str(home / "projects")})
    assert not_repo.status_code == 400 and "isn't a git repository" in not_repo.text
    missing = client.get("/new/pick", params={"path": str(home / "missing")})
    assert missing.status_code == 400 and "no folder at" in missing.text
    assert client.get("/browse").status_code == 404 and client.get("/new/existing").status_code == 404


def test_creating_a_new_project(client, db, home):
    form = client.get("/new/create").text
    assert f'name="parent" value="{home / "projects"}"' in form and "No remote" in form
    assert 'onclick="changeFolder(this)"' in form and ">~/projects<" in form
    created = client.post(
        "/new/create", data={"name": "shop", "parent": str(home / "projects"), "description": "a shop"}
    )
    assert created.headers["HX-Refresh"] == "true"
    saved = projects(db)["shop"]
    assert saved["path"] == str(home / "projects" / "shop") and saved["remote"] is None
    assert (saved["host"], saved["description"]) == (None, "a shop")
    assert (home / "projects" / "shop" / ".git").is_dir()
    (home / "projects" / "taken").mkdir()
    exists = client.post("/new/create", data={"name": "taken", "parent": str(home / "projects")})
    assert "already exists" in exists.text and 'value="taken"' in exists.text and 'class="error"' in exists.text
    named = client.post("/new/create?lang=es", data={"name": "shop", "parent": str(home)})
    assert "Ya hay un proyecto llamado shop" in named.text and not (home / "shop").exists()
    assert "sin / y sin empezar" in client.post("/new/create", data={"name": "a/b", "parent": str(home)}).text
