"""What to visit in a town of the trip: what Wikivoyage lists or names under "See", and the attractions and museums
OpenStreetMap has near it, those most written about first. Read when it's opened, and kept."""

import re
import sqlite3
import threading
from datetime import timedelta

from . import places, service, wiki
from .airports import plain
from .online import OnlineError, known, read, refresh

OVERPASS = "https://overpass-api.de/api/interpreter"
LASTS = timedelta(days=30)
# When one of the sources couldn't be read.
LASTS_IN_PART = timedelta(hours=1)
AROUND_M = 6000
# Wikivoyage lists what's out of town too, and names in passing what's far away.
FAR_KM = 30
SAME_KM = 0.15
MOST = 30
KINDS = "attraction|museum|viewpoint|gallery|zoo|aquarium|theme_park"

_SEE = re.compile(
    r"^==\s*(?:See|Ver|Qué ver)(?:\s+(?:and|y)\s+[^=]+)?\s*==[ \t]*$(.*?)(?=^==[^=]|\Z)", re.M | re.S | re.I
)
_LISTING = re.compile(r"\{\{\s*(?:see|do|ver|hacer|listing|listado)\s*\|", re.I)
_BOLD = re.compile(r"^\*+\s*'''(.+?)'''\s*[-–—:,.]*\s*(.*)$", re.M)
_ARTICLE = re.compile(r"\[\[:?w:(?:(?:es|en):)?([^|\]#]+)[^\]]*\]\]")

_reading = threading.Lock()


def of(conn: sqlite3.Connection, trip: dict, town: dict, lang: str) -> list[dict] | None:
    """What's kept for a town, each with whether it's `saved` in the trip; None when it wasn't read yet."""
    found = known(conn, _key(town, lang))
    return None if found is None else [s | {"saved": _saved(trip, s)} for s in found["sights"]]


def update(conn: sqlite3.Connection, town: dict, lang: str) -> None:
    """Raises OnlineError when neither could be read."""
    key = _key(town, lang)
    with _reading:
        before = known(conn, key)
        lasts = LASTS_IN_PART if before and before["in_part"] else LASTS
        # Asked for by the user: one that just failed is tried again.
        conn.execute("DELETE FROM kept WHERE key = ?", (f"tried:{key}",))
        refresh(conn, key, lasts, lambda: find(town, lang))


def save(conn: sqlite3.Connection, trip: dict, town: dict, id: str, lang: str) -> None:
    """One of them as a saved place, where it is."""
    sight = next((s for s in of(conn, trip, town, lang) or () if s["id"] == id), None)
    if sight is None:
        raise service.NotFound(f"no {id!r} to visit in {town['name']}")
    if sight["saved"]:
        return
    at = (sight["lat"], sight["lon"]) if sight["lat"] is not None else _locate(conn, sight, town)
    lat, lon = at or (None, None)
    fields = {k: sight[k] for k in ("name", "address", "osm", "wikidata")}
    service.add_part(conn, "spots", trip["id"], kind="sight", notes="", lat=lat, lon=lon, **fields)


def _key(town: dict, lang: str) -> str:
    return f"sights:{lang}:{town['id']}"


def _saved(trip: dict, sight: dict) -> bool:
    return any(
        (sight["wikidata"] and s["wikidata"] == sight["wikidata"])
        or (sight["osm"] and s["osm"] == sight["osm"])
        or _named(s["name"]) == _named(sight["name"])
        for s in trip["spots"]
    )


def _locate(conn: sqlite3.Connection, sight: dict, town: dict) -> places.Point | None:
    """Of one Wikivoyage lists without saying where."""
    for text in dict.fromkeys((f"{sight['name']}, {town['name']}", sight["address"])):
        try:
            at = places.locate(conn, text)
        except OnlineError:
            # Saved all the same: the map looks for it later.
            return None
        if at and places.km(at, (town["lat"], town["lon"])) <= FAR_KM:
            return at
    return None


# --- Finding them ---


def find(town: dict, lang: str) -> dict:
    """`sights`, and whether they're `in_part`: without one of the sources, which couldn't be read."""
    failed, listed, mapped = [], [], []
    try:
        listed = _in_wikivoyage(town, lang)
    except OnlineError as e:
        failed.append(e)
    try:
        mapped = _in_openstreetmap(town)
    except OnlineError as e:
        failed.append(e)
    if len(failed) == 2:
        raise failed[0]
    try:
        sights = _put_together(town, lang, listed, mapped)
    except OnlineError as e:
        failed.append(e)
        sights = listed + mapped
    for s in sights:
        s["id"] = s["wikidata"] or s["osm"] or _named(s["name"])
        s.pop("listed", None)
    return {"sights": list({s["id"]: s for s in reversed(sights[:MOST])}.values())[::-1], "in_part": bool(failed)}


def _sight(name: str, source: str, **more: object) -> dict:
    empty = {"description": "", "address": "", "lat": None, "lon": None, "osm": "", "wikidata": "", "listed": False}
    return {"name": name, "source": source} | empty | more


def _in_wikivoyage(town: dict, lang: str) -> list[dict]:
    """From its guide in the language, or in the other one when there's none or it says nothing."""
    if not town["wikidata"]:
        return []
    links = wiki.entities([town["wikidata"]], "sitelinks").get(town["wikidata"], {}).get("sitelinks") or {}
    for code in (lang, wiki.OTHER[lang]):
        title = (links.get(f"{code}wikivoyage") or {}).get("title")
        section = _SEE.search(wiki.wikitext(code, title)) if title else None
        if not section:
            continue
        found, rest = listings(section[1], town["name"])
        # Guides of big cities tell about their sights in a text, with links to Wikipedia.
        names = [n.strip().replace("_", " ") for n in _ARTICLE.findall(rest)]
        for item in wiki.items(code, names) if names else ():
            if item["wikidata"] != town["wikidata"]:
                # Without what tells it from others by the same name: "Museo Fonck (Chile)".
                name = re.sub(r"\s*\([^)]*\)$", "", item["title"])
                where = {k: item[k] for k in ("wikidata", "lat", "lon")}
                found.append(_sight(name, "Wikivoyage", address=town["name"], **where))
        if found:
            return found
    return []


def listings(text: str, town: str) -> tuple[list[dict], str]:
    """What a "See" section lists: its listings, and the points that start with a name in bold; and the text without the
    listings."""
    found = []
    rest = text
    for start in _LISTING.finditer(text):
        whole = _template(text, start.start())
        rest = rest.replace(whole, "")
        fields = {}
        for part in _split(whole[2:-2])[1:]:
            key, _, value = part.partition("=")
            fields[key.strip().lower()] = value.strip()
        name = clean(fields.get("name") or fields.get("nombre") or "")
        if not name:
            continue
        lat, lon = fields.get("lat", ""), fields.get("long", "") or fields.get("lon", "")
        try:
            at = {"lat": float(lat), "lon": float(lon)}
        except ValueError:
            at = {}
        address = clean(fields.get("address") or fields.get("dirección") or fields.get("direccion") or "")
        item = fields.get("wikidata", "")
        said = clean(fields.get("content") or fields.get("descripción") or fields.get("descripcion") or "")
        found.append(
            _sight(
                name, "Wikivoyage", listed=True, description=said, **at,
                address=address if plain(town) in plain(address) else ", ".join(filter(None, (address, town))),
                wikidata=item if re.fullmatch(r"Q\d+", item) else "",
            )
        )  # fmt: skip
    for name, said in _BOLD.findall(rest):
        found.append(_sight(clean(name), "Wikivoyage", listed=True, description=clean(said), address=town))
    return found, rest


def _template(text: str, start: int) -> str:
    """The whole of the one that starts there, with those inside it."""
    depth = 0
    for mark in re.finditer(r"\{\{|\}\}", text[start:]):
        depth += 1 if mark[0] == "{{" else -1
        if depth == 0:
            return text[start : start + mark.end()]
    return text[start:] + "}}"


def _split(text: str) -> list[str]:
    """A template's parts, by the bars that aren't in a link or another template."""
    parts, depth, last = [], 0, 0
    for mark in re.finditer(r"\[\[|\]\]|\{\{|\}\}|\|", text):
        if mark[0] == "|" and depth == 0:
            parts.append(text[last : mark.start()])
            last = mark.end()
        elif mark[0] != "|":
            depth += 1 if mark[0] in ("[[", "{{") else -1
    return [*parts, text[last:]]


def clean(text: str) -> str:
    """Wikitext as plain text."""
    text = re.sub(r"<!--.*?-->|<ref[^>]*/>|<ref.*?</ref>|<[^>]+>", "", text, flags=re.S)
    while (less := re.sub(r"\{\{[^{}]*\}\}", "", text)) != text:
        text = less
    text = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[https?://\S+\s*([^\]]*)\]", r"\1", text)
    return " ".join(re.sub(r"'{2,}", "", text).replace("&nbsp;", " ").split())


def _in_openstreetmap(town: dict) -> list[dict]:
    """Those with something written about them, and the museums."""
    near = f"(around:{AROUND_M},{town['lat']:.5f},{town['lon']:.5f})[name]"
    query = (
        f'[out:json][timeout:15];(nwr{near}[wikidata][tourism~"^({KINDS})$"];nwr{near}[tourism=museum];);'
        "out center tags 200;"
    )
    try:
        found = read(OVERPASS, {"data": query}).json()["elements"]
    except (ValueError, KeyError) as e:
        raise OnlineError("Couldn't read OpenStreetMap's attractions") from e
    sights = []
    for e in found:
        tags, at = e["tags"], e.get("center") or e
        street = " ".join(filter(None, (tags.get("addr:street"), tags.get("addr:housenumber"))))
        item = tags.get("wikidata", "")
        sights.append(
            _sight(
                tags["name"], "OpenStreetMap", address=", ".join(filter(None, (street, town["name"]))),
                lat=at["lat"], lon=at["lon"], osm=f"{e['type'][0].upper()}{e['id']}",
                wikidata=item if re.fullmatch(r"Q\d+", item) else "",
            )
        )  # fmt: skip
    return sights


def _put_together(town: dict, lang: str, listed: list[dict], mapped: list[dict]) -> list[dict]:
    """Each once, with where it is and what it is; Wikivoyage's listings first, then the ones in more Wikipedias."""
    found: list[dict] = []
    for s in listed + mapped:
        same = next((f for f in found if _same(f, s)), None)
        if same is None:
            found.append(s)
            continue
        for k in ("lat", "lon", "osm", "wikidata", "description"):
            same[k] = same[k] if same[k] not in (None, "") else s[k]
    items = wiki.entities([s["wikidata"] for s in found if s["wikidata"]], "sitelinks|descriptions")
    lost = [s["wikidata"] for s in found if s["wikidata"] and s["lat"] is None]
    where = wiki.entities(lost, "claims") if lost else {}
    for s in found:
        item = items.get(s["wikidata"], {})
        s["description"] = s["description"] or wiki.description(item, lang)
        if s["lat"] is None and (at := wiki.located(where.get(s["wikidata"], {}))):
            s["lat"], s["lon"] = at
    # A place with a guide of its own that's only named in this one is a district or another town.
    found = [s for s in found if s["listed"] or s["osm"] or not _guided(items.get(s["wikidata"], {}))]
    centre = (town["lat"], town["lon"])
    found = [s for s in found if s["lat"] is None or places.km((s["lat"], s["lon"]), centre) <= FAR_KM]
    return sorted(
        found, key=lambda s: (not s["listed"], -len(items.get(s["wikidata"], {}).get("sitelinks") or ()))
    )  # fmt: skip


def _guided(item: dict) -> bool:
    return any(site.endswith("wikivoyage") for site in item.get("sitelinks") or ())


def _same(a: dict, b: dict) -> bool:
    if a["wikidata"] and b["wikidata"]:
        return a["wikidata"] == b["wikidata"]
    if _named(a["name"]) != _named(b["name"]):
        return False
    return a["lat"] is None or b["lat"] is None or places.km((a["lat"], a["lon"]), (b["lat"], b["lon"])) < SAME_KM


def _named(name: str) -> str:
    return re.sub(r"^(?:the|el|la|los|las)\s+", "", " ".join(re.findall(r"\w+", plain(name))))
