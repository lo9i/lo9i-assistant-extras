"""The photos of a trip's places in its PDF (pdf.py): Wikidata's picture of each, from Wikimedia Commons, with who took it
and its license, which have to be said wherever it's shown. Each is kept in a file by the database."""

import io
import os
import re
import sqlite3
import threading
from datetime import timedelta
from html import unescape
from pathlib import Path

from PIL import Image

from . import wiki
from .online import OnlineError, known, read, refresh

COMMONS = "https://commons.wikimedia.org/w/api.php"
LASTS = timedelta(days=30)
# Two of the widths Wikimedia keeps made: the cover's and a place's.
LARGE, SMALL = 1280, 330

_reading = threading.Lock()


def update(conn: sqlite3.Connection, items: list[str], cover: str = "") -> None:
    """Read those that aren't kept, one after another; `cover` in large too. Raises OnlineError."""
    # Two readings at once (the page's and a PDF asked for) would ask for the same.
    with _reading:
        items = list(dict.fromkeys(filter(None, [cover, *items])))
        lacking = [i for i in items if known(conn, f"photo:{i}") is None]
        said = _about(lacking) if lacking else {}
        for item in items:
            # An item without one is kept too, so it isn't asked for each time.
            refresh(
                conn, f"photo:{item}", LASTS, lambda item=item: said[item] if item in said else _about([item])[item]
            )
            about = known(conn, f"photo:{item}")
            for width in (SMALL, LARGE) if item == cover else (SMALL,):
                path = _path(about, width) if about else None
                if path and not path.exists():
                    _save(about["url"].replace(f"/{LARGE}px-", f"/{width}px-"), path, width)


def of(conn: sqlite3.Connection, item: str, large: bool = False) -> dict | None:
    """A kept one: its file (`path`), `artist`, `license` and `page`."""
    about = known(conn, f"photo:{item}") if item else None
    path = _path(about, LARGE if large else SMALL) if about else None
    return about | {"path": path} if path and path.exists() else None


def _about(items: list[str]) -> dict[str, dict]:
    claims = wiki.entities(items, "claims")
    files = {i: name for i in items if (name := _file(claims.get(i, {})))}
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


def _file(entity: dict) -> str:
    claims = (entity.get("claims") or {}).get("P18", ())
    named = [c["mainsnak"]["datavalue"]["value"] for c in claims if "datavalue" in c["mainsnak"]]
    return named[0].replace("_", " ") if named else ""


def _text(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", "", html)).split())[:80]


def _path(about: dict, width: int) -> Path:
    name = re.sub(r"\W+", "-", about["name"])[:80]
    return Path(os.environ["TRIPS_DB"]).parent / "photos" / f"{name}-{width}.jpg"


def _save(url: str, path: Path, width: int) -> None:
    try:
        with Image.open(io.BytesIO(read(url).content)) as picture:
            picture = picture.convert("RGB")
    except (OSError, Image.DecompressionBombError) as e:
        raise OnlineError(f"Couldn't read a photo: {type(e).__name__}") from None
    picture.thumbnail((width, width * 2))
    path.parent.mkdir(exist_ok=True)
    half = path.with_suffix(".part")
    picture.save(half, "JPEG", quality=86)
    half.replace(path)
