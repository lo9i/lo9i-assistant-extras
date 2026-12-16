import re
from datetime import UTC, datetime

import pytest
from conftest import run
from fastapi.testclient import TestClient

from lo9i_projects import store, tickets
from lo9i_projects.web.app import LANG_COOKIE, breakable, create_app, home_relative, jira_site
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
    assert "the app" in page and "not a git repository" in page
    # Billing's table and details, with no host anywhere and no buttons in the rows.
    assert 'class="screen"' in page and 'class="table-card card"' in page and 'class="data-table"' in page
    assert 'class="details card" id="detail"' in page
    headers = re.findall(r"<th[^>]*>(.*?)</th>", page)
    assert headers == ["Name", "Folder", "Branch", "Changes", "Last commit"]
    assert "web1" not in page and not re.search(r"\bhost\b", page, re.I)
    rows = re.findall(r"<tr class=.*?</tr>", page, re.S)
    assert len(rows) == 2 and all("Work on it" not in r and "Edit" not in r for r in rows)
    # Work on it asks lo9i's web app for a conversation handed to Claude Code in the folder, from the details; a double
    # click on the row opens the project's page, as Details does.
    assert f'data-folder="{repo}"' in page and '"lo9i:hand-to-agent"' in page and 'command: "claude"' in page
    assert 'ondblclick="openProject(this)"' in rows[0] and 'onclick="pick(this)"' in rows[0]


def test_adding_checks_the_form_and_refreshes_the_page(client, db, repo, tmp_path):
    choose = client.get("/new").text
    assert 'onclick="pickRepo(this)"' in choose and 'hx-get="new/create"' in choose
    missing = client.post("/new", data={"name": "App", "path": str(tmp_path / "nope")})
    assert "no folder at" in missing.text and 'value="App"' in missing.text
    assert client.post("/new", data={"name": " ", "path": str(repo)}).text.count("needs a name") == 1
    added = client.post("/new", data={"name": "App", "path": str(repo)})
    assert added.headers["HX-Redirect"] == "/?p=App"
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
    assert saved_edit.headers["HX-Redirect"] == "/?p=Shop"
    saved = projects(db)["Shop"]
    # The host stays as it was; an emptied remote is read from origin again.
    assert (saved["host"], saved["description"]) == ("web1", "a shop") and saved["remote"].endswith("origin.git")
    bad = client.post("/edit", data={"original": "Shop", "name": "Shop", "path": str(tmp_path / "gone")})
    assert "no folder at" in bad.text and 'name="original" value="Shop"' in bad.text
    gone = client.get("/edit", params={"name": "nope", "lang": "es"})
    assert gone.status_code == 404 and "ya no está en la lista" in gone.text


def labels(form: str) -> list[str]:
    """The form's labels in order, without their hints."""
    return re.findall(r"<label[^>]*><span>(.*?)</span>", form)


def test_the_forms_have_a_label_per_field_in_order_in_both_languages(client, home, repo):
    client.post("/new", data={"name": "App", "path": str(repo)})
    pick = client.get("/new/pick", params={"path": str(repo), "lang": "es"}).text
    assert labels(pick) == ["Carpeta", "Nombre", "Remoto git", "Descripción", "Repo de GitHub", "Proyecto de Jira"]
    assert "(opcional)" in pick and 'name="host"' not in pick
    assert ">Cambiar<" in pick and ">Cancelar<" in pick and ">Guardar<" in pick
    create = client.get("/new/create").text  # the cookie keeps Spanish
    assert labels(create) == ["Nombre", "Carpeta padre", "Descripción", "Repo de GitHub", "Proyecto de Jira"]
    assert ">Elegir<" in create
    assert ">Crear<" in create and 'name="host"' not in create
    assert "Agregar un proyecto" in client.get("/new").text
    edit = client.get("/edit", params={"name": "App", "lang": "en"}).text
    assert labels(edit) == ["Folder", "Name", "Git remote", "Description", "GitHub repo", "Jira project"]
    assert "(optional)" in edit and ">Change<" in edit and ">Save<" in edit
    # No English left on the Spanish page and its forms.
    for path in ("/?lang=es", "/new", "/new/create", f"/new/pick?path={repo}", "/edit?name=App"):
        text = client.get(path).text
        for english in ("Change", "Cancel", "Save", "Description", "Folder", "Name", "Choose", "optional", "Remove"):
            assert not re.search(rf">\s*\(?{english}\b", text), (path, english)


def test_removing_only_forgets_the_project(client, db, repo):
    client.post("/new", data={"name": "App", "path": str(repo)})
    page = client.get("/").text
    # Asked in the details first: Remove shows the question and its own Remove, hidden until then.
    assert (
        "Its files stay" in page
        and 'onclick="askRemove(this, true)"' in page
        and '<div class="confirm" hidden>' in page
    )
    removed = client.post("/remove", data={"name": "App"})
    assert removed.headers["HX-Redirect"] == "/"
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
    assert added.headers["HX-Redirect"] == "/?p=My%20app"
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
    assert created.headers["HX-Redirect"] == "/?p=shop"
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


def test_a_click_shows_the_picked_projects_details(client, db, repo, tmp_path):
    (repo / "b.txt").write_text("new")
    client.post("/new", data={"name": "App", "path": str(repo), "description": "the app"})
    client.post("/new", data={"name": "Zed", "path": str(tmp_path)})
    set_host(db, "App", "web1")
    page = client.get("/").text
    # The first is picked until another is: its row marked, its details to the right.
    assert re.search(r'<tr class="selected"[^>]*hx-get="project"[^>]*"name": "App"', page)
    assert 'hx-target="#detail"' in page and 'hx-push-url="?p=App"' in page
    detail = client.get("/project", params={"name": "app"}).text
    assert detail.startswith('\n<section class="details card" id="detail">') or 'id="detail"' in detail
    assert '<h2 class="text-heading">App</h2>' in detail and "the app" in detail and "origin.git" in detail
    assert ">main</span>" in detail and "1 uncommitted change" in detail and "first" in detail
    assert 'onclick="openProject(this)">Details</button>' in detail and 'data-name="App"' in detail
    assert "Work on it" in detail and 'hx-get="edit"' in detail and "Remove" in detail and "web1" not in detail
    # Read again with ?p=, that one is picked; a name that's gone picks the first.
    zed = client.get("/?p=zed").text
    assert re.search(r'<tr class="selected"[^>]*"name": "Zed"', zed) and '<h2 class="text-heading">Zed</h2>' in zed
    assert "not a git repository" in zed
    assert '<h2 class="text-heading">App</h2>' in client.get("/?p=gone").text
    es = client.get("/project", params={"name": "App", "lang": "es"}).text
    assert "1 cambio sin commit" in es and "Trabajar en él" in es and "Último commit" in es
    assert client.get("/project", params={"name": "nope"}).status_code == 404


def test_with_no_projects_the_details_say_how_to_add_one(client):
    page = client.get("/?lang=es").text
    assert "Todavía no hay proyectos" in page and 'id="detail"' in page and "<tr class=" not in page


def test_laid_out_as_lo9is_devices_page(client, db, repo):
    client.post("/new", data={"name": "App", "path": str(repo), "description": "the app"})
    page = client.get("/?lang=es").text
    # The page's title with its action on the right, above the cards; not in the table's card.
    head = re.search(r'<header class="page-head">(.*?)</header>', page, re.S).group(1)
    assert "<h1>Proyectos</h1>" in head and 'hx-get="new"' in head and "+ Agregar" in head
    card = re.search(r'<section class="table-card card">(.*?)</section>', page, re.S).group(1)
    assert 'hx-get="new"' not in card
    assert (
        '<h2 class="text-heading">Tus proyectos</h2>' in card
        and "Doble clic en uno para ver sus detalles y tickets." in card
    )
    assert re.search(r'<span class="pill"[^>]*>1</span>', card)
    assert "Your projects" in client.get("/?lang=en").text


def test_long_values_go_under_their_label_and_break_only_after_a_slash(client, db, repo):
    client.post("/new", data={"name": "App", "path": str(repo)})
    detail = client.get("/project", params={"name": "App"}).text
    folder = re.search(r'<dd class="long mono">(.*?)</dd>', detail).group(1)
    pieces = re.findall(r'<span class="seg">(.*?)</span>', folder)
    assert "".join(pieces) == str(repo) and all(p.endswith("/") for p in pieces[:-1])
    assert '<dt class="micro-label long">Folder</dt>' in detail and '<dt class="micro-label">Branch</dt>' in detail
    seg = '<span class="seg">{}</span>'
    assert breakable("git@github.com:me/my-app.git") == "".join(
        seg.format(p) for p in ("git@github.com:", "me/", "my-app.git")
    )
    assert breakable("<b>/x") == seg.format("&lt;b&gt;/") + seg.format("x")


def test_a_picked_folder_with_a_github_remote_fills_its_repository(client, db, home, repo):
    run(repo, "remote", "set-url", "origin", "https://github.com/octo/app.git")
    form = client.get("/new/pick", params={"path": str(repo)}).text
    assert 'name="github_repo" value="octo/app"' in form and 'name="jira_project" value=""' in form
    added = client.post(
        "/new", data={"name": "App", "path": str(repo), "github_repo": "me/fork", "jira_project": "back"}
    )
    assert added.headers["HX-Redirect"] == "/?p=App"
    assert (projects(db)["App"]["github_repo"], projects(db)["App"]["jira_project"]) == ("me/fork", "BACK")
    # Emptied when editing, it's read from the remote again.
    client.post("/edit", data={"original": "App", "name": "App", "path": str(repo), "jira_project": "BACK"})
    assert (projects(db)["App"]["github_repo"], projects(db)["App"]["jira_project"]) == ("octo/app", "BACK")
    edit = client.get("/edit", params={"name": "App"}).text
    assert 'name="github_repo" value="octo/app"' in edit and 'name="jira_project" value="BACK"' in edit


def test_links_that_arent_ones_are_said_in_the_form(client, db, repo, home):
    bad = client.post("/new?lang=es", data={"name": "App", "path": str(repo), "github_repo": "nope"})
    assert "no es un repositorio de GitHub" in bad.text and 'value="nope"' in bad.text and projects(db) == {}
    bad = client.post(
        "/new/create?lang=en", data={"name": "x", "parent": str(home / "projects"), "jira_project": "B-1"}
    )
    assert "a Jira project key, such as BACK" in bad.text and not (home / "projects" / "x").exists()
    assert "or a link to the project" in bad.text
    created = client.post("/new/create", data={"name": "x", "parent": str(home / "projects"), "jira_project": "web"})
    assert created.headers["HX-Redirect"] == "/?p=x" and projects(db)["x"]["jira_project"] == "WEB"
    link = "https://x.atlassian.net/jira/software/projects/DA/boards/2542"
    edit = {"original": "x", "name": "x", "path": str(home / "projects" / "x"), "jira_project": link}
    client.post("/edit", data=edit)
    assert projects(db)["x"]["jira_project"] == "DA"


def test_the_details_link_to_the_trackers_in_a_new_tab(client, db, repo, tmp_path, monkeypatch):
    client.post("/new", data={"name": "App", "path": str(repo), "github_repo": "octo/app", "jira_project": "BACK"})
    monkeypatch.delenv("JIRA_SITE", raising=False)
    detail = client.get("/project", params={"name": "App"}).text
    assert re.search(r'<a [^>]*href="https://github.com/octo/app/issues" target="_blank"', detail)
    # Without the Jira site, the key alone, not linked.
    assert re.search(r'<span class="mono"[^>]*>BACK</span>', detail) and "atlassian" not in detail
    monkeypatch.setenv("JIRA_SITE", "acme.atlassian.net/jira/your-work")
    detail = client.get("/project", params={"name": "App"}).text
    assert re.search(r'<a [^>]*href="https://acme.atlassian.net/browse/BACK" target="_blank"', detail)
    assert "red" not in re.findall(r'class="([^"]*)"', detail)
    # Not linked, neither shows.
    client.post("/new", data={"name": "Plain", "path": str(tmp_path)})
    plain = client.get("/project", params={"name": "Plain"}).text
    assert "github.com" not in plain and "atlassian" not in plain


def test_the_jira_site_is_read_as_the_jira_plugin_reads_it():
    assert jira_site("acme.atlassian.net") == "https://acme.atlassian.net"
    assert jira_site("https://acme.atlassian.net/browse/X-1") == "https://acme.atlassian.net"
    assert jira_site("") is None and jira_site("nonsense") is None and jira_site("ftp://a.b") is None


def _linked(client, repo, github="me/app", jira="APP"):
    client.post("/new", data={"name": "App", "path": str(repo), "github_repo": github, "jira_project": jira})


def test_details_opens_the_picked_projects_page(client, repo):
    _linked(client, repo)
    page = client.get("/").text
    assert 'onclick="openDetails()"' in page and 'data-name="App"' in page
    details = client.get("/details", params={"p": "App"}).text
    # Its name with the way back and Work on it, then the tickets (loading) and its details card without its actions.
    assert "<h1>App</h1>" in details and 'href="./?p=App"' in details and 'onclick="workOn(this)"' in details
    assert 'id="tickets"' in details and 'hx-trigger="load"' in details and "Reading GitHub" in details
    assert 'class="details card" id="detail"' in details and "askRemove(this" not in details
    assert 'role="tablist"' in details and ">GitHub</button>" in details and ">Jira</button>" in details
    # The user's own tickets first, with Mine | All beside the trackers.
    assert '"scope": "mine", "tracker": "github"}\' hx-include="#tickets-q" hx-trigger="load"' in details
    picked = r'aria-selected="true" class="active"\s+hx-get="details/tickets" hx-vals=\'[^\']*"scope": "mine", "tracker'
    assert re.search(picked, details)
    assert ">Mine</button>" in details and ">All</button>" in details


def test_mine_or_all_tickets_and_mines_empty_state(client, repo, monkeypatch):
    _linked(client, repo)
    asked = []

    def found(project, tracker, mine, text):
        asked.append((tracker, mine))
        return []

    monkeypatch.setattr(tickets, "open_tickets", found)
    mine = client.get("/details/tickets", params={"p": "App", "tracker": "jira"}).text
    assert "No open tickets assigned to you on Jira." in mine
    # The tracker switch keeps the scope; the scope switch keeps the tracker.
    assert '"scope": "mine", "tracker": "github"' in mine and '"scope": "all", "tracker": "jira"' in mine
    every = client.get("/details/tickets", params={"p": "App", "tracker": "jira", "scope": "all"}).text
    assert "No open tickets on Jira." in every and '"scope": "all", "tracker": "github"' in every
    es = client.get("/details/tickets", params={"p": "App", "scope": "mine", "lang": "es"}).text
    assert ">Míos</button>" in es and ">Todos</button>" in es
    assert "No tienes tickets abiertos asignados en GitHub" in es
    assert asked == [("jira", True), ("jira", False), ("github", True)]


def test_the_tickets_search_asks_the_tracker_and_the_address_keeps_it(client, repo, monkeypatch):
    _linked(client, repo)
    asked = []

    def found(project, tracker, mine, text):
        asked.append((tracker, mine, text))
        return []

    monkeypatch.setattr(tickets, "open_tickets", found)
    card = client.get("/details/tickets", params={"p": "App", "tracker": "jira", "scope": "all", "q": "  log  in "})
    assert asked == [("jira", False, "log in")] and "No tickets match." in card.text
    assert card.headers["HX-Replace-Url"] == "/details?p=App&tracker=jira&scope=all&q=log+in"
    # The box keeps it, beside the switches, which send it along; typing swaps only the rows and their count.
    box = re.search(r'<input class="search" id="tickets-q"[^>]*>', card.text).group(0)
    assert 'name="q" value="log in"' in box
    assert "hx-trigger=\"input changed delay:300ms, keyup[key=='Enter'], search\"" in box
    assert 'hx-target="#tickets-body" hx-select="#tickets-body" hx-select-oob="#tickets-count"' in box
    assert card.text.count('hx-include="#tickets-q"') == 4 and 'id="tickets-body"' in card.text
    # Cleared, the usual list and address.
    cleared = client.get("/details/tickets", params={"p": "App", "tracker": "jira", "scope": "all", "q": ""})
    assert asked[-1] == ("jira", False, "") and "No open tickets on Jira." in cleared.text
    assert cleared.headers["HX-Replace-Url"] == "/details?p=App&tracker=jira&scope=all"
    # A reload of the page keeps the search for the tickets it loads.
    page = client.get("/details", params={"p": "App", "tracker": "jira", "q": "log in"}).text
    assert 'value="log in"' in page and 'hx-include="#tickets-q" hx-trigger="load"' in page


def test_the_tickets_show_with_no_switch_for_one_tracker(client, repo, monkeypatch):
    _linked(client, repo, jira="")
    found = [tickets.Ticket("github", "#12", "me/app#12", "<b>Crash</b>", ["bug"], "ana", "2026-12-01T10:00:00Z", "")]
    monkeypatch.setattr(tickets, "open_tickets", lambda project, tracker, mine, text: found)
    card = client.get("/details/tickets", params={"p": "App", "tracker": "jira"}).text
    assert 'aria-label="Tracker"' not in card and 'aria-label="Whose tickets"' in card
    assert 'hx-trigger="load"' not in card
    assert "&lt;b&gt;Crash&lt;/b&gt;" in card and ">bug<" in card and 'data-ref="me/app#12"' in card
    assert 'onclick="workOnTicket(this)"' in card
    headers = re.findall(r"<th[^>]*>(.*?)</th>", card)
    assert headers == ["Ticket", "Title", "Labels", "Assignee", "Updated"]


def test_tickets_that_cant_be_read_say_why_and_an_unlinked_project_says_how(client, repo, monkeypatch):
    _linked(client, repo, github="", jira="APP")

    def fails(project, tracker, mine, text):
        raise tickets.TicketsError("jira isn't installed, or is off.", "unavailable")

    monkeypatch.setattr(tickets, "open_tickets", fails)
    card = client.get("/details/tickets", params={"p": "App", "lang": "es"}).text
    assert "Instala y activa el plugin de Jira" in card
    client.post("/edit", data={"original": "App", "name": "App", "path": str(repo), "remote": "/x"})
    unlinked = client.get("/details", params={"p": "App"}).text
    assert "Enlaza este proyecto" in unlinked and "hx-trigger" not in unlinked


def test_a_tickets_text_is_read_only_for_the_projects_own(client, repo, monkeypatch):
    _linked(client, repo)
    monkeypatch.setattr(tickets, "ticket_text", lambda tracker, ref: "x" * 30000)
    answer = client.get("/details/ticket", params={"p": "App", "tracker": "github", "ref": "me/app#12"})
    assert answer.status_code == 200 and len(answer.json()["text"]) == 20000
    other = client.get("/details/ticket", params={"p": "App", "tracker": "github", "ref": "them/app#1"})
    assert other.status_code == 404


def test_a_projects_page_edits_it_in_the_same_popup_and_reads_itself_again(client, db, repo):
    _linked(client, repo)
    details = client.get("/details", params={"p": "App"}).text
    # Edit beside its name, opening the Projects page's popup.
    assert re.search(r'<h1>App</h1>\s*<button class="small" hx-get="edit"', details)
    assert '"back": "details"' in details and 'id="dialog"' in details and 'id="panel"' in details
    form = client.get("/edit", params={"name": "App", "back": "details"}).text
    assert 'hx-post="edit"' in form and 'name="back" value="details"' in form
    assert 'name="back"' not in client.get("/edit", params={"name": "App"}).text
    # Saved, the page is read again under its new name, with the trackers it's linked to now.
    data = {"original": "App", "name": "Shop", "path": str(repo), "jira_project": "", "back": "details"}
    saved = client.post("/edit", data=data)
    assert saved.headers["HX-Redirect"] == "/details?p=Shop"
    assert projects(db)["Shop"]["jira_project"] is None
    page = client.get("/details", params={"p": "Shop"}).text
    assert "<h1>Shop</h1>" in page and ">Jira</button>" not in page
    # A problem keeps the form, and where it goes back to.
    bad = client.post("/edit", data=data | {"original": "Shop", "path": "/nowhere"}).text
    assert 'name="back" value="details"' in bad


def test_the_projects_page_read_again_keeps_the_project_last_picked(client, db, repo, tmp_path):
    # lo9i reads the page again at its own address, without ?p=: it opens with the one picked, not the first, so
    # Edit in its card edits that one (it used to be the first's, and a Jira key saved there went to another project).
    client.post("/new", data={"name": "Alpha", "path": str(tmp_path)})
    client.post("/new", data={"name": "Beta", "path": str(repo)})

    def card(page):
        return re.search(r'hx-get="edit" hx-vals=\'\{"name": "(\w+)"\}\'', page)[1]

    assert card(client.get("/").text) == "Alpha"
    client.get("/project", params={"name": "Beta"})
    page = client.get("/").text
    assert card(page) == "Beta" and re.search(r'<tr class="selected"[^>]*data-name="Beta"', page)
    client.get("/details", params={"p": "Alpha"})  # its own page picks it too
    assert card(client.get("/").text) == "Alpha"
    assert card(client.get("/", params={"p": "Beta"}).text) == "Beta"  # ?p= still wins
    client.post("/remove", data={"name": "Beta"})
    assert card(client.get("/").text) == "Alpha"  # one gone, the first


def test_the_page_saves_a_jira_link_as_its_key(client, db, repo):
    client.post("/new", data={"name": "App", "path": str(repo)})
    link = "https://example.atlassian.net/jira/software/projects/DA/boards/2542"
    data = {"original": "App", "name": "App", "path": str(repo), "jira_project": link, "back": "details"}
    assert client.post("/edit", data=data).headers["HX-Redirect"] == "/details?p=App"
    assert projects(db)["App"]["jira_project"] == "DA"
    assert '"tracker": "jira"' in client.get("/details", params={"p": "App"}).text


def test_a_projects_page_lists_its_open_pull_requests_below_its_tickets(client, repo, monkeypatch):
    _linked(client, repo)
    details = client.get("/details", params={"p": "App"}).text
    # Below the tickets, loading after the page shows, the user's own first.
    assert details.index('id="tickets"') < details.index('id="prs"') < details.index('id="detail"')
    assert '<div class="stack">' in details and "Open PRs" in details
    assert '\'{"p": "App", "scope": "mine"}\' hx-trigger="load"' in details
    asked = []

    def found(project, mine):
        asked.append(mine)
        url = "https://github.com/me/app/pull/31"
        return [tickets.PullRequest("#31", "Fix <login>", "ana", True, "2026-12-01T10:00:00+00:00", url)]

    monkeypatch.setattr(tickets, "open_prs", found)
    mine = client.get("/details/prs", params={"p": "App"}).text
    assert 'aria-selected="true" class="active"' in mine and '"scope": "all"' in mine
    # A click opens it on GitHub, in a new tab; what GitHub says is escaped.
    link = '<a class="row-button" href="https://github.com/me/app/pull/31" target="_blank" rel="noopener noreferrer">'
    assert link + "Fix &lt;login&gt;</a>" in mine and ">Draft</span>" in mine and ">ana<" in mine and ">#31<" in mine
    client.get("/details/prs", params={"p": "App", "scope": "all"})
    assert asked == [True, False]
    monkeypatch.setattr(tickets, "open_prs", lambda project, mine: [])
    assert "No open pull requests of yours." in client.get("/details/prs", params={"p": "App"}).text
    assert "No open pull requests." in client.get("/details/prs", params={"p": "App", "scope": "all"}).text

    def fails(project, mine):
        raise tickets.TicketsError("no", "unavailable")

    monkeypatch.setattr(tickets, "open_prs", fails)
    assert "Install and turn on the GitHub plugin" in client.get("/details/prs", params={"p": "App"}).text
    # No repository, no card.
    client.post("/remove", data={"name": "App"})
    _linked(client, repo, github="")
    assert 'id="prs"' not in client.get("/details", params={"p": "App"}).text
