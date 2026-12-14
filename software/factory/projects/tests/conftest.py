"""Real git repositories in a temporary folder, and a database per test."""

import subprocess

import pytest

from lo9i_projects import store


def run(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def commit(repo, name, message):
    (repo / name).write_text(message)
    run(repo, "add", name)
    run(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", message)


@pytest.fixture
def repo(tmp_path):
    """A repository with one commit and origin set to a bare one it's in step with."""
    origin, repo = tmp_path / "origin.git", tmp_path / "app"
    run(tmp_path, "init", "-q", "--bare", str(origin))
    run(tmp_path, "init", "-q", "-b", "main", str(repo))
    commit(repo, "a.txt", "first")
    run(repo, "remote", "add", "origin", str(origin))
    run(repo, "push", "-qu", "origin", "main")
    return repo


@pytest.fixture
def conn():
    conn = store.connect(":memory:")
    yield conn
    conn.close()
