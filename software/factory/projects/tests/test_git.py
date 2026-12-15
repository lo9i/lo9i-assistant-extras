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


@pytest.mark.parametrize(
    "remote",
    [
        "https://github.com/octo/app.git",
        "https://github.com/octo/app",
        "https://github.com/octo/app/",
        "https://user@github.com/octo/app.git",
        "http://github.com/octo/app",
        "git@github.com:octo/app.git",
        "git@github.com:octo/app",
        "github.com:octo/app.git",
        "ssh://git@github.com/octo/app.git",
        "ssh://git@github.com:22/octo/app.git",
        "ssh://git@ssh.github.com:443/octo/app.git",
        "git://github.com/octo/app.git",
        "  https://GitHub.com/octo/app.git\n",
    ],
)
def test_a_github_remote_gives_its_repository(remote):
    assert git.github_repo(remote) == "octo/app"


def test_dots_and_dashes_in_a_repository_name_stay():
    assert git.github_repo("git@github.com:my-org/site.github.io.git") == "my-org/site.github.io"


@pytest.mark.parametrize(
    "remote",
    [
        None,
        "",
        "/tmp/origin.git",
        "git@gitlab.com:octo/app.git",
        "https://bitbucket.org/octo/app.git",
        "https://github.com.evil.com/octo/app.git",
        "https://notgithub.com/octo/app",
        "https://github.com/octo",
        "https://github.com/octo/app/tree/main",
    ],
)
def test_other_remotes_have_no_github_repository(remote):
    assert git.github_repo(remote) is None
