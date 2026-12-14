import pytest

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
