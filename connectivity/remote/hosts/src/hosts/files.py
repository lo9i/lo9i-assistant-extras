"""Files on this Mac and on a host, for the Files panel beside a host's terminal (web/app.py) and the list_files and
copy_files tools (mcp_server.py): listing a folder, making, renaming and deleting, and copying files and folders, with
their contents, from one side to the other.

The host is reached with SFTP over the plugin's own ssh (connect.py): `ssh -s host sftp`, with the config written
for the connection, the host's key or password and the user's agent and known hosts, as its terminal is. Its
standard input and output are one end of a socket pair; paramiko's SFTP client speaks the protocol over the other.
Nothing is written to ~/.ssh and no key is copied anywhere.

Files are copied a piece at a time, never whole in memory, to a hidden name beside where they go and renamed into
place once complete, so a copy that fails or is cancelled never leaves half a file under the real name, nor
destroys the one it was replacing. Folders are copied with everything in them; a link inside one is copied as the
file it points to, and one to a folder is skipped (it could point back up the tree). Paths are text (UTF-8 on the
host), so spaces and any letters are fine; nothing goes through a shell.
"""

import asyncio
import contextlib
import errno
import os
import posixpath
import select
import shutil
import socket
import stat
import subprocess
import threading
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from typing import IO, Any, Literal

import paramiko

from . import connect, ssh
from .errors import ConnectError

LOCAL, HOST = "local", "host"
Side = Literal["local", "host"]
# How much of a file is read and written at a time.
_CHUNK = 256 * 1024
# Reads asked of the host at once while downloading: enough to keep the line busy, at most this many chunks of
# 32 KiB waiting in memory.
_PREFETCH = 64
_PART = ".lo9i-part"
_SSH = ("-T", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3")


class FilesError(Exception):
    """What went wrong, in plain words, for the panel and the tools."""


class ConflictError(FilesError):
    def __init__(self, names: list[str]) -> None:
        listed = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
        super().__init__(f"Already there: {listed}.")
        self.names = names


class CopyCancelledError(FilesError):
    def __init__(self) -> None:
        super().__init__("Cancelled.")


@dataclass(frozen=True)
class Entry:
    name: str
    path: str
    folder: bool
    # Bytes; None for a folder.
    size: int | None
    # Seconds since 1970, as the side says.
    modified: float | None
    link: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "path": self.path, "folder": self.folder, "size": self.size,
            "modified": self.modified, "link": self.link,
        }  # fmt: skip


class Files(ABC):
    """One side's files. Every path given is resolved: "" or "~" is the home folder, a relative path is from it."""

    side: Side
    home: str

    def resolve(self, path: str) -> str:
        path = (path or "").strip()
        if "\x00" in path:
            raise FilesError("A path can't have a NUL character.")
        if path in ("", "~"):
            return self.home
        if path.startswith("~/"):
            path = posixpath.join(self.home, path[2:])
        elif not path.startswith("/"):
            path = posixpath.join(self.home, path)
        normal = posixpath.normpath(path)
        # normpath keeps a leading "//".
        return "/" + normal.lstrip("/")

    def list_folder(self, path: str) -> tuple[str, list[Entry]]:
        """The folder's path, resolved, and what's in it: folders first, then files, by name."""
        folder = self.resolve(path)
        try:
            found = [self._entry(folder, name, mode, size, mtime) for name, mode, size, mtime in self._scan(folder)]
        except OSError as e:
            raise FilesError(said(e, folder)) from None
        except UnicodeDecodeError:
            raise FilesError(f"A name in {folder} isn't UTF-8 text, so it can't be listed here.") from None
        found.sort(key=lambda e: (not e.folder, e.name.casefold(), e.name))
        return folder, found

    def _entry(self, folder: str, name: str, mode: int, size: int, mtime: float) -> Entry:
        path = posixpath.join(folder, name)
        if not stat.S_ISLNK(mode):
            return Entry(name, path, stat.S_ISDIR(mode), None if stat.S_ISDIR(mode) else size, mtime)
        try:
            mode, size, mtime = self._stat(path)
        except OSError:
            return Entry(name, path, False, None, mtime, link=True)
        return Entry(name, path, stat.S_ISDIR(mode), None if stat.S_ISDIR(mode) else size, mtime, link=True)

    def info(self, path: str) -> Entry | None:
        """The file or folder (a link followed), or None when there's nothing there."""
        path = self.resolve(path)
        try:
            mode, size, mtime = self._stat(path)
        except FileNotFoundError:
            return None
        except OSError as e:
            raise FilesError(said(e, path)) from None
        folder = stat.S_ISDIR(mode)
        return Entry(posixpath.basename(path) or "/", path, folder, None if folder else size, mtime)

    def make_folder(self, path: str) -> str:
        path = self.resolve(path)
        check_name(posixpath.basename(path))
        try:
            self._mkdir(path)
        except FileExistsError:
            raise FilesError(f"{posixpath.basename(path)} is there already.") from None
        except OSError as e:
            raise FilesError(said(e, path)) from None
        return path

    def rename(self, path: str, name: str) -> str:
        """Gives it a new name in the same folder; never replaces what has that name."""
        path = self.resolve(path)
        check_name(name)
        new = posixpath.join(posixpath.dirname(path), name)
        if new == path:
            return path
        if self._exists(new):
            raise FilesError(f"{name} is there already.")
        try:
            self._rename(path, new)
        except OSError as e:
            raise FilesError(said(e, path)) from None
        return new

    def delete(self, path: str) -> None:
        """A file, a link (not what it points to) or a folder with everything in it. Never the home folder or /."""
        path = self.resolve(path)
        if path in ("/", self.home) or posixpath.dirname(path) == "/":
            raise FilesError(f"{path} is too important to delete from here.")
        try:
            self._delete(path)
        except OSError as e:
            raise FilesError(said(e, path)) from None

    def _exists(self, path: str) -> bool:
        try:
            self._lstat(path)
        except FileNotFoundError:
            return False
        return True

    def _delete(self, path: str) -> None:
        mode = self._lstat(path)[0]
        if not stat.S_ISDIR(mode):
            self._unlink(path)
            return
        for name, child_mode, _, _ in self._scan(path):
            child = posixpath.join(path, name)
            if stat.S_ISDIR(child_mode):
                self._delete(child)
            else:
                self._unlink(child)
        self._rmdir(path)

    # What each side does. Modes, sizes and times are a stat's; `_scan` gives (name, mode, size, mtime) of what's in
    # a folder without following links.
    @abstractmethod
    def _scan(self, path: str) -> list[tuple[str, int, int, float]]: ...
    @abstractmethod
    def _stat(self, path: str) -> tuple[int, int, float]: ...
    @abstractmethod
    def _lstat(self, path: str) -> tuple[int, int, float]: ...
    @abstractmethod
    def _mkdir(self, path: str) -> None: ...
    @abstractmethod
    def _rename(self, path: str, new: str) -> None: ...
    @abstractmethod
    def _replace(self, path: str, new: str) -> None:
        """Renames, replacing a file the new name had."""

    @abstractmethod
    def _unlink(self, path: str) -> None: ...
    @abstractmethod
    def _rmdir(self, path: str) -> None: ...
    @abstractmethod
    def _reader(self, path: str, size: int) -> IO[bytes]: ...
    @abstractmethod
    def _writer(self, path: str) -> IO[bytes]: ...
    @abstractmethod
    def _finish(self, path: str, mode: int, mtime: float) -> None:
        """Gives a copied file its original's permissions and modified time, when the side lets it."""


class Local(Files):
    side: Side = LOCAL

    def __init__(self, home: str | None = None) -> None:
        self.home = home or os.path.expanduser("~")

    def _scan(self, path: str) -> list[tuple[str, int, int, float]]:
        found = []
        with os.scandir(path) as it:
            for e in it:
                try:
                    s = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                found.append((e.name, s.st_mode, s.st_size, s.st_mtime))
        return found

    def _stat(self, path: str) -> tuple[int, int, float]:
        s = os.stat(path)
        return s.st_mode, s.st_size, s.st_mtime

    def _lstat(self, path: str) -> tuple[int, int, float]:
        s = os.lstat(path)
        return s.st_mode, s.st_size, s.st_mtime

    def _mkdir(self, path: str) -> None:
        os.mkdir(path)

    def _rename(self, path: str, new: str) -> None:
        os.rename(path, new)

    def _replace(self, path: str, new: str) -> None:
        os.replace(path, new)

    def _unlink(self, path: str) -> None:
        os.unlink(path)

    def _rmdir(self, path: str) -> None:
        os.rmdir(path)

    def _delete(self, path: str) -> None:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.unlink(path)

    def _reader(self, path: str, size: int) -> IO[bytes]:
        return open(path, "rb")

    def _writer(self, path: str) -> IO[bytes]:
        return open(path, "xb")

    def _finish(self, path: str, mode: int, mtime: float) -> None:
        with contextlib.suppress(OSError):
            os.chmod(path, stat.S_IMODE(mode))
            os.utime(path, (mtime, mtime))


class Remote(Files):
    """A host's files over an SFTP connection that stays open until closed. One thread at a time."""

    side: Side = HOST

    def __init__(self, host: str, sftp: paramiko.SFTPClient, process: subprocess.Popen | None = None) -> None:
        self.host = host
        self.sftp = sftp
        self.process = process
        self.home = sftp.normalize(".")

    @classmethod
    def start(cls, host: str, command: list[str], env: dict[str, str]) -> "Remote":
        """Runs `command` (ssh's, for the SFTP subsystem) with one end of a socket pair as its input and output."""
        mine, theirs = socket.socketpair()
        mine = _Pipe(fileno=mine.detach())
        try:
            process = subprocess.Popen(
                command, stdin=theirs, stdout=theirs, stderr=subprocess.PIPE, env=env, start_new_session=True
            )
        except OSError as e:
            mine.close()
            raise FilesError(f"Couldn't start ssh: {e.strerror or e}.") from None
        finally:
            theirs.close()
        try:
            return cls(host, paramiko.SFTPClient(mine), process)
        except (paramiko.SSHException, EOFError, OSError) as e:
            mine.close()
            raise FilesError(f"Couldn't open {host}'s files: {_failure(process, e)}") from None

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.sftp.close()
        if self.process is not None:
            with contextlib.suppress(Exception):
                self.process.terminate()
                self.process.wait(5)
            if self.process.poll() is None:
                self.process.kill()
            if self.process.stderr is not None:
                self.process.stderr.close()

    @property
    def alive(self) -> bool:
        return self.process is None or self.process.poll() is None

    def _scan(self, path: str) -> list[tuple[str, int, int, float]]:
        return [(a.filename, a.st_mode or 0, a.st_size or 0, a.st_mtime or 0) for a in self.sftp.listdir_attr(path)]

    def _stat(self, path: str) -> tuple[int, int, float]:
        a = self.sftp.stat(path)
        return a.st_mode or 0, a.st_size or 0, a.st_mtime or 0

    def _lstat(self, path: str) -> tuple[int, int, float]:
        a = self.sftp.lstat(path)
        return a.st_mode or 0, a.st_size or 0, a.st_mtime or 0

    def _mkdir(self, path: str) -> None:
        if self._exists(path):
            raise FileExistsError(errno.EEXIST, "exists", path)
        self.sftp.mkdir(path)

    def _rename(self, path: str, new: str) -> None:
        self.sftp.rename(path, new)

    def _replace(self, path: str, new: str) -> None:
        try:
            self.sftp.posix_rename(path, new)
        except OSError:
            # A server without OpenSSH's posix-rename: plain SFTP rename won't replace.
            with contextlib.suppress(FileNotFoundError):
                self.sftp.remove(new)
            self.sftp.rename(path, new)

    def _unlink(self, path: str) -> None:
        self.sftp.remove(path)

    def _rmdir(self, path: str) -> None:
        self.sftp.rmdir(path)

    def _reader(self, path: str, size: int) -> IO[bytes]:
        f = self.sftp.open(path, "rb")
        f.prefetch(size, max_concurrent_requests=_PREFETCH)
        return f  # type: ignore[return-value]

    def _writer(self, path: str) -> IO[bytes]:
        f = self.sftp.open(path, "wbx")
        f.set_pipelined(True)
        return f  # type: ignore[return-value]

    def _finish(self, path: str, mode: int, mtime: float) -> None:
        with contextlib.suppress(OSError):
            self.sftp.chmod(path, stat.S_IMODE(mode))
            self.sftp.utime(path, (mtime, mtime))


class _Pipe(socket.socket):
    """ssh's end of the pipe, as paramiko's SFTP client uses a channel: by name in its log, and asking whether an
    answer is waiting while it writes ahead."""

    def get_name(self) -> str:
        return "sftp"

    def recv_ready(self) -> bool:
        return bool(select.select([self], [], [], 0)[0])


def check_name(name: str) -> None:
    if not name or name in (".", "..") or "/" in name or "\x00" in name:
        raise FilesError("A name can't be empty, . or .., or have a /.")
    if len(name.encode()) > 255:
        raise FilesError("That name is too long (at most 255 bytes).")


def said(e: OSError, path: str) -> str:
    """An error of either side, in plain words."""
    if isinstance(e, FileNotFoundError):
        return f"{path} isn't there."
    if isinstance(e, PermissionError):
        return f"No permission for {path}."
    if isinstance(e, NotADirectoryError):
        return f"{path} isn't a folder."
    if isinstance(e, IsADirectoryError):
        return f"{path} is a folder."
    if e.errno == errno.ENOTEMPTY:
        return f"{path} isn't empty."
    if e.errno == errno.ENOSPC:
        return f"No space left for {path}."
    if isinstance(e, socket.error) and str(e) == "Socket is closed":
        return "The connection to the host closed. Try again."
    text = e.strerror or str(e) or type(e).__name__
    return f"{path}: {text}"


def _failure(process: subprocess.Popen, error: Exception) -> str:
    """Why ssh's SFTP didn't open: what ssh said, in plain words."""
    try:
        _, err = process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        _, err = process.communicate()
    text = (err or b"").decode(errors="replace")
    lowered = text.lower()
    if "subsystem request failed" in lowered:
        return "its SSH server has no SFTP."
    if "garbage packet" in str(error).lower() or "packet too large" in str(error).lower():
        return "something in its shell's startup files prints text, which SFTP can't get past."
    return ssh.problem(text, None if text.strip() else "the connection closed before SFTP started.")


def _ssh_command(host: str, c: connect.Connection) -> list[str]:
    return ["ssh", *c.options, *c.unattended, *_SSH, "-s", "--", host, "sftp"]


@contextlib.asynccontextmanager
async def remote(host: str) -> AsyncIterator[Remote]:
    """The host's files, until the block ends. Raises FilesError when they can't be reached, UnknownHostError,
    LockedError."""
    try:
        async with connect.session(host) as c:
            r = await asyncio.to_thread(Remote.start, host, _ssh_command(host, c), os.environ | c.env)
            try:
                yield r
            finally:
                await asyncio.to_thread(r.close)
    except ConnectError as e:
        raise FilesError(str(e)) from None


# Copying.


@dataclass
class Progress:
    """How a copy goes, read by the panel while it runs in a thread of its own."""

    total_files: int = 0
    total_bytes: int = 0
    files: int = 0
    folders: int = 0
    bytes: int = 0
    current: str = ""
    # What wasn't copied, and why.
    skipped: list[str] = field(default_factory=list)
    cancel: threading.Event = field(default_factory=threading.Event)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_files": self.total_files, "total_bytes": self.total_bytes, "files": self.files,
            "folders": self.folders, "bytes": self.bytes, "current": self.current, "skipped": list(self.skipped),
        }  # fmt: skip


@dataclass(frozen=True)
class _Step:
    source: str
    target: str
    folder: bool
    size: int = 0
    mode: int = 0
    mtime: float = 0


def conflicts(source: Files, target: Files, paths: list[str], destination: str) -> list[str]:
    """The names of `paths` that `destination` has already."""
    folder = _destination(target, destination)
    names = [_name(source, p) for p in paths]
    return [n for n in names if target._exists(posixpath.join(folder, n))]


def copy(
    source: Files, target: Files, paths: list[str], destination: str, *, overwrite: bool = False,
    progress: Progress | None = None,
) -> Progress:  # fmt: skip
    """Copies the files and folders at `paths` on `source` into the folder `destination` on `target`, keeping their
    names. What's there already is a ConflictError unless `overwrite`, which replaces files and adds to folders
    (a file never replaces a folder, nor a folder a file). Raises FilesError, CopyCancelledError when cancelled."""
    progress = progress or Progress()
    if not paths:
        raise FilesError("Nothing to copy.")
    folder = _destination(target, destination)
    if not overwrite and (found := conflicts(source, target, paths, folder)):
        raise ConflictError(found)
    steps = list(_plan(source, paths, folder, progress))
    progress.total_files = sum(1 for s in steps if not s.folder)
    progress.total_bytes = sum(s.size for s in steps if not s.folder)
    for step in steps:
        if progress.cancel.is_set():
            raise CopyCancelledError()
        progress.current = step.target
        if step.folder:
            _copy_folder(target, step)
            progress.folders += 1
        else:
            _copy_file(source, target, step, progress)
            progress.files += 1
    progress.current = ""
    return progress


def _destination(target: Files, destination: str) -> str:
    entry = target.info(destination)
    if entry is None:
        raise FilesError(f"{target.resolve(destination)} isn't there.")
    if not entry.folder:
        raise FilesError(f"{entry.path} isn't a folder.")
    return entry.path


def _name(source: Files, path: str) -> str:
    name = posixpath.basename(source.resolve(path))
    if not name:
        raise FilesError("/ can't be copied whole: pick what's in it.")
    return name


def _plan(source: Files, paths: list[str], destination: str, progress: Progress) -> Iterator[_Step]:
    """Each folder to make and file to copy, in order: a folder before what's in it. What's picked is followed if it's
    a link; links inside folders are copied as their files, and skipped when they're folders."""
    for path in paths:
        name = _name(source, path)
        resolved = source.resolve(path)
        try:
            mode, size, mtime = source._stat(resolved)
        except OSError as e:
            raise FilesError(said(e, resolved)) from None
        yield from _walk(source, resolved, posixpath.join(destination, name), mode, size, mtime, progress)


def _walk(
    source: Files, path: str, target: str, mode: int, size: int, mtime: float, progress: Progress
) -> Iterator[_Step]:
    if stat.S_ISREG(mode):
        yield _Step(path, target, False, size, mode, mtime)
        return
    if not stat.S_ISDIR(mode):
        progress.skipped.append(f"{path} (not a file or folder)")
        return
    yield _Step(path, target, True, mode=mode)
    try:
        found = sorted(source._scan(path))
    except OSError as e:
        raise FilesError(said(e, path)) from None
    for name, child_mode, child_size, child_mtime in found:
        child, child_target = posixpath.join(path, name), posixpath.join(target, name)
        if stat.S_ISLNK(child_mode):
            try:
                child_mode, child_size, child_mtime = source._stat(child)
            except OSError:
                progress.skipped.append(f"{child} (a link to nothing)")
                continue
            if stat.S_ISDIR(child_mode):
                progress.skipped.append(f"{child} (a link to a folder)")
                continue
        yield from _walk(source, child, child_target, child_mode, child_size, child_mtime, progress)


def _copy_folder(target: Files, step: _Step) -> None:
    try:
        mode = target._lstat(step.target)[0]
    except FileNotFoundError:
        try:
            target._mkdir(step.target)
        except OSError as e:
            raise FilesError(said(e, step.target)) from None
        return
    except OSError as e:
        raise FilesError(said(e, step.target)) from None
    if not stat.S_ISDIR(mode):
        raise FilesError(f"{step.target} is a file there, so the folder can't go in its place.")


def _copy_file(source: Files, target: Files, step: _Step, progress: Progress) -> None:
    try:
        mode = target._lstat(step.target)[0]
    except FileNotFoundError:
        pass
    except OSError as e:
        raise FilesError(said(e, step.target)) from None
    else:
        if stat.S_ISDIR(mode):
            raise FilesError(f"{step.target} is a folder there, so the file can't go in its place.")
    part = posixpath.join(
        posixpath.dirname(step.target), f".{posixpath.basename(step.target)}.{uuid.uuid4().hex[:8]}{_PART}"
    )
    try:
        _stream(source, target, step, part, progress)
        target._finish(part, step.mode, step.mtime)
        target._replace(part, step.target)
    except BaseException as e:
        with contextlib.suppress(Exception):
            target._unlink(part)
        if isinstance(e, OSError):
            raise FilesError(said(e, step.target)) from None
        raise


def _stream(source: Files, target: Files, step: _Step, part: str, progress: Progress) -> None:
    """The file's bytes into `part`, a chunk at a time. A problem reading is said of the source."""
    try:
        reader = source._reader(step.source, step.size)
    except OSError as e:
        raise FilesError(said(e, step.source)) from None
    with reader, target._writer(part) as writer:
        while True:
            if progress.cancel.is_set():
                raise CopyCancelledError()
            try:
                chunk = reader.read(_CHUNK)
            except OSError as e:
                raise FilesError(said(e, step.source)) from None
            if not chunk:
                break
            writer.write(chunk)
            progress.bytes += len(chunk)


def sides(direction: str, local: Files, host: Files) -> tuple[Files, Files]:
    """(from, to) for a direction: upload is this Mac to the host, download the host to this Mac."""
    if direction == "upload":
        return local, host
    if direction == "download":
        return host, local
    raise FilesError("The direction is upload (this Mac to the host) or download (the host to this Mac).")


# The panel's connections and copies (web/app.py).

# What says the connection is gone, so it's opened again once.
_GONE = (EOFError, paramiko.SSHException, ConnectionError, BrokenPipeError)


@dataclass
class _Open:
    remote: Remote
    stack: contextlib.AsyncExitStack
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    closing: asyncio.TimerHandle | None = None


class Sessions:
    """Each host's files for the panel: one connection a host, opened when first used, used by one request at a
    time, and closed once nothing used it for `idle` seconds or when it's found gone (then opened again)."""

    def __init__(self, idle: float = 120, opener: Callable[[str], Any] = remote) -> None:
        self.idle = idle
        self.opener = opener
        self._open: dict[str, _Open] = {}
        self._opening: dict[str, asyncio.Lock] = {}

    async def run[T](self, host: str, call: Callable[[Remote], T]) -> T:
        """`call` with the host's files, in a thread. Raises FilesError."""
        for attempt in (1, 2):
            session = await self._session(host)
            async with session.lock:
                if not session.remote.alive:
                    await self._close(host, session)
                    continue
                try:
                    return await asyncio.to_thread(call, session.remote)
                except _GONE:
                    await self._close(host, session)
                    if attempt == 2:
                        raise FilesError(f"The connection to {host} closed. Try again.") from None
                except OSError as e:
                    if str(e) != "Socket is closed":
                        raise
                    await self._close(host, session)
                finally:
                    self._later(host, session)
        raise FilesError(f"The connection to {host} closed. Try again.")

    async def _session(self, host: str) -> _Open:
        async with self._opening.setdefault(host, asyncio.Lock()):
            if host not in self._open:
                stack = contextlib.AsyncExitStack()
                r = await stack.enter_async_context(self.opener(host))
                self._open[host] = _Open(r, stack)
            return self._open[host]

    def _later(self, host: str, session: _Open) -> None:
        if self._open.get(host) is not session:
            return
        if session.closing is not None:
            session.closing.cancel()
        loop = asyncio.get_running_loop()
        session.closing = loop.call_later(self.idle, lambda: loop.create_task(self._close(host, session)))

    async def _close(self, host: str, session: _Open) -> None:
        if self._open.get(host) is session:
            del self._open[host]
        if session.closing is not None:
            session.closing.cancel()
        with contextlib.suppress(Exception):
            await session.stack.aclose()

    async def close_all(self) -> None:
        for host, session in list(self._open.items()):
            await self._close(host, session)


@dataclass
class Job:
    id: str
    host: str
    direction: str
    paths: list[str]
    destination: str
    progress: Progress = field(default_factory=Progress)
    # running, done, failed or cancelled.
    state: str = "running"
    error: str = ""
    task: asyncio.Task | None = None
    finished: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "host": self.host, "direction": self.direction, "destination": self.destination,
            "state": self.state, "error": self.error, **self.progress.to_dict(),
        }  # fmt: skip


class Jobs:
    """The panel's copies: each on a connection of its own, so browsing goes on meanwhile; the finished ones are
    kept a while for the panel to show how they ended."""

    def __init__(self, opener: Callable[[str], Any] = remote, local: Callable[[], Files] = Local) -> None:
        self.opener = opener
        self.local = local
        self.jobs: dict[str, Job] = {}

    def start(self, host: str, direction: str, paths: list[str], destination: str, overwrite: bool) -> Job:
        self._forget()
        job = Job(uuid.uuid4().hex[:12], host, direction, list(paths), destination)
        job.task = asyncio.get_running_loop().create_task(self._run(job, overwrite))
        self.jobs[job.id] = job
        return job

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def cancel(self, job_id: str) -> Job | None:
        job = self.jobs.get(job_id)
        if job is not None:
            job.progress.cancel.set()
        return job

    async def _run(self, job: Job, overwrite: bool) -> None:
        try:
            async with self.opener(job.host) as r:
                source, target = sides(job.direction, self.local(), r)
                await asyncio.to_thread(
                    copy, source, target, job.paths, job.destination, overwrite=overwrite, progress=job.progress
                )
            job.state = "done"
        except CopyCancelledError:
            job.state = "cancelled"
        except FilesError as e:
            job.state, job.error = "failed", str(e)
        except Exception as e:  # The panel shows it rather than the copy hanging at "running".
            job.state, job.error = "failed", f"The copy stopped: {e}"
        finally:
            job.finished = time.monotonic()

    def _forget(self, keep_seconds: float = 600) -> None:
        now = time.monotonic()
        for job_id, job in list(self.jobs.items()):
            if job.finished is not None and now - job.finished > keep_seconds:
                del self.jobs[job_id]

    async def stop_all(self) -> None:
        for job in self.jobs.values():
            job.progress.cancel.set()
        tasks = [j.task for j in self.jobs.values() if j.task is not None and not j.task.done()]
        if tasks:
            await asyncio.wait(tasks, timeout=10)
