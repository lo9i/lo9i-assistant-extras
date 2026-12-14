import pytest
from conftest import commit, run

from lo9i_projects import git


def test_status_of_a_clean_repository_in_step(repo):
    status = git.status(str(repo))
    assert status | {"last_commit": None} == {
        "branch": "main",
        "upstream": "origin/main",
        "ahead": 0,
        "behind": 0,
        "uncommitted": 0,
        "last_commit": None,
    }
    assert status["last_commit"]["message"] == "first"
    assert len(status["last_commit"]["hash"]) == 12


def test_status_counts_changes_and_commits_ahead_and_behind(repo, tmp_path):
    other = tmp_path / "other"
    run(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(other))
    commit(other, "b.txt", "theirs")
    run(other, "push", "-q")
    run(repo, "fetch", "-q")
    commit(repo, "c.txt", "mine")
    (repo / "a.txt").write_text("changed")
    (repo / "new.txt").write_text("new")
    status = git.status(str(repo))
    assert (status["ahead"], status["behind"], status["uncommitted"]) == (1, 1, 2)
    assert status["last_commit"]["message"] == "mine"


def test_a_repository_without_commits_or_upstream(tmp_path):
    run(tmp_path, "init", "-q", "-b", "main")
    assert git.status(str(tmp_path)) == {
        "branch": "main",
        "upstream": None,
        "ahead": None,
        "behind": None,
        "uncommitted": 0,
        "last_commit": None,
    }


def test_a_folder_that_isnt_a_repository(tmp_path):
    with pytest.raises(git.GitError, match="not a git repository"):
        git.status(str(tmp_path))
    assert git.remote(str(tmp_path)) is None
