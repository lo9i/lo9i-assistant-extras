"""The photos of a trip's places in its PDF (pdf.py): Wikidata's picture of each, from Wikimedia Commons, with who took it
and its license, which have to be said wherever it's shown; and the countries' flags. Each is kept in a file by the
database."""

import io
import os
import re
import sqlite3
import threading
from datetime import timedelta
from html import unescape
from pathlib import Path

from PIL import Image

from . import country, wiki
from .online import OnlineError, known, read, refresh

COMMONS = "https://commons.wikimedia.org/w/api.php"
LASTS = timedelta(days=30)
# Two of the widths Wikimedia keeps made: the one asked for, and the one that's read.
LARGE, SMALL = 1280, 330

_FLAG = "/P41"

_reading = threading.Lock()


def flag(item: str) -> str:
    """What to ask here for a country's flag, instead of its picture."""
    return item + _FLAG


def update(conn: sqlite3.Connection, items: list[str]) -> None:
    """Read those that aren't kept, one after another. Raises OnlineError."""
    # Two readings at once (the page's and a PDF asked for) would ask for the same.
    with _reading:
        items = list(dict.fromkeys(filter(None, items)))
        lacking = [i for i in items if known(conn, f"photo:{i}") is None]
        said = _about(lacking) if lacking else {}
        for item in items:
            # An item without one is kept too, so it isn't asked for each time.
            refresh(
                conn, f"photo:{item}", LASTS, lambda item=item: said[item] if item in said else _about([item])[item]
            )
            about = known(conn, f"photo:{item}")
            path = _path(about) if about else None
            if path and not path.exists():
                _save(about["url"].replace(f"/{LARGE}px-", f"/{SMALL}px-"), path)


def of(conn: sqlite3.Connection, item: str) -> dict | None:
    """A kept one: its file (`path`), `artist`, `license` and `page`."""
    about = known(conn, f"photo:{item}") if item else None
    path = _path(about) if about else None
    return about | {"path": path} if path and path.exists() else None


def _about(items: list[str]) -> dict[str, dict]:
    claims = wiki.entities([i.removesuffix(_FLAG) for i in items], "claims")
    files = {i: name for i in items if (name := _file(claims.get(i.removesuffix(_FLAG), {}), i.endswith(_FLAG)))}
    found: dict[str, dict] = {i: {} for i in items}
    if not files:
        return found
    params = {"action": "query", "format": "json", "formatversion": 2, "prop": "imageinfo", "iiprop": "url|extmetadata",
              "titles": "|".join(f"File:{name}" for name in dict.fromkeys(files.values())), "iiurlwidth": LARGE,
              "iiextmetadatafilter": "Artist|LicenseShortName"}  # fmt: skip
    pages = {p["title"]: p["imageinfo"][0] for p in wiki.get(COMMONS, params)["query"]["pages"] if p.get("imageinfo")}
    for item, name in files.items():
        info = pages.get(f"File:{name}")
        if info and (url := info.get("thumburl", "")).startswith("https://"):
            said = {k: _text(v["value"]) for k, v in info.get("extmetadata", {}).items()}
            found[item] = {
                "name": name, "url": url.split("?")[0], "page": info.get("descriptionurl", ""),
                "artist": said.get("Artist", ""), "license": said.get("LicenseShortName", ""),
            }  # fmt: skip
    return found


def _file(entity: dict, flag: bool = False) -> str:
    if flag:
        # Its flag now, not one it had.
        return next(iter(country._now(entity, "P41")), "").replace("_", " ")
    claims = (entity.get("claims") or {}).get("P18", ())
    named = [c["mainsnak"]["datavalue"]["value"] for c in claims if "datavalue" in c["mainsnak"]]
    return named[0].replace("_", " ") if named else ""


def _text(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", "", html)).split())[:80]


def _path(about: dict) -> Path:
    name = re.sub(r"\W+", "-", about["name"])[:80]
    return Path(os.environ["TRIPS_DB"]).parent / "photos" / f"{name}-{SMALL}.jpg"


def _save(url: str, path: Path) -> None:
    try:
        with Image.open(io.BytesIO(read(url).content)) as picture:
            # What's see-through (a flag that isn't a rectangle) is paper.
            picture = picture.convert("RGBA")
            picture = Image.alpha_composite(Image.new("RGBA", picture.size, "white"), picture).convert("RGB")
    except (OSError, Image.DecompressionBombError) as e:
        raise OnlineError(f"Couldn't read a photo: {type(e).__name__}") from None
    picture.thumbnail((SMALL, SMALL * 2))
    path.parent.mkdir(exist_ok=True)
    half = path.with_suffix(".part")
    picture.save(half, "JPEG", quality=86)
    half.replace(path)
