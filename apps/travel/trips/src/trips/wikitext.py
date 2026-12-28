"""What Wikivoyage's guides list, from their wikitext: for what to visit (sights.py) and its tours (tours.py)."""

import re

from .airports import plain

_LISTING = re.compile(r"\{\{\s*(?:see|do|ver|hacer|listing|listado)\s*\|", re.I)
_BOLD = re.compile(r"^\*+\s*'''(.+?)'''\s*[-–—:,.]*\s*(.*)$", re.M)


def sight(name: str, source: str, **more: object) -> dict:
    """One of the guide. `bold`: named in a text, not in a listing with its fields."""
    empty = {"description": "", "address": "", "lat": None, "lon": None, "osm": "", "wikidata": "", "listed": False,
             "bold": False, "category": "", "hours": "",
             "price": "", "free": False, "website": "", "summary": "", "url": "",
             "lang": "", "image": "", "photo": "", "top": False}  # fmt: skip
    return {"name": name, "source": source} | empty | more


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
            sight(
                name, "Wikivoyage", listed=True, description=said, **at,
                address=address if plain(town) in plain(address) else ", ".join(filter(None, (address, town))),
                wikidata=item if re.fullmatch(r"Q\d+", item) else "", website=link(fields.get("url", "")),
                hours=clean(fields.get("hours") or fields.get("horario") or ""),
                price=clean(fields.get("price") or fields.get("precio") or ""),
            )
        )  # fmt: skip
    for name, said in _BOLD.findall(rest):
        found.append(sight(clean(name), "Wikivoyage", listed=True, bold=True, description=clean(said), address=town))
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


def link(url: str) -> str:
    """Anyone writes them there: only an address of the web is a link."""
    return url if re.match(r"https?://[^\s\"<>]+$", url) else ""


def named(name: str) -> str:
    return re.sub(r"^(?:the|el|la|los|las)\s+", "", " ".join(re.findall(r"\w+", plain(name))))
