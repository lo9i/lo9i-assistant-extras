import pytest

from lo9i_projects import folders, git


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path.resolve()


def test_a_new_project_goes_in_projects_or_the_home_folder(home):
    assert folders.start() == str(home)
    (home / "projects").mkdir()
    assert folders.start() == str(home / "projects")


def test_a_picked_repo_is_an_existing_git_folder_by_its_full_path(home, repo):
    assert folders.repo("~/app") == repo.resolve()
    assert folders.repo(str(repo)) == repo.resolve()
    (home / "plain").mkdir()
    with pytest.raises(folders.FolderError, match="not_repo"):
        folders.repo(str(home / "plain"))
    for bad in ("", "app", str(home / "missing")):
        with pytest.raises(folders.FolderError, match="no_folder"):
            folders.repo(bad)


def test_a_new_project_is_a_new_folder_with_git_init(home):
    (home / "projects").mkdir()
    path = folders.create_repo(str(home / "projects"), " shop ")
    assert path == str(home / "projects" / "shop") and (home / "projects" / "shop" / ".git").is_dir()
    assert git.status(path)["last_commit"] is None and git.remote(path) is None
    with pytest.raises(folders.FolderError, match="exists"):
        folders.create_repo(str(home / "projects"), "shop")
    for bad in ("", "a/b", ".hidden", ".."):
        with pytest.raises(folders.FolderError, match="bad_name"):
            folders.create_repo(str(home / "projects"), bad)
    with pytest.raises(folders.FolderError, match="no_folder"):
        folders.create_repo(str(home / "missing"), "x")
