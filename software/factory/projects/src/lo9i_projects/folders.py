"""This Mac's folders, for the page's folder browser and its new projects. Only inside the user's home folder,
and never hidden ones (a name starting with a dot): the page lists, and creates, nothing else."""

import shutil
from dataclasses import dataclass
from pathlib import Path

from . import git

# Where the browser opens, inside the home folder, when it's there.
START = "projects"


class FolderError(ValueError):
    """A folder the browser can't show or create; `key` names the page's text for it (texts.py)."""

    def __init__(self, key: str, **values: str) -> None:
        super().__init__(key)
        self.key, self.values = key, values


@dataclass(frozen=True)
class Folder:
    name: str
    path: str
    repo: bool


@dataclass(frozen=True)
class Listing:
    path: str
    up: str | None  # its parent, None at the home folder
    repo: bool
    folders: list[Folder]


def home() -> Path:
    return Path.home().resolve()


def start() -> str:
    """~/projects, or the home folder without one."""
    there = home() / START
    return str(there if there.is_dir() else home())


def inside(path: str) -> Path:
    """`path` (~ works) as a folder in the home folder, none of it hidden. Raises FolderError."""
    root = home()
    folder = Path(path or start()).expanduser().resolve()
    if not folder.is_relative_to(root) or any(p.startswith(".") for p in folder.relative_to(root).parts):
        raise FolderError("outside_home")
    if not folder.is_dir():
        raise FolderError("no_folder", path=str(folder))
    return folder


def is_repo(folder: Path) -> bool:
    return (folder / ".git").exists()


def browse(path: str) -> Listing:
    """The folders in `path`, by name, without hidden ones; git repositories marked."""
    folder = inside(path)
    try:
        entries = [e for e in folder.iterdir() if not e.name.startswith(".") and e.is_dir()]
    except OSError:
        entries = []  # one the user can't read shows empty
    folders = [Folder(e.name, str(folder / e.name), is_repo(e)) for e in sorted(entries, key=lambda e: e.name.lower())]
    return Listing(str(folder), None if folder == home() else str(folder.parent), is_repo(folder), folders)


def create_repo(parent: str, name: str) -> str:
    """Makes <parent>/<name> and runs git init in it; its path. Raises FolderError: a name that isn't one
    folder's, or one that's there already."""
    name = name.strip()
    if not name or "/" in name or name.startswith("."):
        raise FolderError("bad_name")
    target = inside(parent) / name
    if target.exists():
        raise FolderError("exists", path=str(target))
    target.mkdir()
    try:
        git.init(str(target))
    except git.GitError:
        shutil.rmtree(target)  # only what was just made here
        raise
    return str(target)
