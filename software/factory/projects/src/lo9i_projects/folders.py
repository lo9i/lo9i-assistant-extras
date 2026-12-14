"""New projects' folders. Folders are picked in lo9i's own folder picker (the page asks lo9i's web app for one, a
lo9i:pick-folder message, base.html), so this only checks what comes back and makes a new project's folder."""

import shutil
from pathlib import Path

from . import git

# Where a new project goes unless another folder is picked, inside the home folder, when it's there.
START = "projects"


class FolderError(ValueError):
    """A folder the page can't use or create; `key` names the page's text for it (texts.py)."""

    def __init__(self, key: str, **values: str) -> None:
        super().__init__(key)
        self.key, self.values = key, values


def home() -> Path:
    return Path.home().resolve()


def start() -> str:
    """~/projects, or the home folder without one."""
    there = home() / START
    return str(there if there.is_dir() else home())


def existing(path: str) -> Path:
    """`path` (~ works) as an existing folder given by its full path. Raises FolderError."""
    folder = Path(path).expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        raise FolderError("no_folder", path=path or "''")
    return folder.resolve()


def is_repo(folder: Path) -> bool:
    return (folder / ".git").exists()


def repo(path: str) -> Path:
    """`path` as a git repository's folder. Raises FolderError."""
    folder = existing(path)
    if not is_repo(folder):
        raise FolderError("not_repo", path=str(folder))
    return folder


def create_repo(parent: str, name: str) -> str:
    """Makes <parent>/<name> and runs git init in it; its path. Raises FolderError: a name that isn't one
    folder's, a parent that isn't a folder, or one that's there already."""
    name = name.strip()
    if not name or "/" in name or name.startswith("."):
        raise FolderError("bad_name")
    target = existing(parent) / name
    if target.exists():
        raise FolderError("exists", path=str(target))
    target.mkdir()
    try:
        git.init(str(target))
    except git.GitError:
        shutil.rmtree(target)  # only what was just made here
        raise
    return str(target)
