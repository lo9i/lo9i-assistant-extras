"""What to visit in a town of the trip, as a guide: what Wikivoyage lists or names under "See", and the attractions and
museums OpenStreetMap has near it, the best known first. Each with what Wikipedia says of it in the page's language and
its picture, its category, and its hours, price and website when they're known. Read before it's opened (view.py's
prepare), and kept."""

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
# How many are not to be missed, at most, and in how many Wikipedias (_fame) one is to be so.
TOP = 6
TOP_FAME = 8
# One Wikivoyage lists counts as this many Wikipedias more: a traveler chose it.
LISTED = 6
KINDS = "attraction|museum|viewpoint|gallery|zoo|aquarium|theme_park"

_SEE = re.compile(
    r"^==\s*(?:See|Ver|Qué ver)(?:\s+(?:and|y)\s+[^=]+)?\s*==[ \t]*$(.*?)(?=^==[^=]|\Z)", re.M | re.S | re.I
)
_LISTING = re.compile(r"\{\{\s*(?:see|do|ver|hacer|listing|listado)\s*\|", re.I)
_BOLD = re.compile(r"^\*+\s*'''(.+?)'''\s*[-–—:,.]*\s*(.*)$", re.M)
_ARTICLE = re.compile(r"\[\[:?w:(?:(?:es|en):)?([^|\]#]+)[^\]]*\]\]")

# What a name or a description says it is.
CATEGORIES = (
    ("museum", r"museo|museum|galeria|gallery|pinacoteca"),
    ("viewpoint", r"mirador|viewpoint|lookout|observation deck"),
    ("church", r"iglesia|catedral|basilica|santuario|templo|church|cathedral|sanctuary|temple|mosque|synagogue"),
    ("market", r"mercado|feria|market"),
    ("culture", r"teatro|centro cultural|anfiteatro|biblioteca|theatre|theater|cultural cent|opera|library"),
    ("park", r"parque|jardin|cerro|reserva|zona preservada|park|garden|hill|nature reserve"),
    ("beach", r"playa|balneario|beach"),
    ("square", r"plaza|square"),
    ("building", r"palacio|castillo|casa|casona|edific|torre|rascacielos|palace|castle|house|building|tower"),
    ("area", r"barrio|distrito|paseo|calle|neighbou?rhood|district|street"),
    ("monument", r"monumento a|estatua|escultura|fuente|memorial|statue|sculpture|fountain"),
)
_IS_A = re.compile(r"\b(?:es|fue|is|was)\s+(?:un|una|el|la|uno|a|an|the|one)\s+(\S+(?:\s+\S+)?)", re.I)
_TAGS = {
    "museum": "museum", "gallery": "museum", "viewpoint": "viewpoint", "zoo": "fun", "aquarium": "fun",
    "theme_park": "fun", "place_of_worship": "church", "marketplace": "market", "theatre": "culture",
    "arts_centre": "culture", "park": "park", "garden": "park", "peak": "park", "beach": "beach",
}  # fmt: skip

_reading = threading.Lock()


def of(conn: sqlite3.Connection, trip: dict, town: dict, lang: str, points: list[dict] = ()) -> list[dict] | None:
    """What's kept for a town, each with whether it's `saved` in the trip and how far it is (`km`) from the hotel there,
    by the map's `points`, or without one from the centre (`from_hotel`); None when it wasn't read yet."""
    found = known(conn, _key(town, lang))
    if found is None:
        return None
    centre = (town["lat"], town["lon"])
    hotels = [(p["lat"], p["lon"]) for p in points if p["kind"] == "hotel"]
    hotel = min((h for h in hotels if places.km(h, centre) <= FAR_KM), key=lambda h: places.km(h, centre), default=None)
    return [
        s | {
            "saved": _saved(trip, s),
            "km": None if s["lat"] is None else places.km((s["lat"], s["lon"]), hotel or centre),
            "from_hotel": hotel is not None,
        }
        for s in found["sights"]
    ]  # fmt: skip


def update(conn: sqlite3.Connection, town: dict, lang: str, again: bool = True) -> None:
    """Raises OnlineError when neither could be read. `again`: though it just failed, for who's waiting for it."""
    key = _key(town, lang)
    with _reading:
        before = known(conn, key)
        lasts = LASTS_IN_PART if before and before["in_part"] else LASTS
        if again:
            with conn:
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
    return f"guide:{lang}:{town['id']}"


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
        mapped = _in_openstreetmap(town, [s["wikidata"] for s in listed if s["wikidata"]])
    except OnlineError as e:
        failed.append(e)
    if len(failed) == 2:
        raise failed[0]
    try:
        sights = _put_together(town, lang, listed, mapped)
    except OnlineError as e:
        failed.append(e)
        sights = [s for s in listed + mapped if s["listed"] or s["wikidata"]]
    for s in sights:
        s["id"] = s["wikidata"] or s["osm"] or _named(s["name"])
        s["category"] = _category(s)
        del s["listed"]
    return {"sights": list({s["id"]: s for s in reversed(sights[:MOST])}.values())[::-1], "in_part": bool(failed)}


def _sight(name: str, source: str, **more: object) -> dict:
    empty = {"description": "", "address": "", "lat": None, "lon": None, "osm": "", "wikidata": "", "listed": False,
             "category": "", "hours": "", "price": "", "free": False, "website": "", "summary": "", "url": "",
             "lang": "", "image": "", "photo": "", "top": False}  # fmt: skip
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
        for s in found:
            # What it says is the summary until Wikipedia has more, in the language it's in.
            s |= {"summary": s["description"], "description": "", "lang": code}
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
                wikidata=item if re.fullmatch(r"Q\d+", item) else "", website=_link(fields.get("url", "")),
                hours=clean(fields.get("hours") or fields.get("horario") or ""),
                price=clean(fields.get("price") or fields.get("precio") or ""),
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


def _link(url: str) -> str:
    """Anyone writes them there: only an address of the web is a link."""
    return url if re.match(r"https?://[^\s\"<>]+$", url) else ""


def _in_openstreetmap(town: dict, listed: list[str]) -> list[dict]:
    """Those with something written about them, all its museums, and those of Wikidata's ids `listed` elsewhere."""
    near = f"nwr(around:{AROUND_M},{town['lat']:.5f},{town['lon']:.5f})[name]"
    wanted = [f'[wikidata][tourism~"^({KINDS})$"]', "[tourism=museum]", '[wikidata][leisure~"^(park|garden)$"]',
              '[wikidata][natural~"^(peak|beach)$"]', '[wikidata][historic~"^(monument|castle|ruins)$"]']  # fmt: skip
    if listed:
        wanted.append(f'[wikidata~"^({"|".join(listed[:60])})$"]')
    query = f"[out:json][timeout:15];({''.join(f'{near}{w};' for w in wanted)});out center tags 400;"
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
                wikidata=item if re.fullmatch(r"Q\d+", item) else "", hours=tags.get("opening_hours", ""),
                website=_link(tags.get("website") or tags.get("contact:website") or ""), price=tags.get("charge", ""),
                free=tags.get("fee") == "no",
                category=next((_TAGS[v] for k in ("tourism", "amenity", "leisure", "natural")
                               if (v := tags.get(k)) in _TAGS), ""),
            )
        )  # fmt: skip
    return sights


def _put_together(town: dict, lang: str, listed: list[dict], mapped: list[dict]) -> list[dict]:
    """Each once, with where it is and what it is, the best known first."""
    found: list[dict] = []
    for s in listed + mapped:
        same = next((f for f in found if _same(f, s)), None)
        if same is None:
            found.append(s)
            continue
        for k in ("lat", "lon", "osm", "wikidata", "category", "hours", "price", "free", "website"):
            same[k] = same[k] if same[k] not in (None, "", False) else s[k]
    items = wiki.entities([s["wikidata"] for s in found if s["wikidata"]], "sitelinks|descriptions")
    # A place with a guide of its own that's only named in this one is a district or another town.
    found = [s for s in found if s["listed"] or s["category"] or not _guided(items.get(s["wikidata"], {}))]
    centre = (town["lat"], town["lon"])
    fame = {id(s): _fame(items.get(s["wikidata"], {})) + LISTED * s["listed"] for s in found}
    # Some more than are shown: those too far, or that nobody says anything about, are still to be left out.
    found = sorted(found, key=lambda s: -fame[id(s)])[: MOST + 15]
    claims = wiki.entities([s["wikidata"] for s in found if s["wikidata"]], "claims")
    for s in found:
        at = wiki.located(claims.get(s["wikidata"], {}))
        if s["wikidata"] and s["source"] == "OpenStreetMap" and not (at and places.km(at, centre) <= FAR_KM):
            # In OpenStreetMap a mausoleum may say it's who's in it, and a garden its plant: that isn't about the place.
            s["wikidata"], fame[id(s)] = "", 0
    found.sort(key=lambda s: -fame[id(s)])
    _tell(found, items, claims, lang)
    found = [s for s in found if s["lat"] is None or places.km((s["lat"], s["lon"]), centre) <= FAR_KM]
    found = [s for s in found if s["listed"] or s["summary"] or s["image"] or s["hours"] or s["website"]]
    for s in found[:TOP]:
        s["top"] = fame[id(s)] >= TOP_FAME and bool(s["summary"])
    return found


def _fame(item: dict) -> int:
    return sum(site.endswith("wiki") and site != "commonswiki" for site in item.get("sitelinks") or ())


def _tell(found: list[dict], items: dict[str, dict], claims: dict[str, dict], lang: str) -> None:
    """What Wikipedia says of each and its picture, in the other language only when nothing's said in this one; and from
    Wikidata where it is, its few words and its picture, when there's none better."""
    for code in (lang, wiki.OTHER[lang]):
        title = {id(s): wiki.title(items.get(s["wikidata"], {}), f"{code}wiki") for s in found}
        lacking = [s for s in found if title[id(s)] and not (s["url"] and s["image"])]
        intros = wiki.intros(code, [title[id(s)] for s in lacking]) if lacking else {}
        for s in lacking:
            told = intros.get(title[id(s)], {})
            if told.get("summary") and not s["url"] and (code == lang or s["lang"] != lang or not s["summary"]):
                s |= {k: told[k] for k in ("summary", "url", "lang")}
            if told.get("image") and not s["image"]:
                s |= {k: told[k] for k in ("image", "photo")}
    for s in found:
        s["description"] = wiki.description(items.get(s["wikidata"], {}), lang)
        item = claims.get(s["wikidata"], {})
        if s["lat"] is None and (at := wiki.located(item)):
            s["lat"], s["lon"] = at
        if not s["image"]:
            s |= wiki.picture(item)


def _category(sight: dict) -> str:
    """By OpenStreetMap's tags, else by its name, by Wikidata's few words or by what its article starts saying it is."""
    named = _says(sight["name"])
    # Some churches are there as museums, and squares as parks.
    if sight["category"] and named not in ("church", "square"):
        return sight["category"]
    is_a = _IS_A.search(sight["summary"][:250])
    return named or _says(sight["description"]) or _says(is_a[1] if is_a else "") or "other"


def _says(text: str) -> str:
    """The category of the first of its words that has one: the "Palacio de Cerro Castillo" is a palace, not a hill."""
    found = [(m.start(), c) for c, words in CATEGORIES if (m := re.search(rf"\b(?:{words})", plain(text)))]
    return min(found, default=(0, ""))[1]


def _guided(item: dict) -> bool:
    return any(site.endswith("wikivoyage") for site in item.get("sitelinks") or ())


def _same(a: dict, b: dict) -> bool:
    if a["wikidata"] and b["wikidata"]:
        return a["wikidata"] == b["wikidata"]
    names = [_named(s["name"]).split() for s in (a, b)]
    if names[0] != names[1]:
        # "Museo Palacio Vergara" is the "Museo de Bellas Artes Palacio Vergara" at its door.
        few, many = sorted((set(n) for n in names), key=len)
        return (
            len(few) > 1 and few < many and None not in (a["lat"], b["lat"])
            and places.km((a["lat"], a["lon"]), (b["lat"], b["lon"])) < SAME_KM
        )  # fmt: skip
    return a["lat"] is None or b["lat"] is None or places.km((a["lat"], a["lon"]), (b["lat"], b["lon"])) < SAME_KM


def _named(name: str) -> str:
    return re.sub(r"^(?:the|el|la|los|las)\s+", "", " ".join(re.findall(r"\w+", plain(name))))
