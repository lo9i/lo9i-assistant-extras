"""What git says about a project's folder."""

import subprocess


class GitError(RuntimeError):
    """git failed, or the folder isn't a repository."""


def _git(path: str, *args: str) -> str:
    try:
        done = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GitError(f"git {args[0]} failed: {e}") from None
    if done.returncode:
        raise GitError(done.stderr.strip() or f"git {args[0]} failed")
    return done.stdout


def remote(path: str) -> str | None:
    """origin's URL, or None without one (or outside a repository)."""
    try:
        return _git(path, "remote", "get-url", "origin").strip() or None
    except GitError:
        return None


def status(path: str) -> dict:
    """Branch, upstream, ahead/behind it, uncommitted changes and the last commit."""
    out = _git(path, "status", "--porcelain=v2", "--branch")
    headers = dict(line[2:].split(" ", 1) for line in out.splitlines() if line.startswith("# "))
    ahead = behind = None
    if ab := headers.get("branch.ab"):
        plus, minus = ab.split()
        ahead, behind = int(plus), -int(minus)
    head = headers.get("branch.head")
    try:
        sha, message, date = _git(path, "log", "-1", "--format=%H%x00%s%x00%cI").rstrip("\n").split("\0")
        last = {"hash": sha[:12], "message": message, "date": date}
    except GitError:  # no commits yet
        last = None
    return {
        "branch": None if head == "(detached)" else head,
        "upstream": headers.get("branch.upstream"),
        "ahead": ahead,
        "behind": behind,
        "uncommitted": sum(1 for line in out.splitlines() if line and not line.startswith("# ")),
        "last_commit": last,
    }


def init(path: str) -> None:
    """A new repository in `path`."""
    _git(path, "init", "-q")
