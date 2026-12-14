import pytest

from lo9i_projects import folders, git


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path.resolve()


def test_it_opens_at_projects_or_the_home_folder(home):
    assert folders.start() == str(home)
    (home / "projects").mkdir()
    assert folders.start() == str(home / "projects")
    assert folders.browse("").path == str(home / "projects")


def test_it_lists_folders_only_by_name_without_hidden_ones_and_marks_repos(home, repo):
    (home / "b-notes").mkdir()
    (home / "Zeta").mkdir()
    (home / ".config").mkdir()
    (home / "file.txt").write_text("x")
    listing = folders.browse(str(home))
    assert [f.name for f in listing.folders] == ["app", "b-notes", "origin.git", "Zeta"]
    assert {f.name: f.repo for f in listing.folders}["app"] is True
    assert {f.name: f.repo for f in listing.folders}["b-notes"] is False
    assert listing.up is None and not listing.repo
    inner = folders.browse("~/app")
    assert inner.up == str(home) and inner.repo and inner.folders == []


def test_it_stays_in_the_home_folder_and_out_of_hidden_ones(home, tmp_path_factory):
    (home / ".secret" / "deep").mkdir(parents=True)
    (home / "link").symlink_to(tmp_path_factory.mktemp("elsewhere"))
    for path in (
        "/",
        "/etc",
        str(home.parent),
        str(home / ".secret"),
        str(home / ".secret/deep"),
        str(home / "link"),
        str(home / "projects" / ".." / ".."),
    ):
        with pytest.raises(folders.FolderError) as e:
            folders.browse(path)
        assert e.value.key in ("outside_home", "no_folder"), path
    with pytest.raises(folders.FolderError, match="outside_home"):
        folders.browse("/etc")
    with pytest.raises(folders.FolderError, match="no_folder"):
        folders.browse(str(home / "missing"))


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
    with pytest.raises(folders.FolderError, match="outside_home"):
        folders.create_repo("/tmp", "x")
