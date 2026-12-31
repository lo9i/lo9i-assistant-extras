import re
import sqlite3

import pytest
from conftest import run

from lo9i_projects import store
from lo9i_projects.store import ProjectError


def test_a_project_reads_its_remote_from_origin(conn, repo):
    project = store.add(conn, "App", str(repo), description="the app")
    assert project["remote"] == str(repo.parent / "origin.git")
    assert project["path"] == str(repo.resolve())
    assert project["created_at"] == project["updated_at"]
    assert store.add(conn, "Other", str(repo), remote="git@x:y.git")["remote"] == "git@x:y.git"


def test_a_folder_that_isnt_a_repository_has_no_remote(conn, tmp_path):
    assert store.add(conn, "notes", str(tmp_path))["remote"] is None


def test_names_are_unique_in_any_case(conn, repo):
    store.add(conn, "App", str(repo))
    with pytest.raises(ProjectError, match="already"):
        store.add(conn, "app", str(repo))
    assert store.get(conn, "APP")["name"] == "App"


def test_the_folder_must_exist(conn, tmp_path):
    with pytest.raises(ProjectError, match="no folder"):
        store.add(conn, "x", str(tmp_path / "missing"))


def test_an_unknown_name_lists_the_projects(conn, repo):
    store.add(conn, "App", str(repo))
    with pytest.raises(ProjectError, match="projects are: App"):
        store.get(conn, "nope")


def test_update_renames_moves_and_clears(conn, repo, tmp_path):
    store.add(conn, "App", str(tmp_path), host="web1", description="d")
    project = store.update(conn, "app", {"name": "Site", "path": str(repo), "host": None})
    assert (project["name"], project["host"], project["description"]) == ("Site", None, "d")
    # Moved to a repository, its remote is read since it had none.
    assert project["remote"] == str(repo.parent / "origin.git")
    store.add(conn, "Other", str(repo))
    with pytest.raises(ProjectError, match="already"):
        store.update(conn, "Other", {"name": "site"})


def test_remove_forgets_the_project_but_not_its_files(conn, repo):
    store.add(conn, "App", str(repo))
    store.remove(conn, "App")
    assert store.list_all(conn) == []
    assert (repo / "a.txt").exists()


def test_find_matches_names_folders_and_descriptions(conn, repo, tmp_path):
    store.add(conn, "lo9i-extras", str(repo), description="plugins for the assistant")
    store.add(conn, "billing", str(tmp_path), description="invoices")
    assert [p["name"] for p in store.find(conn, "billing")] == ["billing"]
    assert [p["name"] for p in store.find(conn, "invoice")] == ["billing"]
    assert [p["name"] for p in store.find(conn, "lo9i extras")] == ["lo9i-extras"]  # roughly
    assert [p["name"] for p in store.find(conn, "app")] == ["lo9i-extras"]  # its folder
    assert store.find(conn, "zzz") == []


def test_the_github_repository_is_read_from_a_github_remote(conn, repo):
    run(repo, "remote", "set-url", "origin", "git@github.com:octo/app.git")
    assert store.add(conn, "App", str(repo))["github_repo"] == "octo/app"
    # Given, it wins over the remote's.
    other = store.add(conn, "Fork", str(repo), github="https://github.com/me/app-fork.git", jira="back")
    assert (other["github_repo"], other["jira_project"]) == ("me/app-fork", "BACK")
    # Emptied, it's read from the remote again; a Jira key emptied stays empty.
    emptied = store.update(conn, "Fork", {"github_repo": None, "jira_project": None})
    assert (emptied["github_repo"], emptied["jira_project"]) == ("octo/app", None)


def test_a_project_without_a_github_remote_has_no_repository(conn, repo, tmp_path):
    assert store.add(conn, "App", str(repo))["github_repo"] is None  # origin is a local folder
    assert store.add(conn, "Notes", str(tmp_path), jira="NOTES")["github_repo"] is None
    assert store.update(conn, "App", {"github_repo": "octo/app"})["github_repo"] == "octo/app"


def test_links_that_arent_ones_are_refused(conn, tmp_path):
    with pytest.raises(ProjectError, match="isn't a GitHub repository"):
        store.add(conn, "a", str(tmp_path), github="not a repo")
    with pytest.raises(ProjectError, match="isn't a Jira project key"):
        store.add(conn, "a", str(tmp_path), jira="BACK-12")
    store.add(conn, "a", str(tmp_path))
    with pytest.raises(ProjectError, match="isn't a GitHub repository"):
        store.update(conn, "a", {"github_repo": "https://gitlab.com/o/r"})


def test_find_matches_the_linked_trackers(conn, repo, tmp_path):
    store.add(conn, "api", str(repo), github="octo/backend", jira="BACK")
    store.add(conn, "site", str(tmp_path), jira="WEB")
    assert [p["name"] for p in store.find(conn, "back")] == ["api"]
    assert [p["name"] for p in store.find(conn, "WEB")] == ["site"]


def test_an_older_database_gets_the_new_fields_and_keeps_its_projects(tmp_path):
    path = tmp_path / "projects.db"
    old = sqlite3.connect(path)
    old.executescript(
        """CREATE TABLE projects (name TEXT PRIMARY KEY COLLATE NOCASE, path TEXT NOT NULL, remote TEXT,
        description TEXT, host TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        INSERT INTO projects VALUES ('App', '/srv/app', 'https://github.com/octo/app.git', 'd', 'web1', 't', 't');
        INSERT INTO projects VALUES ('Local', '/srv/local', NULL, NULL, NULL, 't', 't');"""
    )
    old.commit()
    old.close()
    conn = store.connect(str(path))
    try:
        app, local = store.list_all(conn)
        assert (app["name"], app["path"], app["description"], app["host"]) == ("App", "/srv/app", "d", "web1")
        assert (app["github_repo"], app["jira_project"], app["main_branch"]) == ("octo/app", None, None)
        assert (local["github_repo"], local["jira_project"]) == (None, None)
    finally:
        conn.close()
    conn = store.connect(str(path))  # opening it again changes nothing
    try:
        assert store.get(conn, "App")["github_repo"] == "octo/app"
    finally:
        conn.close()


@pytest.mark.parametrize(
    "given",
    [
        "https://drchrono.atlassian.net/jira/software/projects/DA/boards/2542",
        "https://x.atlassian.net/jira/software/projects/DA/issues",
        "https://x.atlassian.net/browse/DA-123",
        "https://x.atlassian.net/projects/DA",
        "x.atlassian.net/browse/da-7?focusedCommentId=1",
        "https://x.atlassian.net/browse/DA",
        "DA",
        " da ",
    ],
)
def test_a_jira_project_is_its_key_or_a_link_to_it(given):
    assert store.jira_project(given) == "DA"


@pytest.mark.parametrize(
    "given", ["DA-123", "https://x.atlassian.net/jira/your-work", "https://x.atlassian.net/projects/", "D A"]
)
def test_what_isnt_a_jira_key_or_project_link_is_refused(given):
    with pytest.raises(ProjectError, match=r"isn't a Jira project key.*or a link"):
        store.jira_project(given)


def test_a_jira_link_is_kept_as_its_key(conn, tmp_path):
    project = store.add(conn, "a", str(tmp_path), jira="https://x.atlassian.net/browse/DA-123")
    assert project["jira_project"] == "DA"
    updated = store.update(conn, "a", {"jira_project": "https://x.atlassian.net/jira/software/projects/WEB/boards/1"})
    assert updated["jira_project"] == "WEB"


def test_the_pages_connection_can_be_closed_in_another_thread(tmp_path):
    # FastAPI opens and closes a request's connection in other threads than the route's.
    import threading

    conn = store.connect(str(tmp_path / "p.db"), any_thread=True)
    failed = []
    worker = threading.Thread(target=lambda: failed.extend([] if conn.close() is None else [1]))
    worker.start()
    worker.join()
    assert not failed


BOARD_LINK = "https://acme.atlassian.net/jira/software/projects/DA/boards/2542"


def test_a_jira_boards_link_keeps_the_project_its_board_and_site(conn, tmp_path):
    p = store.add(conn, "App", str(tmp_path), jira=BOARD_LINK)
    assert (p["jira_project"], p["jira_board"], p["jira_site"]) == ("DA", "2542", "https://acme.atlassian.net")
    # A key alone keeps the board; the board's own field changes it, empty clears it (the site stays).
    assert store.update(conn, "App", {"jira_project": "da"})["jira_board"] == "2542"
    assert store.update(conn, "App", {"jira_board": "77"})["jira_board"] == "77"
    assert store.update(conn, "App", {"jira_board": BOARD_LINK + "?view=x"})["jira_board"] == "2542"
    cleared = store.update(conn, "App", {"jira_board": None})
    assert cleared["jira_board"] is None and cleared["jira_site"] == "https://acme.atlassian.net"
    # A board's link as the project wins over the board's field, as the page's form sends both.
    assert store.update(conn, "App", {"jira_project": BOARD_LINK, "jira_board": "77"})["jira_board"] == "2542"
    # No project, no board nor site.
    gone = store.update(conn, "App", {"jira_project": None})
    assert (gone["jira_project"], gone["jira_board"], gone["jira_site"]) == (None, None, None)
    with pytest.raises(store.ProjectError, match="needs the Jira project"):
        store.update(conn, "App", {"jira_board": "2542"})
    with pytest.raises(store.ProjectError, match="isn't a Jira board"):
        store.update(conn, "App", {"jira_project": "DA", "jira_board": "board two"})
    assert store.jira_board("0042") == "42" and store.jira_site("DA") is None


def test_an_older_database_gets_the_board_columns_with_its_projects_kept(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE projects (name TEXT PRIMARY KEY COLLATE NOCASE, path TEXT NOT NULL, remote TEXT,"
        " description TEXT, host TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, github_repo TEXT,"
        " jira_project TEXT)"
    )
    old.execute("INSERT INTO projects VALUES ('App', ?, NULL, NULL, NULL, 'x', 'x', 'me/app', 'DA')", (str(tmp_path),))
    old.commit()
    old.close()
    conn = store.connect(str(path))
    p = store.get(conn, "App")
    assert (p["jira_project"], p["jira_board"], p["github_repo"]) == ("DA", None, "me/app")
    conn.close()


def test_a_projects_place_is_its_name_or_one_a_path_takes(conn, tmp_path):
    assert store.place("App") == "app"
    spaced, dashed = store.place("My app"), store.place("my-app")
    assert dashed == "my-app" and spaced.startswith("my-app--") and store.place("日本") != store.place("日")
    assert all(re.fullmatch(r"[A-Za-z0-9-]{1,100}", store.place(n)) for n in ("a/b ../c?", "日本", "x" * 300))
    store.add(conn, "My app", str(tmp_path))
    assert store.at(conn, spaced)["name"] == "My app" and store.at(conn, "my-app") is None
