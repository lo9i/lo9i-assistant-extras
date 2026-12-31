import re
from datetime import UTC, datetime

import pytest
from conftest import run
from fastapi.testclient import TestClient

from lo9i_projects import store, tickets
from lo9i_projects.web.app import LANG_COOKIE, breakable, create_app, home_relative, jira_site, vscode_link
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
    # lo9i's cards, moved, resized and collapsed there: the table, and the picked project's details.
    assert '<lo9i-cards id="projects" key="projects">' in page and 'src="/_lo9i/card.js"' in page
    assert re.findall(r'<lo9i-card [^>]*?\bname="(\w+)"', page) == ["projects", "detail"]
    # No host anywhere, and no buttons in the rows.
    headers = re.findall(r"<th[^>]*>(.*?)</th>", page)
    assert headers == ["Name", "Folder", "Branch", "Changes", "Last commit"]
    assert "web1" not in page and not re.search(r"\bhost\b", page, re.I)
    rows = re.findall(r"<tr class=.*?</tr>", page, re.S)
    assert len(rows) == 2 and all("Work on it" not in r and "Edit" not in r for r in rows)
    # Work on it asks lo9i's web app for a conversation handed to Claude Code in the folder, from the details; a double
    # click on the row opens the project's page, as Details does.
    assert f'data-folder="{repo}"' in page and '"lo9i:hand-to-agent"' in page and 'command: "claude"' in page
    assert 'ondblclick="openProject(this)"' in rows[0] and 'onclick="pick(this)"' in rows[0]


def test_a_long_branch_is_cut_in_the_table_and_whole_when_pointed_at(client, repo):
    branch = "32861-kate-taskmaster-aws-image-chart"
    run(repo, "checkout", "-qb", branch)
    client.post("/new", data={"name": "App", "path": str(repo)})
    row = re.search(r"<tr class=.*?</tr>", client.get("/").text, re.S).group(0)
    assert f'<span class="mono small branch" title="{branch}">{branch}</span>' in row
    css = client.get("/static/app.css").text
    assert re.search(r"\.data-table \.branch \{[^}]*max-width: min\(160px, [^}]*text-overflow: ellipsis", css)


def test_the_ask_card_knows_the_picked_project(client, repo):
    empty = client.get("/").text
    assert 'src="/_lo9i/ask-card.js"' in empty and "static/ask.js?v=" in empty and "data-project=" not in empty
    links = {"github_repo": "me/app", "jira_project": "DA", "environment": "TOKEN=hush"}
    client.post("/new", data={"name": "My App", "path": str(repo), **links})
    client.post("/new", data={"name": "Plain", "path": str(repo), "remote": "https://me:hush@example.com/x.git"})
    for place, params in (("/", {"p": "My App"}), ("/project", {"name": "My App"}), ("/details", {"p": "My App"})):
        assert re.search(r'id="detail"[^>]* data-project="My App"', client.get(place, params=params).text)
    context = client.get("/ask-context", params={"p": "My App"}).text
    assert context.splitlines() == [
        "The project picked on the Projects page: My App.",
        f"Folder: {repo}.",
        "GitHub repository: me/app.",
        "Jira project: DA.",
    ]
    plain = client.get("/ask-context", params={"p": "Plain"}).text
    assert "GitHub" not in plain and "Jira" not in plain and "hush" not in plain
    assert client.get("/ask-context", params={"p": "nope"}).status_code == 404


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


JIRA = ("Jira project", "Jira board")


def labels(form: str) -> list[str]:
    """The form's labels in order, without their hints."""
    return re.findall(r"<label[^>]*><span>(.*?)</span>", form)


def test_the_forms_have_a_label_per_field_in_order_in_both_languages(client, home, repo):
    client.post("/new", data={"name": "App", "path": str(repo)})
    pick = client.get("/new/pick", params={"path": str(repo), "lang": "es"}).text
    assert labels(pick) == [
        "Carpeta",
        "Nombre",
        "Remoto git",
        "Descripción",
        "Repo de GitHub",
        "Rama principal",
        "Entorno",
        "Proyecto de Jira",
        "Tablero de Jira",
    ]
    assert "(opcional)" in pick and 'name="host"' not in pick
    assert ">Cambiar<" in pick and ">Cancelar<" in pick and ">Guardar<" in pick
    create = client.get("/new/create").text  # the cookie keeps Spanish
    assert labels(create) == [
        "Nombre",
        "Carpeta padre",
        "Descripción",
        "Repo de GitHub",
        "Rama principal",
        "Entorno",
        "Proyecto de Jira",
        "Tablero de Jira",
    ]
    assert ">Elegir<" in create
    assert ">Crear<" in create and 'name="host"' not in create
    assert "Agregar un proyecto" in client.get("/new").text
    edit = client.get("/edit", params={"name": "App", "lang": "en"}).text
    assert labels(edit) == [
        "Folder",
        "Name",
        "Git remote",
        "Description",
        "GitHub repo",
        "Main branch",
        "Environment",
        *JIRA,
    ]
    assert "(optional)" in edit and ">Change<" in edit and ">Save<" in edit
    # No English left on the Spanish page and its forms.
    for path in ("/?lang=es", "/new", "/new/create", f"/new/pick?path={repo}", "/edit?name=App"):
        text = client.get(path).text
        for english in ("Change", "Cancel", "Save", "Description", "Folder", "Name", "Choose", "optional", "Remove"):
            assert not re.search(rf">\s*\(?{english}\b", text), (path, english)


def test_the_language_lasts_without_cookies_which_lo9i_doesnt_pass_on(client):
    client.get("/", params={"lang": "es"})
    client.cookies.clear()
    assert '<html lang="es">' in client.get("/").text


def test_the_details_open_the_files_in_lo9i_and_the_folder_in_vs_code(client, repo):
    client.post("/new", data={"name": "App", "path": str(repo)})
    folder = str(repo.resolve())
    for place, params in (("/", {}), ("/details", {"p": "App"})):
        page = client.get(place, params=params).text
        assert re.search(rf'<button[^>]*data-folder="{re.escape(folder)}"[^>]*onclick="openFiles\(this\)">Files<', page)
        assert '{ type: "lo9i:open-folder", folder: button.dataset.folder }' in page
        assert f'href="{vscode_link(folder)}" target="vscode"' in page and '<iframe name="vscode" hidden>' in page
    assert vscode_link("/Users/me/my app#1") == "vscode://file/Users/me/my%20app%231"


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
    assert client.get("/static/app.css", headers={"X-Forwarded-Prefix": "/projects"}).status_code == 200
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
    assert detail.count("<lo9i-card ") == 1 and 'id="detail" name="detail" heading="App"' in detail
    assert "the app" in detail and "origin.git" in detail
    assert ">main</span>" in detail and "1 uncommitted change" in detail and "first" in detail
    assert 'onclick="openProject(this)">Details</button>' in detail and 'data-name="App"' in detail
    assert "Work on it" in detail and 'hx-get="edit"' in detail and "Remove" in detail and "web1" not in detail
    # Read again with ?p=, that one is picked; a name that's gone picks the first.
    zed = client.get("/?p=zed").text
    assert re.search(r'<tr class="selected"[^>]*"name": "Zed"', zed) and 'name="detail" heading="Zed"' in zed
    assert "not a git repository" in zed
    assert 'name="detail" heading="App"' in client.get("/?p=gone").text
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
    card = re.search(r'(<lo9i-card name="projects".*?)</lo9i-card>', page, re.S).group(1)
    assert 'hx-get="new"' not in card
    assert (
        'heading="Tus proyectos"' in card
        and "Doble clic en uno para ver sus detalles y tickets." in card
    )
    assert re.search(r'<span slot="actions" class="pill"[^>]*>1</span>', card)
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
    assert 'id="tickets"' in details and 'hx-trigger="load"' in details and "Reading tickets" in details
    assert 'name="detail"' in details and "askRemove(this" not in details
    # One table for both trackers: no switch between them, the user's own first, the status filter not done.
    assert (
        ">GitHub</button>" not in details and ">Jira</button>" not in details and 'aria-label="Tracker"' not in details
    )
    loads = '\'{"p": "App", "scope": "mine"}\' hx-include="#tickets-q, #tickets-status" hx-trigger="load"'
    assert loads in details
    picked = r'aria-selected="true" class="active"\s+hx-get="details/tickets" hx-vals=\'\{"p": "App", "scope": "mine"\}'
    assert re.search(picked, details)
    assert ">Mine</button>" in details and ">All</button>" in details
    assert (
        '<option value="" selected>Not done</option>' in details
        and '<option value="*">All, Done too</option>' in details
    )


def _tracked(by_tracker, asked=None):
    """open_tickets as each tracker would answer: a list, or a TicketsError to raise."""

    def found(project, tracker, mine, text, env, status):
        if asked is not None:
            asked.append((tracker, mine, text, status))
        answer = by_tracker.get(tracker, [])
        if isinstance(answer, Exception):
            raise answer
        return answer

    return found


def _ticket(tracker, key, created, state="", labels=()):
    ref = f"me/app{key}" if tracker == "github" else key
    url = f"https://example/{key}"
    return tickets.Ticket(tracker, key, ref, f"title {key}", list(labels), "ana", created, url, state, created)


def test_both_trackers_tickets_in_one_table_the_oldest_first(client, repo, monkeypatch):
    _linked(client, repo)
    found = {
        "github": [_ticket("github", "#3", "2026-11-02T10:00:00Z", "Open", ["bug"])],
        "jira": [
            _ticket("jira", "APP-1", "2026-11-01T10:00:00.000+0000", "To Do"),
            _ticket("jira", "APP-2", "2026-11-03T10:00:00.000-0300", "In Progress"),
        ],
    }
    monkeypatch.setattr(tickets, "open_tickets", _tracked(found))
    card = client.get("/details/tickets", params={"p": "App"}).text
    assert re.findall(r'data-ref="([^"]+)"', card) == ["APP-1", "me/app#3", "APP-2"]
    # Each row says its tracker; a click works on it with that tracker.
    row = re.search(r'<tr data-tracker="GitHub" data-tracker-id="github" data-ref="me/app#3".*?</tr>', card, re.S)[0]
    assert '<span class="source text-meta">GitHub</span> <span class="mono small">#3</span>' in row
    assert 'onclick="workOnTicket(this)"' in row and ">Open</span>" in row and ">bug</span>" in row
    assert '<span class="source text-meta">Jira</span>' in card and ">In Progress</span>" in card
    headers = re.findall(r"<th[^>]*>(.*?)</th>", card)
    assert headers == ["Ticket", "Title", "Status", "Assignee", "Updated"]
    assert 'hx-trigger="load"' not in card and ">3</span>" in card
    # The filter offers the statuses listed.
    options = re.findall(r'<option value="([^"]*)"', card)
    assert options == ["", "*", "In Progress", "Open", "To Do"]


def test_a_tracker_that_cant_be_read_says_so_and_the_other_is_still_listed(client, repo, monkeypatch):
    _linked(client, repo)
    failing = tickets.TicketsError("Not Found", "")
    found = {"github": failing, "jira": [_ticket("jira", "APP-1", "2026-11-01T10:00:00.000+0000", "To Do")]}
    monkeypatch.setattr(tickets, "open_tickets", _tracked(found))
    card = client.get("/details/tickets", params={"p": "App"}).text
    assert (
        '<p class="note text-meta">GitHub couldn&#39;t be read: Not Found</p>' in card and 'class="error"' not in card
    )
    assert re.findall(r'data-ref="([^"]+)"', card) == ["APP-1"]
    # One with none (GitHub's issues off, say) is no error: no note.
    monkeypatch.setattr(tickets, "open_tickets", _tracked(found | {"github": []}))
    assert 'class="note' not in client.get("/details/tickets", params={"p": "App"}).text


def test_mine_or_all_tickets_and_mines_empty_state(client, repo, monkeypatch):
    _linked(client, repo)
    asked = []
    monkeypatch.setattr(tickets, "open_tickets", _tracked({}, asked))
    mine = client.get("/details/tickets", params={"p": "App"}).text
    assert "No open tickets assigned to you. All shows the rest." in mine
    # The switch keeps the search and the status filter.
    assert mine.count('hx-include="#tickets-q, #tickets-status"') == 2 and '"scope": "all"' in mine
    every = client.get("/details/tickets", params={"p": "App", "scope": "all", "tracker": "jira"}).text
    assert "No open tickets." in every
    es = client.get("/details/tickets", params={"p": "App", "scope": "mine", "lang": "es"}).text
    assert ">Míos</button>" in es and ">Todos</button>" in es and "No tienes tickets abiertos asignados." in es
    assert sorted(asked) == sorted([(t, m, "", "") for t in ("github", "jira") for m in (True, False, True)])


def test_the_status_filter_asks_the_trackers_and_the_address_keeps_it(client, repo, monkeypatch):
    _linked(client, repo)
    asked = []
    monkeypatch.setattr(tickets, "open_tickets", _tracked({}, asked))
    card = client.get("/details/tickets", params={"p": "App", "status": "In Review"})
    assert sorted(asked) == [("github", True, "", "In Review"), ("jira", True, "", "In Review")]
    assert '<option value="In Review" selected>In Review</option>' in card.text and "No tickets match." in card.text
    assert card.headers["HX-Replace-Url"] == "/details?p=App&scope=mine&status=In+Review"
    done = client.get("/details/tickets", params={"p": "App", "status": "*"}).text
    assert '<option value="*" selected>All, Done too</option>' in done
    page = client.get("/details", params={"p": "App", "status": "In Review"}).text
    assert '<option value="In Review" selected>' in page


def test_the_tickets_search_asks_the_trackers_and_the_address_keeps_it(client, repo, monkeypatch):
    _linked(client, repo)
    asked = []
    monkeypatch.setattr(tickets, "open_tickets", _tracked({}, asked))
    card = client.get("/details/tickets", params={"p": "App", "tracker": "jira", "scope": "all", "q": "  log  in "})
    assert sorted(asked) == [("github", False, "log in", ""), ("jira", False, "log in", "")]
    assert "No tickets match." in card.text
    assert card.headers["HX-Replace-Url"] == "/details?p=App&scope=all&q=log+in"
    # The box keeps it, beside the switch, which sends it along; typing swaps only the rows, statuses and count.
    box = re.search(r'<input slot="actions" class="search" id="tickets-q"[^>]*>', card.text).group(0)
    assert 'name="q" value="log in"' in box and 'hx-include="#tickets-status"' in box
    assert "hx-trigger=\"input changed delay:300ms, keyup[key=='Enter'], search\"" in box
    assert 'hx-target="#tickets-body" hx-select="#tickets-body" hx-select-oob="#tickets-count,#tickets-status"' in box
    # Cleared, the usual list and address.
    cleared = client.get("/details/tickets", params={"p": "App", "scope": "all", "q": ""})
    assert "No open tickets." in cleared.text and cleared.headers["HX-Replace-Url"] == "/details?p=App&scope=all"
    # A reload of the page keeps the search for the tickets it loads.
    page = client.get("/details", params={"p": "App", "q": "log in"}).text
    assert 'value="log in"' in page and 'hx-include="#tickets-q, #tickets-status" hx-trigger="load"' in page


def test_tickets_that_cant_be_read_say_why_and_an_unlinked_project_says_how(client, repo, monkeypatch):
    _linked(client, repo, github="", jira="APP")
    unavailable = tickets.TicketsError("jira isn't installed, or is off.", "unavailable")
    monkeypatch.setattr(tickets, "open_tickets", _tracked({"jira": unavailable}))
    card = client.get("/details/tickets", params={"p": "App", "lang": "es"}).text
    assert "Instala y activa el plugin de Jira" in card
    client.post("/edit", data={"original": "App", "name": "App", "path": str(repo), "remote": "/x"})
    unlinked = client.get("/details", params={"p": "App"}).text
    assert "Enlaza este proyecto" in unlinked and 'hx-get="details/tickets"' not in unlinked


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
    assert "Reading tickets" in client.get("/details", params={"p": "App"}).text


def test_a_projects_page_lists_its_open_pull_requests_below_its_tickets(client, repo, monkeypatch):
    _linked(client, repo)
    details = client.get("/details", params={"p": "App"}).text
    # Below the tickets, loading after the page shows, the user's own first.
    assert details.index('id="tickets"') < details.index('id="prs"') < details.index('id="detail"')
    cards = re.findall(r'<lo9i-card id="(tickets|prs)" [^>]*heading="([^"]+)" columns="rest" flush scrolls', details)
    # Each up to the window's height, so a long list of tickets leaves the pull requests their own.
    assert cards == [("tickets", "Open tickets"), ("prs", "Open PRs")] and '<lo9i-cards key="project">' in details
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
    assert link + "Fix &lt;login&gt;</a>" in mine and ">Draft</span>" in mine and ">#31<" in mine
    # Whose it is, only among everyone's.
    assert ">ana<" not in mine
    assert ">ana<" in client.get("/details/prs", params={"p": "App", "scope": "all"}).text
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


def test_each_pull_request_says_its_review_and_its_checks(client, repo, monkeypatch):
    _linked(client, repo)
    given = [
        ("approved", "failing", ("lint <x>", "Test Python 2")),
        ("changes requested", "passing", ()),
        ("review required", "pending", ()),
        ("no reviews", "none", ()),
    ]
    found = [tickets.PullRequest(f"#{n}", "T", "ana", False, "", "u", *each) for n, each in enumerate(given)]
    monkeypatch.setattr(tickets, "open_prs", lambda project, mine: found)
    page = client.get("/details/prs", params={"p": "App"}).text
    approved, changes, required, none = page.split("<tbody>")[1].split("<tr ")[1:-1]
    # Red only for what's wrong; the failed checks are named, escaped.
    assert 'pill pill--ok">Approved<' in approved and 'pill pill--danger" title="lint &lt;x&gt;\nTest' in approved
    assert ">Failing<" in approved and ">lint &lt;x&gt;, Test Python 2<" in approved
    assert 'pill pill--danger">Changes requested<' in changes and 'pill pill--ok">Passing<' in changes
    assert 'pill">Review required<' in required and 'pill">Pending<' in required
    assert "pill" not in none
    # Address only where something waits for its author.
    assert [">Address<" in row for row in (approved, changes, required, none)] == [True, True, False, False]
    commented = tickets.PullRequest("#9", "T", "ana", False, "", "u", "approved", "passing", (), "me/app#9", 2)
    monkeypatch.setattr(tickets, "open_prs", lambda project, mine: [commented])
    assert 'data-ref="me/app#9"' in client.get("/details/prs", params={"p": "App"}).text


def test_each_pull_request_has_the_place_for_what_claude_code_does_on_it(client, repo, monkeypatch):
    """lo9i's web app says how it goes, by the pull request's link (base.html's showWork); hidden until it does."""
    _linked(client, repo)
    url = "https://github.com/me/app/pull/9"
    waiting = tickets.PullRequest("#9", "T", "ana", False, "", url, "changes requested", "passing", (), "me/app#9")
    approved = tickets.PullRequest("#9", "T", "ana", False, "", url, "approved", "passing", (), "me/app#9")
    monkeypatch.setattr(tickets, "open_prs", lambda project, mine: [waiting, approved])
    rows = client.get("/details/prs", params={"p": "App"}).text.split("<tbody>")[1].split("<tr ")[1:-1]
    # Also on one with nothing left to address: how the work on it ended still shows.
    assert [f'data-work="{url}"' in row and 'onclick="openWork(this)" hidden' in row for row in rows] == [True, True]
    assert [">Address<" in row for row in rows] == [True, False]


def test_each_pull_request_says_the_branch_it_goes_into(client, repo, monkeypatch):
    _linked(client, repo)
    found = [
        tickets.PullRequest("#1", "T", "ana", False, "", "u", base=base, main="dev")
        for base in ("dev", "major-<1>", "")
    ]
    monkeypatch.setattr(tickets, "open_prs", lambda project, mine: found)
    page = client.get("/details/prs", params={"p": "App"}).text
    dev, hotfix, unknown = page.split("<tbody>")[1].split("<tr ")[1:-1]
    assert ">dev</span>" in dev and "Hotfix" not in dev and "Hotfix" not in unknown
    # Into any branch but the main one it's a hotfix, never in red.
    assert ">major-&lt;1&gt;</span>" in hotfix and ">Hotfix</span>" in hotfix
    assert "pill--warn" in hotfix and "pill--danger" not in hotfix


def test_a_pull_request_with_conflicts_says_so_in_red(client, repo, monkeypatch):
    _linked(client, repo)
    found = [
        tickets.PullRequest("#1", "T", "ana", False, "", "u", base="dev", conflicts=said)
        for said in (True, False, None)
    ]
    monkeypatch.setattr(tickets, "open_prs", lambda project, mine: found)
    page = client.get("/details/prs", params={"p": "App"}).text
    conflicting, clean, unknown = page.split("<tbody>")[1].split("<tr ")[1:-1]
    assert re.search(r'pill pill--danger" title="[^"]*dev[^"]*">Conflicts<', conflicting)
    # Nothing while GitHub doesn't know.
    assert "Conflicts" not in clean and "Conflicts" not in unknown
    # They're to address too, with nothing else wrong.
    assert [">Address<" in row for row in (conflicting, clean, unknown)] == [True, False, False]


def test_the_main_branch_is_edited_in_the_form_and_shown_in_the_card(client, db, repo):
    _linked(client, repo)
    assert "Main branch" not in client.get("/project", params={"name": "App"}).text
    data = {"original": "App", "name": "App", "path": str(repo), "main_branch": " dev "}
    assert client.post("/edit", data=data).headers["HX-Redirect"]
    assert projects(db)["App"]["main_branch"] == "dev"
    assert 'name="main_branch" value="dev"' in client.get("/edit", params={"name": "App"}).text
    assert ">dev</dd>" in client.get("/project", params={"name": "App"}).text
    assert "a branch&#39;s name" in client.post("/edit", data=data | {"main_branch": "a b"}).text
    client.post("/edit", data=data | {"main_branch": ""})
    assert projects(db)["App"]["main_branch"] is None


def test_the_open_pull_requests_filters_match_what_each_row_says(client, repo, monkeypatch):
    _linked(client, repo)
    assert 'name="review"' not in client.get("/details", params={"p": "App"}).text  # not before they're read
    given = {"base": "major-1", "main": "dev", "branch": "hotfix/DA-7"}
    found = [
        tickets.PullRequest("#1", "Fix <it>", "ana", False, "", "u", "approved", "failing", **given),
        tickets.PullRequest("#2", "T", "ana", False, "", "u", "review required", "pending", base="dev", main="dev"),
    ]
    monkeypatch.setattr(tickets, "open_prs", lambda project, mine: found)
    page = client.get("/details/prs", params={"p": "App"}).text
    rows = re.findall(r'<tr data-search="([^"]*)" data-review="([^"]*)" data-checks="([^"]*)"( data-hotfix)?', page)
    assert rows == [
        ("#1 Fix &lt;it&gt; hotfix/DA-7 major-1 ana", "approved", "failing", " data-hotfix"),
        ("#2 T  dev ana", "review required", "pending", ""),
    ]
    # The choices are the rows' own words.
    options = re.findall(r'<option value="([^"]+)"', page)
    assert options == ["review required", "approved", "changes requested", "passing", "failing", "pending"]
    assert 'data-of="{n} of {all}"' in page and '<tr hidden class="no-match">' in page
    # The switch's request brings only the card: its filters are set again from the browser's.
    assert "savedPrFilters()" in client.get("/details", params={"p": "App"}).text


def test_the_environment_is_edited_in_the_form_and_shown_in_the_card(client, db, repo):
    _linked(client, repo)
    data = {"original": "App", "name": "App", "path": str(repo), "environment": "A=1\r\n\r\n B = <x> \r\n"}
    assert client.post("/edit", data=data).headers["HX-Redirect"]
    assert projects(db)["App"]["environment"] == "A=1\nB=<x>"
    assert "A=1\nB=&lt;x&gt;</textarea>" in client.get("/edit", params={"name": "App"}).text
    card = client.get("/project", params={"name": "App"}).text
    assert re.findall(r"<div>(.*?)</div>", card.split("Environment</dt>")[1])[:2] == [
        '<span class="seg">A=1</span>',
        '<span class="seg">B=&lt;x&gt;</span>',
    ]
    bad = client.post("/edit", data=data | {"environment": "export A"}).text
    assert "Give each variable on its own line" in bad and "export A</textarea>" in bad


def test_a_pull_requests_feedback_is_read_only_for_the_projects_own(client, repo, monkeypatch):
    _linked(client, repo)
    monkeypatch.setattr(tickets, "pr_feedback", lambda ref: "Failing checks: " + "x" * 30000)
    found = client.get("/details/pr-feedback", params={"p": "App", "ref": "me/app#31"})
    assert found.json()["text"].startswith("Failing checks") and len(found.json()["text"]) == 20000
    assert client.get("/details/pr-feedback", params={"p": "App", "ref": "you/app#31"}).status_code == 404

    def fails(ref):
        raise tickets.TicketsError("no", "unavailable")

    monkeypatch.setattr(tickets, "pr_feedback", fails)
    assert client.get("/details/pr-feedback", params={"p": "App", "ref": "me/app#31"}).status_code == 502


def test_the_projects_table_has_a_search_box_as_the_hosts_one(client, db, repo, tmp_path):
    # As the hosts plugin's: in the table's header beside the count, filtering the rows as it's typed in the page.
    client.post("/new", data={"name": "App", "path": str(repo), "description": "the shop", "github_repo": "me/app"})
    client.post("/new", data={"name": "Plain", "path": str(tmp_path), "jira_project": "DA"})
    page = client.get("/").text
    assert re.search(
        r'<input slot="actions" id="filter" class="search" type="search" placeholder="Search projects…"[^>]*>\s*<span slot="actions" class="pill"',
        page,
    )
    assert '<tr hidden class="no-match"><td class="empty muted" colspan="5">No project matches.</td></tr>' in page
    assert 'search.addEventListener("input", filter)' in page
    # What it matches: name, folder (as written and as shown), description, GitHub repository, Jira key.
    searched = dict(re.findall(r'data-name="([^"]+)"\s+data-search="([^"]*)"', page))
    assert searched["App"] == f"App {repo} {home_relative(str(repo))} the shop me/app"
    assert searched["Plain"] == f"Plain {tmp_path} {home_relative(str(tmp_path))} DA"
    # The picked one stays as it was: its row and its details.
    assert re.search(r'<tr class="selected" data-folder="[^"]*" data-name="App"', page) and 'id="detail"' in page
    assert "Buscar proyectos…" in client.get("/", params={"lang": "es"}).text
    # No projects, no box.
    client.post("/remove", data={"name": "App"})
    client.post("/remove", data={"name": "Plain"})
    assert 'id="filter"' not in client.get("/").text


def test_a_jira_boards_link_in_the_form_shows_the_board_in_the_card(client, db, repo, monkeypatch):
    monkeypatch.delenv("JIRA_SITE", raising=False)
    client.post("/new", data={"name": "App", "path": str(repo)})
    link = "https://acme.atlassian.net/jira/software/projects/DA/boards/2542"
    data = {"original": "App", "name": "App", "path": str(repo), "jira_project": link, "jira_board": ""}
    assert client.post("/edit", data=data).headers["HX-Redirect"] == "/?p=App"
    saved = projects(db)["App"]
    assert (saved["jira_project"], saved["jira_board"], saved["jira_site"]) == (
        "DA",
        "2542",
        "https://acme.atlassian.net",
    )
    # The card links the project and its board on the site the link was on, with no JIRA_SITE.
    card = client.get("/project", params={"name": "App"}).text
    assert 'href="https://acme.atlassian.net/browse/DA"' in card and ">Jira board</dt>" in card
    assert f'<a class="mono" href="{link}"' in card and ">2542</a>" in card
    form = client.get("/edit", params={"name": "App"}).text
    assert 'name="jira_board" value="2542"' in form and 'name="jira_project" value="DA"' in form
    # Emptied, the board goes; a board with no project, or that isn't one, is said in the form.
    client.post("/edit", data=data | {"jira_project": "DA"})
    assert projects(db)["App"]["jira_board"] is None
    bad = client.post("/edit", data=data | {"jira_project": "DA", "jira_board": "two"}).text
    assert "isn&#39;t a Jira board" in bad
    alone = client.post("/edit", data=data | {"jira_project": "", "jira_board": "2542"}).text
    assert "A Jira board needs its Jira project too." in alone


def test_lo9is_sidebar_opens_a_projects_page_and_the_page_says_it_was_used(client, db, tmp_path):
    client.post("/new", data={"name": "My app", "path": str(tmp_path)})
    place = store.place("My app")
    opened = client.get(f"/open/{place}?lang=es", headers={"X-Forwarded-Prefix": "/projects"}, follow_redirects=False)
    assert opened.status_code == 303 and opened.headers["location"] == "/projects/details?lang=es&p=My+app"
    assert "<h1>My app</h1>" in client.get(f"/open/{place}").text
    gone = client.get("/open/gone", follow_redirects=False)
    assert gone.headers["location"].startswith("/?")
    assert projects(db)["My app"]["last_used"] is None  # Only the page's own script says it was opened.
    assert client.post("/used", data={"name": "My app"}).status_code == 204
    assert projects(db)["My app"]["last_used"]
    assert client.post("/used", data={"name": "gone"}).status_code == 404
