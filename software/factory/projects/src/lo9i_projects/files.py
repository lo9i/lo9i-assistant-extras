"""A project's files for the page's editor (web/files.py): a folder's entries, a file's text, saving it.

Only inside the project's folder, and only what the tree shows: .git, node_modules, .venv and what git ignores are
refused as they're hidden, whichever way a path gets there (another case, a link). Saving goes to a file that's there
and still as it was read (`version`, a hash of its content), and replaces it whole or not at all."""

import contextlib
import hashlib
import os
import stat
import subprocess
import tempfile
import threading
from pathlib import Path

HIDDEN = {".git", "node_modules", ".venv"}
# The largest file the editor opens or saves.
MAX_BYTES = 1_000_000

# One save at a time, so two of the same version can't both find it unchanged.
_saving = threading.Lock()


class FileError(ValueError):
    """A file the page can't show or save; `key` names the page's text for it (web/texts.py), `status` its answer's."""

    def __init__(self, key: str, status: int) -> None:
        super().__init__(key)
        self.key, self.status = key, status


def _refused() -> FileError:
    return FileError("file_refused", 403)


def _hidden(name: str) -> bool:
    return name.casefold() in HIDDEN  # macOS finds .GIT too


def _ignored(folder: Path, names: list[str]) -> set[str]:
    """Those of `names`, in `folder`, that git ignores; none outside a repository. Raises FileError if git can't say."""
    if not names:
        return set()
    # From the folder itself, so a repository inside the project answers for its own; ./ so no name is read as a
    # pattern of git's (":(top)").
    asked = "".join(f"./{name}\0" for name in names)
    try:
        done = subprocess.run(
            ["git", "-C", str(folder), "check-ignore", "-z", "--stdin"],
            input=os.fsencode(asked),
            capture_output=True,
            timeout=30,
            env=os.environ | {"LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired):
        raise FileError("files_git_failed", 500) from None
    if done.returncode in (0, 1):  # 1: none of them
        return {name.removeprefix("./") for name in os.fsdecode(done.stdout).split("\0") if name}
    if b"not a git repository" in done.stderr:
        return set()
    raise FileError("files_git_failed", 500)


def _root(project: str) -> Path:
    try:
        return Path(project).resolve(strict=True)
    except (OSError, RuntimeError):
        raise FileError("file_gone", 404) from None


def _inside(root: Path, path: str) -> Path:
    """Where `path`, relative to the project's folder `root`, really is (links followed). Raises FileError when it's
    outside, hidden or ignored, or isn't there."""
    parts = path.split("/") if path else []
    if "\0" in path or any(part in ("", ".", "..") or _hidden(part) for part in parts):
        raise _refused()
    try:
        found = root.joinpath(*parts).resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError):
        raise FileError("file_gone", 404) from None
    except (OSError, RuntimeError):  # links in a circle, a name too long, no permission
        raise _refused() from None
    if not found.is_relative_to(root):
        raise _refused()
    folder = root
    # Each folder on the way: a repository inside an ignored folder doesn't know it's ignored.
    for part in found.relative_to(root).parts:
        if _hidden(part) or _ignored(folder, [part]):
            raise _refused()
        folder = folder / part
    return found


def entries(project: str, path: str = "") -> list[dict]:
    """What's in the folder `path` of the project ("" for its own), folders first: `name`, `path`, `folder`."""
    root = _root(project)
    folder = _inside(root, path)
    if not folder.is_dir():
        raise FileError("file_gone", 404)
    found = []
    try:
        with os.scandir(folder) as scan:
            for entry in scan:
                if _hidden(entry.name) or not _shown(root, entry):
                    continue
                found.append((entry.name, entry.is_dir()))
    except OSError:
        raise _refused() from None
    ignored = _ignored(folder, [name for name, _ in found])
    found = sorted((x for x in found if x[0] not in ignored), key=lambda x: (not x[1], x[0].casefold(), x[0]))
    return [{"name": name, "path": f"{path}/{name}" if path else name, "folder": is_dir} for name, is_dir in found]


def _shown(root: Path, entry: os.DirEntry) -> bool:
    """A folder or a file the page can name; a link only when it leads to something shown inside the project."""
    try:
        entry.name.encode()
        if entry.is_symlink():
            to = Path(entry.path).resolve(strict=True)
            if not to.is_relative_to(root) or any(_hidden(part) for part in to.relative_to(root).parts):
                return False
        return entry.is_dir() or entry.is_file()
    except (OSError, RuntimeError, UnicodeEncodeError):
        return False


def _read(file: Path) -> bytes:
    """A regular file's content, up to MAX_BYTES. Raises FileError."""
    try:
        # NONBLOCK: opening a pipe would wait for its other end.
        fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        raise FileError("file_gone", 404) from None
    except OSError:
        raise _refused() from None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise _refused()
    with os.fdopen(fd, "rb") as opened:
        data = opened.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise FileError("file_too_large", 413)
    return data


def _version(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read(project: str, path: str) -> dict:
    """The file's `text` and its `version`, to save it with. Raises FileError: refused, gone, too large, not text."""
    data = _read(_inside(_root(project), path))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise FileError("file_binary", 415) from None
    if "\0" in text:
        raise FileError("file_binary", 415)
    return {"text": text, "version": _version(data)}


def write(project: str, path: str, text: str, version: str) -> str:
    """Saves `text` in the file read as `version`; its new version. Raises FileError, with file_changed when it isn't as
    it was read any more (nothing is written then)."""
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError:  # half of a surrogate pair
        raise FileError("file_binary", 415) from None
    if len(data) > MAX_BYTES:
        raise FileError("file_too_large", 413)
    file = _inside(_root(project), path)
    with _saving:
        if _version(_read(file)) != version:
            raise FileError("file_changed", 409)
        # Replacing it needs only the folder's permission: a read-only file stays as it is.
        if not os.access(file, os.W_OK):
            raise FileError("file_read_only", 403)
        try:
            _replace(file, data, version)
        except OSError:
            raise FileError("file_not_saved", 500) from None
    return _version(data)


def _replace(file: Path, data: bytes, version: str) -> None:
    """Writes `data` beside `file` and puts it in its place, with its permissions."""
    fd, name = tempfile.mkstemp(prefix=f".{file.name[:50]}.", suffix=".tmp", dir=file.parent)
    try:
        with os.fdopen(fd, "wb") as made:
            made.write(data)
            made.flush()
            os.fchmod(made.fileno(), stat.S_IMODE(file.stat().st_mode))
            os.fsync(made.fileno())
        if _version(_read(file)) != version:  # changed while this was written
            raise FileError("file_changed", 409)
        os.replace(name, file)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name)
        raise
