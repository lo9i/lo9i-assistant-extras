"""The user's images, each with its versions: the image as it came, and one more for each edit. The files are in the
data folder as images/<image id>/<version>.<extension>, beside draft.png, what the page keeps of changes not saved. The file an image was added from is never touched."""

import io
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

from . import db, files
from .files import ImageError, NotFound, Opened

MAX_NAME = 120
_THUMB = 160


@dataclass(frozen=True)
class Version:
    image_id: int
    number: int
    file: str
    format: str
    width: int
    height: int
    bytes: int
    made_by: str
    created_at: str

    @property
    def path(self) -> Path:
        return _folder(self.image_id) / self.file

    @property
    def media_type(self) -> str:
        return files.MEDIA_TYPES[self.format]


@dataclass(frozen=True)
class Item:
    """An image of the library, with its versions from the first to the latest."""

    id: int
    name: str
    created_at: str
    updated_at: str
    versions: tuple[Version, ...]

    @property
    def latest(self) -> Version:
        return self.versions[-1]

    @property
    def page_path(self) -> str:
        """Its place on the plugin's page."""
        return f"images/{self.id}"

    def version(self, number: int | None) -> Version:
        if number is None:
            return self.latest
        for version in self.versions:
            if version.number == number:
                return version
        raise NotFound(f"image {self.id} has no version {number}", "gone")

    def file_name(self, version: Version) -> str:
        """What a download of it is called."""
        return f"{self.name}.{files.EXTENSIONS[version.format]}"


def _folder(image_id: int) -> Path:
    return db.folder() / "images" / str(image_id)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# --- Reading ---


def every(conn: sqlite3.Connection) -> list[Item]:
    """The images, the last changed first."""
    versions: dict[int, list[Version]] = {}
    for row in conn.execute("SELECT * FROM versions ORDER BY image_id, number"):
        versions.setdefault(row["image_id"], []).append(Version(**dict(row)))
    rows = conn.execute("SELECT * FROM images ORDER BY updated_at DESC, id DESC").fetchall()
    return [Item(**dict(row), versions=tuple(versions[row["id"]])) for row in rows if row["id"] in versions]


def get(conn: sqlite3.Connection, image_id: int) -> Item:
    row = conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
    found = conn.execute("SELECT * FROM versions WHERE image_id = ? ORDER BY number", (image_id,)).fetchall()
    if row is None or not found:
        raise NotFound(f"there's no image {image_id} in the library", "gone")
    return Item(**dict(row), versions=tuple(Version(**dict(v)) for v in found))


def stamp(conn: sqlite3.Connection) -> str:
    """Another one means something in the library changed."""
    changed = conn.execute("SELECT count(*), max(rowid), max(created_at) FROM versions").fetchone()
    images = conn.execute("SELECT count(*), max(id), max(updated_at) FROM images").fetchone()
    return "-".join(str(value) for value in (*images, *changed))


def summary(item: Item, version: Version | None = None) -> dict:
    """An image as the tools and the page get it."""
    version = version or item.latest
    return {
        "id": item.id,
        "name": item.name,
        "version": version.number,
        "path": str(version.path),
        "page_path": item.page_path,
        "format": version.format.lower(),
        "width": version.width,
        "height": version.height,
        "bytes": version.bytes,
        "updated_at": item.updated_at,
    }


def details(conn: sqlite3.Connection, item: Item) -> dict:
    """With what each version is, for the page's list of them, and its draft."""
    kept = ("number", "file", "format", "width", "height", "bytes", "made_by", "created_at")
    versions = [{k: v for k, v in asdict(version).items() if k in kept} for version in item.versions]
    draft = conn.execute("SELECT base, updated_at FROM drafts WHERE image_id = ?", (item.id,)).fetchone()
    return summary(item) | {"versions": versions, "draft": dict(draft) if draft else None}


# --- Adding and saving ---


def add(conn: sqlite3.Connection, data: bytes, name: str) -> Item:
    """A new image, its first version the file as it came."""
    opened = files.open_image(data)
    name = " ".join(Path(name).stem.split())[:MAX_NAME] or "image"
    now = _now()
    with conn:
        cursor = conn.execute("INSERT INTO images (name, created_at, updated_at) VALUES (?, ?, ?)", (name, now, now))
        image_id = int(cursor.lastrowid or 0)
        # One in a format this reads but doesn't write is kept as a PNG.
        if not _is(data, opened.format):
            data = files.encode(opened.picture, opened.format)
        _write(conn, image_id, 1, data, opened.picture.size, opened.format, "original")
    return get(conn, image_id)


def _is(data: bytes, format: str) -> bool:
    with Image.open(io.BytesIO(data)) as image:
        return image.format == format


def save(
    conn: sqlite3.Connection, item: Item, picture: Image.Image, format: str, made_by: str, data: bytes | None = None
) -> Item:
    """One more version. A picture with transparency isn't written in a format that has none, unless `data`, its file
    already written, says so."""
    if data is None:
        if format in files.WITHOUT_TRANSPARENCY and files.see_through(picture):
            format = "PNG"
        data = files.encode(picture, format)
    with conn:
        # Takes the write lock before the number is read: the page and a tool may save at once.
        conn.execute("UPDATE images SET updated_at = ? WHERE id = ?", (_now(), item.id))
        last = conn.execute("SELECT max(number) FROM versions WHERE image_id = ?", (item.id,)).fetchone()[0]
        if last is None:
            raise NotFound(f"there's no image {item.id} in the library", "gone")
        _write(conn, item.id, last + 1, data, picture.size, format, made_by)
    return get(conn, item.id)


def _write(
    conn: sqlite3.Connection, image_id: int, number: int, data: bytes, size: tuple[int, int], format: str, made_by: str
) -> None:
    folder = _folder(image_id)
    folder.mkdir(parents=True, exist_ok=True)
    file = f"{number}.{files.EXTENSIONS[format]}"
    (folder / file).write_bytes(data)
    conn.execute(
        "INSERT INTO versions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (image_id, number, file, format, *size, len(data), made_by, _now()),
    )


def remove(conn: sqlite3.Connection, image_id: int) -> Item:
    item = get(conn, image_id)
    with conn:
        conn.execute("DELETE FROM images WHERE id = ?", (image_id,))
    shutil.rmtree(_folder(image_id), ignore_errors=True)
    return item


# --- What the page keeps for itself: changes not saved, and what was open ---


def draft_file(image_id: int) -> Path:
    return _folder(image_id) / "draft.png"


def keep_draft(conn: sqlite3.Connection, item: Item, base: int, data: bytes) -> None:
    """In place of the one before. One cut short on its way isn't an image, and leaves that one as it was."""
    files.open_image(data)
    item.version(base)
    new = draft_file(item.id).with_name("draft.new")
    new.write_bytes(data)
    with conn:
        conn.execute("INSERT OR REPLACE INTO drafts VALUES (?, ?, ?)", (item.id, base, _moment()))
        new.replace(draft_file(item.id))


def drop_draft(conn: sqlite3.Connection, image_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM drafts WHERE image_id = ?", (image_id,))
    draft_file(image_id).unlink(missing_ok=True)


def mark_opened(conn: sqlite3.Connection, item: Item) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO opened VALUES (?, ?)", (item.id, _moment()))


def forget_opened(conn: sqlite3.Connection) -> None:
    """The user closed the image: the page starts with none."""
    with conn:
        conn.execute("DELETE FROM opened")


def to_reopen(conn: sqlite3.Connection) -> int | None:
    """The image the page opens when it isn't told which: the one last drawn on without saving, else the last open."""
    row = (
        conn.execute("SELECT image_id FROM drafts ORDER BY updated_at DESC").fetchone()
        or conn.execute("SELECT image_id FROM opened ORDER BY opened_at DESC").fetchone()
    )
    return row["image_id"] if row else None


def _moment() -> str:
    """Finer than _now, to tell which came last."""
    return datetime.now(UTC).isoformat(timespec="microseconds")


def thumbnail(version: Version) -> Path:
    """A small copy of it for the page's list, made the first time."""
    small = version.path.with_name(f"{version.number}.thumb.webp")
    if not small.is_file():
        picture = open_version(version).picture
        picture.thumbnail((_THUMB, _THUMB))
        small.write_bytes(files.encode(picture, "WEBP", quality=80))
    return small


# --- What a tool was given ---


@contextmanager
def asked(conn: sqlite3.Connection, image: str) -> Iterator[tuple[Item, Version]]:
    """The image a tool is asked about: a path on this computer (one from outside the library is added to it, as it
    is), or one of the library, by its id, its page_path (images/12) or the path of any of its versions. One added here
    is taken out again when what was asked of it fails, so trying again doesn't leave copies."""
    found = _in_library(conn, image.strip())
    if found:
        yield found
        return
    path = Path(image.strip()).expanduser().resolve()
    if not path.is_file():
        raise NotFound(f"there's no file at {path}")
    item = add(conn, path.read_bytes(), path.name)
    try:
        yield item, item.latest
    except BaseException:
        remove(conn, item.id)
        raise


def _in_library(conn: sqlite3.Connection, image: str) -> tuple[Item, Version] | None:
    """None for a path outside it."""
    by_id = image.removeprefix("images/")
    if by_id.isdecimal():
        item = get(conn, int(by_id))
        return item, item.latest
    path = Path(image).expanduser()
    if not path.is_absolute():
        raise ImageError(f"give the image's full path, or its id in the library: {image!r}")
    path = path.resolve()
    if not path.is_relative_to((db.folder() / "images").resolve()):
        return None
    if path.parent.name.isdecimal():
        item = get(conn, int(path.parent.name))
        for version in item.versions:
            if version.file == path.name:
                return item, version
    raise NotFound(f"there's no image of the library at {path}")


def open_version(version: Version) -> Opened:
    try:
        return files.open_image(version.path)
    except FileNotFoundError:
        raise NotFound(f"the file of version {version.number} is gone: {version.path}", "gone") from None
