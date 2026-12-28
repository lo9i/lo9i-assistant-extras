"""Tours in a town of the trip, for its guide (sights.py): walks with a guide, visits and day trips, from what
Wikivoyage lists outside "See" and from the pages of the operators in OPERATORS. Only what they say, each with its link.

The sites that gather tours of others (GuruWalk, FREETOUR.com, Civitatis) don't let their contents be copied, so they
aren't read. An operator is added here once its robots.txt and terms were looked at."""

import re
import sqlite3
from datetime import timedelta
from html import unescape
from urllib.parse import quote

from . import places, wiki
from .airports import plain
from .online import OnlineError, known, read, refresh
from .wikitext import listings, named, sight

LASTS = timedelta(days=7)
# When one of the sources couldn't be read.
LASTS_IN_PART = timedelta(hours=1)
MOST = 12

# Its sitemap, and the cities it has tours in: the word its addresses have, the city's name and where it is.
TOURS4TIPS = "https://tours4tips.com/"
OPERATORS = (("santiago", "Santiago", (-33.4378, -70.6505)), ("valparaiso", "Valparaíso", (-33.0458, -71.6197)))

_SECTION = re.compile(r"^==\s*([^=].*?)\s*==[ \t]*$", re.M)
# Where a tour is a word in passing: a museum's audio guide, a bar for tourists.
_NOT_THERE = re.compile(
    r"(?:see|ver|que ver|eat|comer|drink|beber|sleep|dormir|alojamiento|buy|comprar"
    r"|stay safe|seguridad|connect|learn|aprender)\b"
)
_TOUR = re.compile(
    r"\btours?\b|hop.on|visitas? guiadas?|caminatas? guiadas?|paseos? guiados?|\bguided\b|excursi|day trip"
)
# A place named in bold is a day trip only when it's said to be: "a full tour of the hills" by bus isn't.
_DAY_TRIP = re.compile(r"day trip|excursi|(?:paseo|viaje) (?:de|por) (?:un|el) dia")
_TIPS = re.compile(r"pay.what|paga.lo.que|a voluntad|propina|\btips?\b|tip.based")
_META = r'<meta\s+(?:property|name)="{}"\s+content="([^"]*)"'
_DETAIL = re.compile(r'<h3 class="t4t-spec-subtitle">(.*?)</h3>\s*<p class="t4t-spec-text">(.*?)</p>', re.S)


def of(conn: sqlite3.Connection, town: dict, lang: str) -> list[dict] | None:
    """What's kept; None when it wasn't read yet."""
    found = known(conn, _key(town, lang))
    return None if found is None else found["tours"]


def update(conn: sqlite3.Connection, town: dict, lang: str) -> None:
    """A source that can't be read leaves what it gave before, and is read again soon."""
    key = _key(town, lang)
    before = known(conn, key) or {"tours": [], "in_part": False}
    lasts = LASTS_IN_PART if before["in_part"] else LASTS
    refresh(conn, key, lasts, lambda: find(conn, town, lang, before["tours"]))


def _key(town: dict, lang: str) -> str:
    return f"tours:{lang}:{town['id']}"


def find(conn: sqlite3.Connection, town: dict, lang: str, before: list[dict] = ()) -> dict:
    """`tours`, and whether they're `in_part`: without one of the sources, which couldn't be read."""
    found, in_part = [], False
    for source, ask in (("Tours4Tips", _in_tours4tips), ("Wikivoyage", _in_wikivoyage)):
        try:
            found += ask(conn, town, lang)
        except OnlineError:
            in_part = True
            found += [t for t in before if t["source"] == source]
    return {"tours": list({t["id"]: t for t in reversed(found)}.values())[::-1][:MOST], "in_part": in_part}


def _tour(name: str, source: str, **more: object) -> dict:
    """`meeting` is where it starts, as the source says it, and `address` the same for the map."""
    empty = {"category": "tour", "meeting": "", "minutes": 0, "around": False, "tips": False, "day_trip": False}
    return sight(name, source, **(empty | more))


# --- Wikivoyage ---


def _in_wikivoyage(conn: sqlite3.Connection, town: dict, lang: str) -> list[dict]:
    """From its guides in both languages, which list different ones; the page's first."""
    if not town["wikidata"]:
        return []
    item = wiki.entities([town["wikidata"]], "sitelinks").get(town["wikidata"], {})
    found = []
    for code in (lang, wiki.OTHER[lang]):
        if title := wiki.title(item, f"{code}wikivoyage"):
            found += _listed(wiki.wikitext(code, title), town["name"], code, title)
    return found


def _listed(text: str, town: str, lang: str, title: str) -> list[dict]:
    found = []
    # What's before the first section, then each one's name and text.
    parts = _SECTION.split(text)[1:]
    for section, said in zip(parts[::2], parts[1::2], strict=True):
        if _NOT_THERE.match(plain(section)):
            continue
        for s in listings(said, town)[0]:
            about = plain(f"{s['name']} {s['description']}")
            if not (_DAY_TRIP if s["bold"] else _TOUR).search(about):
                continue
            # Without an address, it has only the town. One it has may be its office: it isn't said to start there.
            address = s["address"] if s["address"] != town else ""
            found.append(
                _tour(
                    s["name"], "Wikivoyage", id=f"tour:{named(s['name'])}", summary=s["description"], lang=lang,
                    address=address, lat=s["lat"], lon=s["lon"], hours=s["hours"], price=s["price"],
                    website=s["website"], day_trip=s["bold"], tips=bool(_TIPS.search(plain(s["price"]))),
                    url=f"https://{lang}.wikivoyage.org/wiki/{quote(title.replace(' ', '_'))}"
                        f"#{quote(section.replace(' ', '_'))}",
                )
            )  # fmt: skip
    return found


# --- Tours4Tips ---


def _in_tours4tips(conn: sqlite3.Connection, town: dict, lang: str) -> list[dict]:
    """Its free walking tours in the cities near the town: from its sitemap, each one's page in the language."""
    near = [o for o in OPERATORS if places.km(o[2], (town["lat"], town["lon"])) <= places.TOWN_KM]
    if not near:
        return []
    pages = re.findall(
        rf"<loc>\s*{re.escape(TOURS4TIPS)}([\w-]+)/\s*</loc>", read(f"{TOURS4TIPS}page-sitemap.xml").text
    )
    found = []
    for word, city, centre in near:
        for page in pages:
            if word in page and "free-tour" in page:
                url = f"{TOURS4TIPS}{'es/' if lang == 'es' else ''}{page}/"
                if tour := _page(read(url).text, url, page, lang, city):
                    if at := _locate(conn, tour["address"], centre):
                        tour["lat"], tour["lon"] = at
                    found.append(tour)
    return found


def _page(html: str, url: str, page: str, lang: str, city: str) -> dict | None:
    """What its page says of the tour: its name, its summary and picture for who links it, and its details."""

    def meta(name: str) -> str:
        said = re.search(_META.format(name), html)
        return unescape(said[1]).strip() if said else ""

    name = re.split(r"\s*[:|]", meta("og:title"))[0]
    if not name:
        return None
    details = {_text(k).lower(): _text(v) for k, v in _DETAIL.findall(html)}
    price = details.get("precio") or details.get("price") or ""
    time = details.get("horario") or details.get("time") or ""
    where = details.get("punto de encuentro") or details.get("meeting point") or ""
    # "Punto de inicio: Plaza Sotomayor. Punto de término: ...": without where it says it starts, it isn't known.
    start = re.search(r"(?:Punto de inicio|Start Location):\s*(.+?)\.?\s*(?:Punto de|Finish|Distan|$)", where)
    meeting = start[1] if start else ""
    hours = [int(h) * 60 + int(m) for h, m in re.findall(r"\b(\d{1,2}):(\d{2})\b", time)[:2]]
    both = len(hours) == 2 and hours[1] > hours[0]
    image = meta("og:image")
    return _tour(
        name, "Tours4Tips", id=f"tour:{page}", summary=meta("description"), lang=lang, website=url, price=price,
        hours="–".join(f"{h // 60:02d}:{h % 60:02d}" for h in hours) if both else time,
        minutes=hours[1] - hours[0] if both else 0, around=bool(re.search(r"alrededor|around", time)),
        tips=bool(_TIPS.search(plain(price))), meeting=meeting,
        address=f"{meeting.split(',')[0]}, {city}" if meeting else "",
        image=image if image.startswith(TOURS4TIPS) else "",
    )  # fmt: skip


def _text(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())


def _locate(conn: sqlite3.Connection, address: str, centre: places.Point) -> places.Point | None:
    try:
        at = places.locate(conn, address) if address else None
    except OnlineError:
        # Without it for now: saving it looks for it again.
        return None
    return at if at and places.km(at, centre) <= places.TOWN_KM else None


def notes(tour: dict) -> str:
    """What's saved with it: when, how much and where it's booked."""
    return " · ".join(filter(None, (tour["hours"], tour["price"], tour["website"] or tour["url"])))
