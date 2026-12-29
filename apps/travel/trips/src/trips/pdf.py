"""A trip as a document to print or send: a map with each day's color, its flights as boarding
passes, its days with the places' photos, where they sleep, what's useful to know there and what to pack.

It has what `seen` picks of the trip, never its costs, notes or the travelers' documents. The page to share is made of
the same parts (webpage.py draws this same `story`), so what's changed here changes there; but the public link has no
confirmation codes: whoever has it sees it, and this goes only to who the user sends it to. What can't be read outside (photos, the
map) is left out, and the rest is still made. It's to be printed: nothing in it is filled with ink but the photos and
the map, which are small or pale, and the few small drawings of its head."""

import copy
import io
import logging
import math
import re
import sqlite3
import unicodedata
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from PIL import Image as Picture
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    KeepTogether,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from . import about, airports, country, pdf_map, photos, plugs, rates, view
from .online import OnlineError
from .service import ACTIVITIES, BY_LAND, RIDES
from .words import Words

log = logging.getLogger(__name__)

FONTS = Path(__file__).parent / "fonts"
REGULAR, SEMI, BOLD = "Inter-Regular", "Inter-SemiBold", "Inter-Bold"
# The three in one file: lo9i takes plugins of 100 files at most.
for _n, _name in enumerate((REGULAR, SEMI, BOLD)):
    pdfmetrics.registerFont(TTFont(_name, FONTS / "Inter.ttc", subfontIndex=_n))
_HAS = pdfmetrics.getFont(REGULAR).face.charToGlyph

PAGE_W, PAGE_H = A4
MARGIN, FOOT = 16 * mm, 17 * mm
WIDTH = PAGE_W - 2 * MARGIN
PASS, STUB = 57 * mm, 47 * mm
# A trip of more months than these has no calendar: it'd take a page.
MOST_MONTHS = 4
# On a phone (webpage.py) what's drawn is this wide, and a pass has its stub under it.
NARROW, SLIP = 90 * mm, 21 * mm
THUMB = (27 * mm, 19 * mm)
# A day with more than these is let go on to the next page, between two of them.
WHOLE_DAY = 5
# Airports this near (km) are the same city's: a flight back to one of them is the way home.
SAME_CITY = 100
IN_A_LINE = 115

INK, MUTED, FAINT, LINE = (HexColor(c) for c in ("#0f172a", "#526077", "#8592a6", "#d5dce6"))
BLUE, GREEN, PURPLE, ORANGE, AMBER, PINK = (
    HexColor(c) for c in ("#0284c7", "#15803d", "#7c3aed", "#c2620a", "#eab308", "#be185d")
)
# The days', the page's own for a light background (app.css's --day-0 and on).
DAYS = [HexColor(c) for c in ("#c026a8", "#0f8578", "#8a6a4a", "#3f55d8", "#5c8a0c", "#4a7d9c", "#8b34e0", "#5f6b24",
                              "#c65f97")]  # fmt: skip


def _style(name: str, size: float, font: str = REGULAR, color: Any = INK, lead: float = 1.36) -> ParagraphStyle:
    return ParagraphStyle(name, fontName=font, fontSize=size, leading=size * lead, textColor=color)


H2 = _style("h2", 14, BOLD)
NAME = _style("name", 10, SEMI)
TEXT = _style("text", 9)
SMALL = _style("small", 8, color=MUTED)
LABEL = _style("label", 7, color=FAINT)
CREDITS = _style("credits", 6.2, color=FAINT)


# --- What it says ---


def seen(trip: dict, days: list[dict], public: bool = False) -> dict:
    """What of the trip it has, picked one by one: a field added to it later isn't in it until it's added here. `days`
    is the page's (app.py's _timeline). `public`: without the codes, nor what each traveler needs to enter, which tells
    their nationality."""
    entry = ("time", "event", "kind", "title", "detail", "part", "id")
    times = (
        "from_airport",
        "to_airport",
        "from_place",
        "to_place",
        "start_date",
        "start_time",
        "end_date",
        "end_time",
        "minutes_in_air",
    )
    flight = ("provider", "flight_number", "confirmation_code", "from_airport", "to_airport", "start_date", "start_time",
              "end_date", "end_time", "minutes_in_air", "fare", "baggage", "checkin")  # fmt: skip
    stay = (
        "type",
        "provider",
        "address",
        "confirmation_code",
        "start_date",
        "start_time",
        "end_date",
        "end_time",
        "from_place",
        "to_place",
    )
    of = {
        k: trip[k] for k in ("name", "destination", "start_date", "end_date", "travelers", "phase", "weather", "entry")
    }
    out = of | {
        "flights": [{k: b[k] for k in flight} for b in trip["bookings"] if b["type"] == "flight"],
        "booked": [{k: b[k] for k in stay if k in b} for b in trip["bookings"] if b["type"] != "flight"],
        "days": [
            {k: d[k] for k in ("date", "number", "color")} | {"entries": [
                {k: e[k] for k in entry} | {"ride": e.get("ride") and {k: e["ride"][k] for k in times if k in e["ride"]}}
                for e in d["entries"]
            ]}
            for d in days
        ],
        "stays": [
            {k: s[k] for k in ("kind", "place", "nights", "start_date", "end_date", "nights_without_hotel", "country",
                               "home_country", "difference_minutes", "compared_to")}
            for s in trip["stays"]
        ],
        "about": {
            key: {k: told[k] for k in ("description", "summary", "hours", "type")} for key, told in trip["about"].items()
        },
        "packing": [{k: p[k] for k in ("item", "done")} for p in trip["packing"]],
        "calendar": view.calendar(trip, days),
    }  # fmt: skip
    if public:
        out["entry"] = []
        for b in out["flights"] + out["booked"]:
            del b["confirmation_code"]
    return out


def make(conn: sqlite3.Connection, trip: dict, found: dict, days: list[dict], t: Words) -> bytes:
    """`trip` and `found`, its map, as view.get gives them. Reads what's missing of the photos and the countries."""
    return _build(trip, t, told(conn, trip, found, days, t))


def told(
    conn: sqlite3.Connection, trip: dict, found: dict, days: list[dict], t: Words, public: bool = False
) -> list[Flowable]:
    """The trip's `story`, with what's outside of it read."""
    items, towns = prepare(conn, found, t.lang)
    pictures = {key: photo for key, item in items.items() if (photo := photos.of(conn, item))}
    home = next((s["home_country"] for s in trip["stays"] if s["home_country"]), None)
    facts = [c | {"dollar": rates.with_dollar(conn, c["money"])} for c in country.of(conn, towns, t.lang, home)]
    flags = {
        code: f for code, i in country.items(conn, towns, t.lang).items() if (f := photos.of(conn, photos.flag(i)))
    }
    return story(seen(trip, days, public), found, t, pictures, facts, flags)


def prepare(conn: sqlite3.Connection, found: dict, lang: str) -> tuple[dict[str, str], list[str]]:
    """Read what's missing of the photos, the countries and the rates. Wikidata's items of the
    map's places by their key, and of its towns."""
    items = {p["key"]: about.item(conn, p) for p in found["points"] if p["kind"] in about.KINDS}
    towns = [town["wikidata"] for town in about.towns(conn, found["points"]) if town["wikidata"]]
    planned = [i for key, i in items.items() if key.startswith(("itinerary/", "bookings/"))]
    for read in (
        lambda: photos.update(conn, planned),
        lambda: country.update(conn, towns, lang),
        lambda: photos.update(conn, [photos.flag(i) for i in country.items(conn, towns, lang).values()]),
        lambda: rates.update_now(conn),
    ):
        try:
            read()
        except OnlineError as e:
            log.warning("Reading what goes in a trip's PDF: %s", e)
    return items, towns


def story(trip: dict, found: dict, t: Words, pictures: dict[str, dict] | None = None,
          facts: list[dict] | None = None, flags: dict[str, dict] | None = None) -> list[Flowable]:  # fmt: skip
    """All it says, in order, for the PDF and the page. `trip` as `seen` gives it; `pictures` of its places, by their key (photos.of); `facts` of its countries, and their
    `flags` by their two-letter code."""
    pictures, facts = pictures or {}, facts or []
    out: list[Flowable] = [_Title(trip, t, flags or {}), _Summary(_numbers(trip, t)), Spacer(1, 6 * mm)]
    colors = {f"{e['part']}/{e['id']}": DAYS[d["color"] % len(DAYS)] for d in trip["days"] for e in d["entries"]}
    if shown := pdf_map.views(found, colors, t("flights")):
        try:
            out += [pdf_map.Maps(shown, WIDTH, plain), _Gap(1, 6 * mm)]
        except OnlineError:
            # Without internet it goes without its map.
            shown = []
    rides: list[Flowable] = [_Pass(f, t) for f in trip["flights"]]
    if rides := rides + [_booked(b, t, ORANGE) for b in trip["booked"] if b["type"] in RIDES]:
        out += _section(t("rides"), rides, 4 * mm)
    if any(d["entries"] for d in trip["days"]):
        out += _itinerary(trip, t, pictures)
    out += _stays(trip, t)
    if 0 < len(trip["calendar"]) <= MOST_MONTHS:
        out += _section(t("calendar"), [_Calendar(trip["calendar"], t)])
    out += _useful(trip, t, facts)
    if trip["packing"]:
        out += _section(t("packing"), _packing(trip["packing"]))
    planned = {f"{e['part']}/{e['id']}": e["title"] for d in trip["days"] for e in d["entries"]}
    used = [(planned[key], p) for key, p in pictures.items() if key in planned]
    used += [
        (p["name"].rsplit(".", 1)[0], p) for p in _shown_flags(trip, flags or {}) if p["license"] != "Public domain"
    ]
    out += [_Gap(1, 6 * mm), _p(_credits(t, used, bool(shown), bool(facts), bool(trip["weather"])), CREDITS)]
    return out


def _route(trip: dict) -> list[dict]:
    """The airports they go through until they're there, from where they leave: without the flight back home."""
    codes: list[str] = []
    for f in trip["flights"]:
        if f["from_airport"] and f["to_airport"]:
            codes += [c for c in (f["from_airport"], f["to_airport"]) if c != (codes or [""])[-1]]
    stops = [a | {"code": c} for c in codes if (a := airports.find(c))]
    if len(stops) > 2 and _apart(stops[0], stops[-1]) < SAME_CITY:
        stops.pop()
    # A trip of many flights is said by where it starts and ends.
    return stops if len(stops) <= 4 else [stops[0], stops[-1]]


def _apart(a: dict, b: dict) -> float:
    """In km, flat: enough for two that are near."""
    across = abs(a["lon"] - b["lon"]) % 360
    return 111 * math.hypot(a["lat"] - b["lat"], min(across, 360 - across) * math.cos(math.radians(a["lat"])))


def _shown_flags(trip: dict, flags: dict[str, dict]) -> list[dict]:
    return [flags[code] for code in dict.fromkeys(a["country"] for a in _route(trip)[1:]) if code in flags]


def _numbers(trip: dict, t: Words) -> list[tuple[str, str, str]]:
    """The trip in a few numbers, with what each is of (_Summary's icons) and what it says."""
    nights = t.nights(trip) or sum(s["nights"] for s in trip["stays"])
    entries = [e for d in trip["days"] for e in d["entries"] if e["part"] == "itinerary"]
    said = {
        "nights": t.count("nights", nights) if nights else "",
        "flights": t.count("summary_flights", len(trip["flights"])) if trip["flights"] else "",
        "plans": t.count("pdf_places", len(entries)) if entries else "",
    }
    out = [(kind, *s.split(" ", 1)) for kind, s in said.items() if s]
    if weather := list(trip["weather"].values()):
        low, high = min(w["low"] for w in weather), max(w["high"] for w in weather)
        out.append(("weather", f"{low}° – {high}°", t("pdf_usual") if weather[0]["usual"] else t("pdf_forecast")))
    return out


def _credits(t: Words, used: list[tuple[str, dict]], mapped: bool, facts: bool, weather: bool) -> str:
    """Whose the photos are, which their licenses ask to say, and where the rest comes from."""
    taken = dict.fromkeys(f"{title}: {', '.join(filter(None, (p['artist'], p['license'])))}" for title, p in used)
    said = [t("pdf_photos", who="; ".join(taken))] if taken else []
    said += [t("pdf_mapped")] if mapped else []
    said += [t("pdf_told")] if used or facts else []
    said += [t("pdf_weathered")] if weather else []
    return " ".join(said)


# --- Its parts ---


def _section(title: str, parts: list[Flowable], gap: float = 0) -> list[Flowable]:
    """The title is never left alone at the foot of a page, and no part is split."""
    head = [_p(title, H2), Spacer(1, 2.5 * mm)]
    rest = [KeepTogether([p, Spacer(1, gap)]) if gap else p for p in parts[1:]]
    return [KeepTogether([*head, parts[0], Spacer(1, gap)]), *rest, _Gap(1, 6 * mm - gap)]


def _itinerary(trip: dict, t: Words, pictures: dict[str, dict]) -> list[Flowable]:
    blocks: list[list[Flowable]] = []
    for day in trip["days"]:
        color = DAYS[day["color"] % len(DAYS)]
        rows: list[Flowable] = [_DayHead(day, trip["weather"].get(day["date"]), t, color)]
        rows += [_entry(e, trip, t, color, pictures) for e in day["entries"]]
        if not day["entries"]:
            rows.append(_Barred(_p(t("pdf_free_day"), SMALL), color))
        blocks.append(rows)
    out: list[Flowable] = []
    for n, rows in enumerate(blocks):
        title = [_p(t("itinerary"), H2), Spacer(1, 2.5 * mm)] if n == 0 else []
        # A long day goes on in the next page, but never its name without its first place.
        whole = len(rows) if len(rows) <= WHOLE_DAY + 1 else 2
        out += [KeepTogether([*title, *rows[:whole]]), *rows[whole:], _Gap(1, 4 * mm)]
    return [*out, _Gap(1, 2 * mm)]


def _entry(e: dict, trip: dict, t: Words, color: Any, pictures: dict[str, dict]) -> Flowable:
    key = f"{e['part']}/{e['id']}"
    told = trip["about"].get(key) or {}
    if e["ride"]:
        return _with_aside(_Thumb(None, e["kind"], color), [_p(e["title"], NAME), _legs(e["ride"], t, color)], color)
    what = _in_a_line(told) or t.osm_type(told.get("type", ""))
    if e["event"] == "activity":
        what = " · ".join(filter(None, (t(f"type_{e['kind']}"), what)))
    elif e["event"] != "place":
        what = t(e["event"])
    time = f'<font color="#{color.hexval()[2:]}">{escape(e["time"])}</font>  ' if e["time"] else ""
    said = [Paragraph(time + escape(plain(e["title"])), NAME)]
    if what:
        said.append(_p(_capital(what), SMALL))
    if hours := told.get("hours"):
        said.append(_p(_capital(t.hours(hours)), SMALL))
    # An address that starts with the place's own name says it once.
    first, _, rest = (e["detail"] or "").partition(", ")
    if where := rest if first.casefold() == e["title"].casefold() else e["detail"]:
        said.append(_p(where, SMALL))
    return _with_aside(_Thumb(pictures.get(key), e["kind"], color), said, color)


def _legs(flight: dict, t: Words, color: Any) -> Table:
    """When it leaves, how long it flies and when it arrives, side by side, each with what it is."""
    cells = [
        [
            _p(what, LABEL),
            Paragraph(f'<font name="{SEMI}" color="#{color.hexval()[2:]}">{_said(value)}</font>  {_said(where)}', TEXT),
        ]
        for what, value, where in t.legs(flight)
    ]
    table = _Row("legs", [cells], [46 * mm] * len(cells), hAlign="LEFT")
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 2 * mm), ("TOPPADDING", (0, 0), (-1, -1), 1 * mm),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))  # fmt: skip
    return table


def _with_aside(thumb: Flowable, said: list[Flowable], color: Any) -> Flowable:
    """A flight or a hotel has an icon where a place has its photo."""
    aside = THUMB[0] + 4 * mm
    table = _Row("aside", [[thumb, said]], [aside, WIDTH - 5 * mm - aside])
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 1.3 * mm),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 1.3 * mm)]))  # fmt: skip
    return _Barred(table, color)


def _in_a_line(told: dict) -> str:
    """What a place is: how its article starts, when that's short, else Wikidata's few words."""
    first = re.split(r"(?<=[^\W\d_]{3})\.\s", told.get("summary", ""), maxsplit=1)[0].strip()
    return f"{first.rstrip('.')}." if 0 < len(first) <= IN_A_LINE else told.get("description", "")


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _stays(trip: dict, t: Words) -> list[Flowable]:
    """What's booked but what moves them: where they sleep, with the nights that still have nowhere, and what they go to."""
    beds = [_booked(b, t, PURPLE) for b in trip["booked"] if b["type"] == "hotel"]
    if trip["phase"] != "past":
        for s in trip["stays"]:
            if s["kind"] == "place" and s["nights_without_hotel"]:
                nights = t("nights_no_hotel", nights=t.count("nights", s["nights_without_hotel"]))
                about = " · ".join((t.days(s["start_date"], s["end_date"]), nights))
                beds.append(_card([_p(s["place"], NAME), _p(about, SMALL)], None, LINE))
    beds += [_booked(b, t, PINK) for b in trip["booked"] if b["type"] in ACTIVITIES]
    return _section(t("bookings"), beds, 3 * mm) if beds else []


def _booked(b: dict, t: Words, color: Any) -> Flowable:
    nights = t.count("nights", t.nights(b)) if b["type"] == "hotel" and t.nights(b) else ""
    kind = t(f"type_{b['type']}") if b["type"] in ACTIVITIES else ""
    said = [_p(b["provider"], NAME), _p(" · ".join(filter(None, (kind, t.when(b), nights))), TEXT)]
    if b["type"] in BY_LAND:
        said = [_p(t.flight(b), NAME), _p(t.moment(b["start_date"]), TEXT), _legs(b, t, color)]
    if b["address"]:
        said.append(_p(b["address"], SMALL))
    code = b.get("confirmation_code") and [_p(t("code"), LABEL), _p(b["confirmation_code"], _style("code", 12, BOLD))]
    return _card(said, code, color)


def _card(said: list, aside: list | None, color: Any) -> Table:
    table = _Row("card", [["", said, aside or ""]], [1 * mm, WIDTH - 46 * mm, 45 * mm])
    table.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, LINE), ("BACKGROUND", (0, 0), (0, -1), color),
                               ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 4 * mm),
                               ("TOPPADDING", (0, 0), (-1, -1), 2.6 * mm),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 2.8 * mm)]))  # fmt: skip
    table.color = color
    return table


def _useful(trip: dict, t: Words, facts: list[dict]) -> list[Flowable]:
    parts: list[Flowable] = []
    dated = [d for d in trip["days"] if d["date"] in trip["weather"]]
    # A row of them for each week.
    parts += [
        _Weather(dated[n : n + 7], trip["weather"], t, 5 if len(dated) <= 5 else 7) for n in range(0, len(dated), 7)
    ]
    said: list[tuple[str, str | list[Flowable]]] = []
    for c in facts:
        of = f" · {c['name']}" if len(facts) > 1 else ""
        numbers = [f'{_said(e["for"])} <font name="{BOLD}">{_said(e["number"])}</font>'.strip() for e in c["emergency"]]
        said += [
            (t("pdf_emergency") + of, _capital(", ".join(numbers))),
            (t("pdf_currency") + of, _money(c, t)),
            (t("pdf_plugs") + of, _plugs(c, t)),
            (t("pdf_languages") + of, _said(", ".join(c["languages"]))),
        ]
    for s in trip["stays"]:
        if s["kind"] == "place" and s["difference_minutes"] is not None and s["country"] != s["home_country"]:
            of = f" · {s['place']}" if len(trip["stays"]) > 1 else ""
            said.append((t("pdf_time") + of, _said(t.difference(s["difference_minutes"], s["compared_to"]))))
    names = {c["code"]: c["name"] for c in facts}
    for n in trip["entry"]:
        said.append(
            (f"{t('pdf_entry')} · {n['traveler']}", _said(f"{names.get(n['country'], n['country'])}: {t.entry(n)}"))
        )
    rows = [
        [_p(label, _style("fact", 8, SEMI, MUTED)), Paragraph(_capital(it), TEXT) if isinstance(it, str) else it]
        for label, it in said
        if it
    ]
    if rows:
        table = _Row("facts", rows, [42 * mm, WIDTH - 42 * mm])
        table.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -2), 0.5, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                   ("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 2 * mm),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2 * mm)]))  # fmt: skip
        parts.append(table)
    if trip["entry"]:
        parts.append(_p(t("pdf_entry_source"), LABEL))
    return _section(t("pdf_useful"), parts, 3 * mm) if parts else []


def _money(c: dict, t: Words) -> list[Flowable]:
    """The currency, and how much it is in dollars and a dollar in it, with the day and whose the rate is."""
    out: list[Flowable] = [_p(_capital(c["currency"]), TEXT)] if c["currency"] else []
    if found := c.get("dollar"):
        one = f"1 USD = {t.number(round(found['rate'], 2))} {c['money']}"
        other = f"{t.number(found['amount'])} {c['money']} = {t.number(round(found['dollars'], 2))} USD"
        source = f'<a href="{rates.SOURCE_PAGE}">{rates.SOURCE}</a>'
        out.append(Paragraph(f'<font name="{SEMI}">{one}</font>  ·  <font name="{SEMI}">{other}</font>', TEXT))
        out.append(Paragraph(t("pdf_rate", day=t.day(found["day"]), source=source), LABEL))
    return out


def _plugs(c: dict, t: Words) -> list[Flowable]:
    """The mains, and each kind of socket: drawn, or its name when it's none of those with a letter."""
    power = " / ".join(
        f"{p['volts']:g} V" + (f" · {p['hertz']:g} Hz" if p["hertz"] else "") for p in c["power"]
    )  # fmt: skip
    drawn = [plugs.TYPES[p["item"]] for p in c["plugs"] if p["item"] in plugs.TYPES]
    others = ", ".join(p["name"] for p in c["plugs"] if p["item"] not in plugs.TYPES and p["name"])
    out: list[Flowable] = [_p(power, _style("power", 9, SEMI))] if power else []
    out += [_Sockets(sorted(drawn)[n : n + 4], t) for n in range(0, len(drawn), 4)]
    return [*out, _p(_capital(others), TEXT)] if others else out


def _packing(items: list[dict]) -> list[Flowable]:
    """Three columns, down each, to tick by hand; what's packed already is ticked."""
    rows = -(-len(items) // 3)
    cells = [[_Tick(items[r + c * rows]) if r + c * rows < len(items) else "" for c in range(3)] for r in range(rows)]
    # A row at a time, so a long list may go on in the next page.
    out: list[Flowable] = []
    for row in cells:
        table = _Row("ticks", [row], [WIDTH / 3] * 3)
        table.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))  # fmt: skip
        out.append(table)
    return out


# --- What's drawn ---


class _Gap(Spacer):
    """Room between two parts: none at the top of a page."""

    def wrap(self, *_: float) -> tuple[float, float]:
        frame = getattr(self, "_frame", None)
        return self.width, 0 if frame is not None and frame._atTop else self.height


class _Row(Table):
    """A table that says what it is (`kind`), for the page to lay it out its own way (webpage.py)."""

    def __init__(self, kind: str, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.kind = kind


class _Drawing(Flowable):
    """One that says its size and draws itself whole: it's never split between pages."""

    def __init__(self, height: float, width: float = WIDTH) -> None:
        super().__init__()
        self.width, self.height = width, height

    def wrap(self, *_: float) -> tuple[float, float]:
        return self.width, self.height

    def narrow(self) -> "_Drawing | None":
        """The same for a phone, when it would be too small there."""
        return None

    def _narrowed(self, height: float, width: float = NARROW) -> Any:
        other = copy.copy(self)
        other.width, other.height = width, height
        return other

    @property
    def tight(self) -> bool:
        return self.width <= NARROW

    def write(self, x: float, y: float, text: str, font: str = REGULAR, size: float = 8, color: Any = INK,
              most: float = 0, right: bool = False) -> float:  # fmt: skip
        """A line, cut to fit in `most`. Returns how wide it is."""
        text = plain(text)
        if most:
            text = _cut(text, font, size, most)
        self.canv.setFillColor(color)
        self.canv.setFont(font, size)
        (self.canv.drawRightString if right else self.canv.drawString)(x, y, text)
        return pdfmetrics.stringWidth(text, font, size)


class _Title(_Drawing):
    """The trip's name, where and when it is and who goes, with the way there beside, over a line of its days' colors."""

    FLAG = (6.6 * mm, 4.4 * mm)

    def __init__(self, trip: dict, t: Words, flags: dict[str, dict]) -> None:
        self.name, self.who = trip["name"], ", ".join(trip["travelers"])
        where = trip["destination"] or ""
        where = "" if where.casefold() in self.name.casefold() else where
        self.when = " · ".join(filter(None, (where, t.days(trip["start_date"], trip["end_date"]))))
        self.route, self.flags = _route(trip), flags
        self.colors = [DAYS[d["color"] % len(DAYS)] for d in trip["days"]] or [BLUE]
        # How far down its lines of text go; on a phone the way is under them.
        self.last = (17.8 if self.who or self.route else 13.2) * mm
        super().__init__(self.last + 5.2 * mm)

    def narrow(self) -> "_Title":
        self_ = self._narrowed(0)
        self_.last = (17.8 if self.who else 13.2) * mm
        self_.last += 12.2 * mm if self.route else 0
        self_.height = self_.last + 5.2 * mm
        return self_

    def draw(self) -> None:
        sizes = (24, 21, 18) if not self.tight else (24, 21, 18, 16, 14)
        size = next((s for s in sizes if pdfmetrics.stringWidth(plain(self.name), BOLD, s) <= self.width), 16)
        self.write(0, self.height - 7 * mm, self.name, BOLD, size, BLUE, most=self.width)
        wide = self._way(self.height - self.last + (4.2 if self.tight else 4.6) * mm) if self.route else 0
        most = self.width - (wide + 5 * mm if wide and not self.tight else 0)
        self.write(0, self.height - 13.2 * mm, self.when, SEMI, 10, most=most)
        self.write(0, self.height - 17.8 * mm, self.who, size=9, color=MUTED, most=most)
        each = self.width / len(self.colors)
        for n, color in enumerate(self.colors):
            self.canv.setFillColor(color)
            self.canv.rect(n * each, 2.2 * mm, each - (2 if n < len(self.colors) - 1 else 0), 1.4, stroke=0, fill=1)

    def _way(self, y: float) -> float:
        """The airports on a dashed line, each but the first with its country's flag. Returns how wide it is."""
        c, gap = self.canv, 2 * mm
        codes = [pdfmetrics.stringWidth(a["code"], BOLD, 12) for a in self.route]
        rest = sum(codes) + (len(codes) - 1) * (2 * gap + self.FLAG[0] + 1.5 * mm)
        line = (24 if len(self.route) == 2 else 13) * mm
        if self.tight:
            line = (self.width - rest) / max(1, len(codes) - 1)
        wide = rest + (len(codes) - 1) * line
        x = self.width - wide
        for n, (airport, code) in enumerate(zip(self.route, codes, strict=True)):
            if n:
                self._leg(x + gap, y + 1.5 * mm, line)
                x += line + 2 * gap
                self._flag(airport["country"], x, y - 0.7 * mm)
                x += self.FLAG[0] + 1.5 * mm
            self.write(x, y, airport["code"], BOLD, 12)
            # The city under it, in the room of its own: the first's goes on to its right, the others' to their left.
            city, most = airport["city"], code + line - gap
            self.write(x if n == 0 else x + code, y - 4.2 * mm, city, size=7, color=MUTED, most=most, right=n > 0)
            x += code
        c.setDash()
        return wide

    def _leg(self, x: float, y: float, wide: float) -> None:
        c, middle = self.canv, x + wide / 2
        c.setStrokeColor(BLUE)
        c.setLineWidth(1)
        c.setDash(3, 2.5)
        if wide > 22:
            c.line(x, y, middle - 8, y)
            c.line(middle + 8, y, x + wide, y)
        c.setDash()
        _plane(c, middle, y, 12, BLUE)

    def _flag(self, code: str, x: float, y: float) -> None:
        """The country's; without it, a pennant that says it's where they go."""
        c, (wide, high) = self.canv, self.FLAG
        if flag := self.flags.get(code):
            with Picture.open(flag["path"]) as picture:
                shape = picture.width / picture.height
            # Whole, whatever its shape.
            w, h = (wide, wide / shape) if shape > wide / high else (high * shape, high)
            left, low = x + (wide - w) / 2, y + (high - h) / 2
            c.drawImage(ImageReader(io.BytesIO(flag["path"].read_bytes())), left, low, w, h)
            c.setStrokeColor(LINE)
            c.setLineWidth(0.5)
            c.rect(left, low, w, h, stroke=1, fill=0)
            return
        c.setStrokeColor(ORANGE)
        c.setLineWidth(1.1)
        c.line(x + 4, y - 1, x + 4, y + high)
        c.setFillColor(ORANGE)
        _shape(c, [(0, 0), (1, -0.32), (0, -0.64)], x + 4, y + high, 11)


class _Summary(_Drawing):
    """The trip's numbers, each with its icon and a line of its color before it."""

    ICONS = {"nights": PURPLE, "flights": BLUE, "plans": DAYS[1], "weather": ORANGE}

    def __init__(self, numbers: list[tuple[str, str, str]]) -> None:
        super().__init__(11 * mm if numbers else 0)
        self.numbers = numbers

    def narrow(self) -> "_Summary":
        return self._narrowed((14 * ((len(self.numbers) + 1) // 2) - 3) * mm if self.numbers else 0)

    def draw(self) -> None:
        across = 2 if self.tight else len(self.numbers)
        for n in range(0, len(self.numbers), across):
            self.canv.saveState()
            self.canv.translate(0, self.height - 11 * mm - n / across * 14 * mm)
            self._row(self.numbers[n : n + across], self.width / across)
            self.canv.restoreState()

    def _row(self, numbers: list[tuple[str, str, str]], each: float) -> None:
        c = self.canv
        for n, (kind, number, what) in enumerate(numbers):
            x, color = n * each, self.ICONS[kind]
            if n:
                c.setStrokeColor(color, alpha=0.45)
                c.setLineWidth(0.8)
                c.line(x, 0.5 * mm, x, 10.5 * mm)
                c.setStrokeAlpha(1)
            left = x + (5 * mm if n else 0)
            self._icon(kind, left + 3 * mm, 5.6 * mm, color)
            left, most = left + 9 * mm, each - 16 * mm
            self.write(left, 5.4 * mm, number, BOLD, 14, most=most)
            self.write(left, 1.4 * mm, what[:1].upper() + what[1:], size=8, color=MUTED, most=most)

    def _icon(self, kind: str, x: float, y: float, color: Any) -> None:
        c = self.canv
        if kind == "nights":
            _moon(c, x, y, color)
        elif kind == "flights":
            _plane(c, x, y, 18, color)
        elif kind == "plans":
            pdf_map._pin(c, x, y - 8.4, color)
        else:
            _thermometer(c, x, y, color)


class _Sockets(_Drawing):
    """Up to four in a row, each with its letter and its standard."""

    SIDE = 13 * mm

    def __init__(self, kinds: list[tuple[str, str]], t: Words) -> None:
        super().__init__(self.SIDE + 2 * mm, WIDTH - 42 * mm)
        self.kinds, self.t = kinds, t

    def narrow(self) -> "_Sockets":
        return self._narrowed((self.SIDE + 2 * mm) * ((len(self.kinds) + 1) // 2))

    def draw(self) -> None:
        across = 2 if self.tight else 4
        for n in range(0, len(self.kinds), across):
            self.canv.saveState()
            self.canv.translate(0, self.height - (n // across + 1) * (self.SIDE + 2 * mm))
            self._row(self.kinds[n : n + across], self.width / across)
            self.canv.restoreState()

    def _row(self, kinds: list[tuple[str, str]], each: float) -> None:
        for n, (letter, standard) in enumerate(kinds):
            x, beside = n * each, n * each + self.SIDE + 2 * mm
            plugs.draw(self.canv, letter, x, 0, self.SIDE, white, FAINT, LINE, INK)
            most = each - self.SIDE - 3 * mm
            self.write(beside, 7.2 * mm, self.t("pdf_plug", letter=letter), SEMI, 9, most=most)
            self.write(beside, 3.6 * mm, standard, size=6.5, color=MUTED, most=most)


class _Pass(_Drawing):
    """A flight as its boarding pass, with a stub for its code."""

    def __init__(self, f: dict, t: Words) -> None:
        super().__init__(PASS)
        self.f, self.t = f, t

    def narrow(self) -> "_Pass":
        return self._narrowed(PASS + SLIP)

    def draw(self) -> None:
        f, t, c = self.f, self.t, self.canv
        band, low, tear = 9 * mm, SLIP if self.tight else 0, self.width - (0 if self.tight else STUB)
        c.setStrokeColor(HexColor("#a9b5c6"))
        c.setLineWidth(0.8)
        c.line(0, self.height - band, self.width, self.height - band)
        c.roundRect(0, 0, self.width, self.height, 7, stroke=1, fill=0)
        c.setDash(2, 2.5)
        if self.tight:
            c.line(3 * mm, low, self.width - 3 * mm, low)
            notches = [(0, low, 270), (self.width, low, 90)]
        else:
            c.line(tear, 3 * mm, tear, self.height - band - 3 * mm)
            notches = [(tear, 0, 0), (tear, self.height, 180)]
        c.setDash()
        # The notches where it's torn.
        c.setFillColor(white)
        for x, y, turned in notches:
            path = c.beginPath()
            path.arc(x - 5, y - 5, x + 5, y + 5, turned, 180)
            c.drawPath(path, stroke=1, fill=1)

        base = self.height - band + 3 * mm
        wide = self.write(5 * mm, base, f["provider"], BOLD, 11, most=(38 if self.tight else 70) * mm)
        self.write(5 * mm + wide + 6, base, f["flight_number"] or "", SEMI, 11, BLUE)
        self.write(tear - 5 * mm, base, t.moment(f["start_date"]), SEMI, 9, right=True)
        if self.tight:
            self._slip()
        else:
            self.write(tear + 5 * mm, base, f"{f['from_airport'] or ''} → {f['to_airport'] or ''}", SEMI, 9)
            self._stub(tear)
        c.saveState()
        c.translate(0, low)
        self._route(tear)
        self._bags(tear)
        c.restoreState()

    def _route(self, tear: float) -> None:
        f, t, c = self.f, self.t, self.canv
        top, left, right = PASS - 9 * mm, 5 * mm, tear - 5 * mm
        half = (right - left) / 2 - 5 * mm
        for what, code, time, day, x, is_right in (
            ("departure", f["from_airport"], f["start_time"], t.moment(f["start_date"]), left, False),
            ("arrival_time", f["to_airport"], f["end_time"], t.lands_on(f), right, True),
        ):
            airport = airports.find(code) if code else None
            self.write(x, top - 4.8 * mm, t(what), SEMI, 7.5, MUTED, right=is_right)
            self.write(x, top - 12.6 * mm, code or "—", BOLD, 22, right=is_right)
            wide = self.write(x, top - 18.8 * mm, time or "—", SEMI, 15, BLUE, right=is_right) + 2 * mm
            # On a phone there's no room for the day it leaves, which is over it.
            if is_right or not self.tight:
                at = x - wide if is_right else x + wide
                self.write(at, top - 18.8 * mm, day, SEMI, 7.2 if self.tight else 8.5, right=is_right)
            if airport:
                self.write(x, top - 23.4 * mm, airport["city"], SEMI, 8, most=half, right=is_right)
                self.write(
                    x,
                    top - 26.9 * mm,
                    re.sub(r" (?:Airport|Airpark)$", "", airport["name"]),
                    size=6.8,
                    color=MUTED,
                    most=half,
                    right=is_right,
                )
        y, start, end = top - 9.8 * mm, left + 27 * mm, right - 27 * mm
        middle = (start + end) / 2
        c.setStrokeColor(BLUE)
        c.setLineWidth(1)
        c.setDash(3, 2.5)
        c.line(start, y, middle - 9, y)
        c.line(middle + 9, y, end, y)
        c.setDash()
        for x in (start, end):
            c.setFillColor(white)
            c.circle(x, y, 1.8, stroke=1, fill=1)
        _plane(c, middle, y, 13, BLUE)
        if f["minutes_in_air"]:
            self._centered(middle, top - 4.8 * mm, t("flight_time"), SEMI, 7.5, MUTED)
            self._centered(middle, y - 6 * mm, t.duration(f["minutes_in_air"]), SEMI, 10, INK)
        self._centered(middle, y - 9.6 * mm, t("local_times"), REGULAR, 6.8, MUTED)

    def _centered(self, middle: float, y: float, text: str, font: str, size: float, color: Any) -> None:
        self.write(middle - pdfmetrics.stringWidth(plain(text), font, size) / 2, y, text, font, size, color)

    def _bags(self, tear: float) -> None:
        f, t = self.f, self.t
        self.canv.setStrokeColor(LINE)
        self.canv.setLineWidth(0.7)
        self.canv.line(5 * mm, 18 * mm, tear - 5 * mm, 18 * mm)
        if not f["baggage"]:
            self.write(5 * mm, 9 * mm, t("pdf_no_bags"), size=8, color=MUTED, most=tear - 10 * mm)
            return
        bags = list(f["baggage"]["bags"].items())
        each = (tear - 10 * mm) / max(1, len(bags))
        for n, (kind, bag) in enumerate(bags):
            said = {True: "bag_included", False: "bag_extra"}.get(bag["included"], "bag_depends")
            if self.tight:
                # One under another: side by side they'd be cut.
                y, end = (13 - 4.6 * n) * mm, tear - 5 * mm
                wide = self.write(end, y, t(said), SEMI if bag["included"] else REGULAR, 7.2,
                                  GREEN if bag["included"] else MUTED, right=True)  # fmt: skip
                self.write(5 * mm, y, t(f"bag_{kind}"), SEMI, 7.2, most=22 * mm)
                self.write(5 * mm + 23 * mm, y, t.bag(bag), size=7.2, color=MUTED, most=end - wide - 29 * mm)
                continue
            x, most = 5 * mm + n * each, each - 2 * mm
            self.write(x, 13.2 * mm, t(f"bag_{kind}"), SEMI, 8, most=most)
            self.write(x, 9.2 * mm, t.bag(bag), size=7.2, color=MUTED, most=most)
            self.write(x, 5.2 * mm, t(said), SEMI if bag["included"] else REGULAR, 7.2,
                       GREEN if bag["included"] else MUTED, most=most)  # fmt: skip

    def _stub(self, tear: float) -> None:
        f, t = self.f, self.t
        x, most, top = tear + 5 * mm, STUB - 9 * mm, self.height - 9 * mm
        if "confirmation_code" in f:
            self.write(x, top - 6 * mm, t("code"), size=7, color=FAINT, most=most)
            self._code(x, top - 13 * mm, 18, most)
        else:
            # The public link has none: the rest goes up.
            top += 16 * mm
        opens, where = self._checkin()
        if opens:
            self.write(x, top - 22 * mm, t("pdf_checkin"), size=7, color=FAINT, most=most)
            self.write(x, top - 26.6 * mm, opens, SEMI, 9.5, most=most)
            self.write(x, top - 30.4 * mm, where, size=7, color=MUTED, most=most)
        if f["fare"]:
            self.write(x, 9.2 * mm, t("pdf_fare"), size=7, color=FAINT, most=most)
            self.write(x, 5.2 * mm, f["fare"], SEMI, 8, most=most)

    def _slip(self) -> None:
        """The stub on a phone: side by side, under the pass."""
        f, t, up = self.f, self.t, 14 * mm
        x = 5 * mm
        if "confirmation_code" in f:
            self.write(x, up, t("code"), size=7, color=FAINT, most=33 * mm)
            self._code(x, up - 6 * mm, 14, 31 * mm)
            x += 34 * mm
        opens, where = self._checkin()
        if opens:
            self.write(x, up, t("pdf_checkin"), size=7, color=FAINT, most=28 * mm)
            self.write(x, up - 5.4 * mm, opens, SEMI, 8.5, most=28 * mm)
            self.write(x, up - 9 * mm, where, size=7, color=MUTED, most=28 * mm)
            x += 29 * mm
        if f["fare"]:
            self.write(x, up, t("pdf_fare"), size=7, color=FAINT, most=self.width - x - 2 * mm)
            self.write(x, up - 5.4 * mm, f["fare"], SEMI, 8.5, most=self.width - x - 2 * mm)

    def _code(self, x: float, y: float, size: float, most: float) -> None:
        if code := self.f["confirmation_code"]:
            # Whole, however long: one that's cut is of no use.
            self.write(x, y, code, BOLD, min(size, size * most / pdfmetrics.stringWidth(plain(code), BOLD, size)))
        else:
            self.write(x, y, self.t("pdf_pending"), size=11, color=FAINT)

    def _checkin(self) -> tuple[str, str]:
        """When it opens, or how it is; and whose time that is."""
        t, checkin, start = self.t, self.f["checkin"], self.f["from_airport"]
        if checkin["state"] == "scheduled":
            return t.moment(checkin["opens_at"]), t("time_at", code=start) if start else ""
        return {"open": t("checkin_open"), "checked_in": t("checkin_done")}.get(checkin["state"], ""), ""


class _DayHead(_Drawing):
    def __init__(self, day: dict, weather: dict | None, t: Words, color: Any) -> None:
        super().__init__(9.5 * mm)
        self.day, self.weather, self.t, self.color = day, weather, t, color

    def narrow(self) -> "_DayHead":
        return self._narrowed(self.height)

    def draw(self) -> None:
        c, t, y = self.canv, self.t, 3 * mm
        c.setFillColor(self.color)
        c.rect(0, 0, 1 * mm, self.height, stroke=0, fill=1)
        c.setStrokeColor(self.color)
        c.setLineWidth(0.6)
        c.line(5 * mm, 1 * mm, self.width, 1 * mm)
        wide = self.write(5 * mm, y, t.moment(self.day["date"]), BOLD, 12, self.color)
        if self.day["number"]:
            self.write(5 * mm + wide + 7, y, t("day_n", n=str(self.day["number"])), size=8.5, color=MUTED)
        if w := self.weather:
            text = f"{w['high']}° / {w['low']}°"
            wide = self.write(self.width - 3 * mm, y, text, SEMI, 9, INK, right=True)
            _sky(c, self.width - 3 * mm - wide - 11, y + 3.4, 11, w["kind"])


class _Barred(Flowable):
    """Something with its day's color all along its side."""

    def __init__(self, inside: Flowable, color: Any) -> None:
        super().__init__()
        self.inside, self.color = inside, color

    def wrap(self, width: float, height: float) -> tuple[float, float]:
        _, high = self.inside.wrapOn(self.canv, WIDTH - 5 * mm, height)
        self.pad = 1.5 * mm if isinstance(self.inside, Paragraph) else 0
        self.width, self.height = WIDTH, high + 2 * self.pad
        return self.width, self.height

    def draw(self) -> None:
        self.canv.setFillColor(self.color)
        self.canv.rect(0, 0, 1 * mm, self.height, stroke=0, fill=1)
        self.inside.drawOn(self.canv, 5 * mm, self.pad)


class _Thumb(_Drawing):
    """A place's photo; without one, an icon of what it is."""

    def __init__(self, photo: dict | None, kind: str, color: Any) -> None:
        super().__init__(THUMB[1] if photo else 11 * mm, THUMB[0])
        self.photo, self.kind, self.color = photo, kind, color

    def draw(self) -> None:
        c = self.canv
        if self.photo:
            c.saveState()
            path = c.beginPath()
            path.roundRect(0, 0, self.width, self.height, 4)
            c.clipPath(path, stroke=0, fill=0)
            c.drawImage(
                ImageReader(_cropped(self.photo["path"], self.width / self.height)), 0, 0, self.width, self.height
            )
            c.restoreState()
            return
        x, y = self.width / 2, self.height / 2
        if self.kind == "flight":
            _plane(c, x, y, 15, self.color)
        elif self.kind == "hotel":
            _bed(c, x, y, self.color)
        elif self.kind in RIDES:
            _bus(c, x, y, self.color)
        else:
            pdf_map._pin(c, x, y - 8, self.color)


class _Weather(_Drawing):
    def __init__(self, days: list[dict], weather: dict[str, dict], t: Words, across: int) -> None:
        super().__init__(25 * mm)
        self.days, self.weather, self.t, self.across = days, weather, t, across

    def narrow(self) -> "_Weather":
        across = 4 if len(self.days) > 5 else 5
        other = self._narrowed(27 * mm * -(-len(self.days) // across) - 2 * mm)
        other.across = across
        return other

    def draw(self) -> None:
        for n in range(0, len(self.days), self.across):
            self.canv.saveState()
            self.canv.translate(0, self.height - 25 * mm - n // self.across * 27 * mm)
            self._row(self.days[n : n + self.across])
            self.canv.restoreState()

    def _row(self, days: list[dict]) -> None:
        c, gap, high = self.canv, (1.4 if self.tight else 2) * mm, 25 * mm
        each = (self.width - gap * (self.across - 1)) / self.across
        for n, day in enumerate(days):
            x, w, middle = n * (each + gap), self.weather[day["date"]], n * (each + gap) + each / 2
            c.setStrokeColor(LINE)
            c.setLineWidth(0.6)
            c.roundRect(x, 0, each, high, 4, stroke=1, fill=0)
            c.setFillColor(DAYS[day["color"] % len(DAYS)])
            c.rect(x + 4, high - 2, each - 8, 2, stroke=0, fill=1)
            self._middle(middle, high - 6 * mm, self.t.moment(day["date"]), SEMI, 7.5, INK, each)
            _sky(c, middle, high - 11.2 * mm, 15, w["kind"])
            self._middle(middle, 5.4 * mm, f"{w['high']}° / {w['low']}°", SEMI, 8.5, INK, each)
            rain = self.t("pdf_rain", n=str(w["rain"])) if w["rain"] is not None else ""
            self._middle(middle, 2 * mm, self.t("weather_usual") if w["usual"] else rain, REGULAR, 6.5, MUTED, each)

    def _middle(self, x: float, y: float, text: str, font: str, size: float, color: Any, most: float) -> None:
        wide = min(most, pdfmetrics.stringWidth(plain(text), font, size))
        self.write(x - wide / 2, y, text, font, size, color, most=most)


class _Calendar(_Drawing):
    """The trip's months, two side by side, each day with its color and small marks; where a month would be alone, beside
    it, what has a day and time to remember."""

    HEAD, DAY, GAP, LINE_UP, MARKS_UP = 9.5 * mm, 7.6 * mm, 6 * mm, 5 * mm, 5.5 * mm
    COLORS = {"flight": BLUE, "ride": ORANGE, "checkin": GREEN, "hotel": PURPLE}
    KEPT = ("opens", "departure", "arrival", "check_in", "check_out", "pick_up", "return")

    def __init__(self, months: list[dict], t: Words) -> None:
        self.months, self.t = months, t
        days = [d for m in months for d in m["days"] if d]
        self.used = [mark for mark in view.MARKS if any(mark in d["marks"] for d in days)]
        self.dates = [(d, e) for d in days for e in d["entries"] if e["event"] in self.KEPT]
        super().__init__(0)
        self.height = self._high()

    def narrow(self) -> "_Calendar":
        other = self._narrowed(0)
        other.height = other._high()
        return other

    def _rows(self) -> list[list[dict | None]]:
        """The months in each row; None is where the dates go."""
        if self.tight:
            return [[m] for m in self.months] + ([[None]] if self.dates else [])
        parts = [*self.months, *([None] if len(self.months) % 2 else [])]
        return [parts[n : n + 2] for n in range(0, len(parts), 2)]

    def _tall(self, row: list[dict | None]) -> float:
        month = [self.HEAD + len(m["days"]) // 7 * self.DAY for m in row if m]
        return max(month) if month else len(self.dates) * self.LINE_UP

    def _high(self) -> float:
        rows = self._rows()
        return sum(map(self._tall, rows)) + (len(rows) - 1) * self.GAP / 2 + self.MARKS_UP

    def draw(self) -> None:
        top = self.height
        rows = self._rows()
        each = self.width if self.tight else (self.width - self.GAP) / 2
        for row in rows:
            for n, month in enumerate(row):
                if month:
                    self._month(month, n * (each + self.GAP), top, each)
                else:
                    self._dates(
                        n * (each + self.GAP), top - (0 if self.tight else self.HEAD), each, top - self._tall(row)
                    )
            top -= self._tall(row) + self.GAP / 2
        x = 0.0
        for mark in self.used:
            self._mark(mark, x + 4, 3.2, INK)
            x += 11 + self.write(x + 11, 1, self.t(f"mark_{mark}"), size=6.8, color=MUTED) + 9

    def _month(self, month: dict, x: float, top: float, wide: float) -> None:
        c, each = self.canv, wide / 7
        self.write(x, top - 3.4 * mm, self.t.month(month["month"]), SEMI, 9)
        for n, name in enumerate(self.t.weekdays()):
            self.write(x + n * each + 3, top - 8 * mm, name, size=6.5, color=FAINT)
        for n, day in enumerate(month["days"]):
            if not day:
                continue
            left, low = x + n % 7 * each, top - self.HEAD - (n // 7 + 1) * self.DAY
            color = DAYS[day["color"] % len(DAYS)] if day["color"] is not None else MUTED
            if day["trip"]:
                c.setStrokeColor(color)
                c.setLineWidth(0.9)
                c.roundRect(left + 0.8, low + 0.8, each - 1.6, self.DAY - 1.6, 3, stroke=1, fill=0)
            tone = color if day["trip"] else FAINT if day["out"] else MUTED
            self.write(left + 3.5, low + self.DAY - 8.6, str(day["day"]), BOLD if day["trip"] else REGULAR, 7, tone)
            for k, mark in enumerate(day["marks"][:4]):
                self._mark(mark, left + 7 + k * 7.6, low + 6.2, color)

    def _dates(self, x: float, top: float, wide: float, low: float) -> None:
        for n, (day, e) in enumerate(self.dates):
            y = top - (n + 1) * self.LINE_UP + 1.6 * mm
            if y < low:
                break
            color = DAYS[day["color"] % len(DAYS)] if day["color"] is not None else INK
            self._mark(e["mark"] or "hotel", x + 4, y + 2.4, color)
            when = self.t.moment(f"{day['date']}T{e['time'] or ''}")
            self.write(x + 11, y, when, SEMI, 7.2, color, most=23 * mm)
            said = " · ".join(filter(None, (self.t.on_day(e | {"detail": ""}), e["title"])))
            most = wide - 11 - 23.5 * mm
            # A little smaller before it's cut.
            size = max(6, min(7.2, 7.2 * most / pdfmetrics.stringWidth(plain(said), REGULAR, 7.2)))
            self.write(x + 11 + 23.5 * mm, y, said, size=size, color=MUTED, most=most + 0.1)

    def _mark(self, mark: str, x: float, y: float, plan: Any) -> None:
        """Its middle there, 7 points wide; `plan`: the color of a day's plans."""
        c, color = self.canv, self.COLORS.get(mark, plan)
        c.saveState()
        c.translate(x, y)
        if mark == "flight":
            _plane(c, 0, 0, 7.5, color)
        elif mark == "checkin":
            c.setStrokeColor(color)
            c.setLineWidth(1.3)
            c.lines([(-2.7, 0, -0.8, -2), (-0.8, -2, 2.9, 2.2)])
        else:
            c.scale(0.4, 0.4)
            if mark == "ride":
                _bus(c, 0, 0, color)
            elif mark == "hotel":
                _bed(c, 0, 0, color)
            else:
                pdf_map._pin(c, 0, -8.4, color)
        c.restoreState()


class _Tick(_Drawing):
    def __init__(self, item: dict) -> None:
        super().__init__(6.4 * mm, WIDTH / 3)
        self.item = item

    def draw(self) -> None:
        c = self.canv
        c.setStrokeColor(FAINT)
        c.setLineWidth(0.9)
        c.roundRect(0.5, 1.6 * mm, 9, 9, 2, stroke=1, fill=0)
        if self.item["done"]:
            c.setStrokeColor(GREEN)
            c.setLineWidth(1.5)
            c.lines([(2.5, 1.6 * mm + 4.5, 4.4, 1.6 * mm + 2.4), (4.4, 1.6 * mm + 2.4, 7.8, 1.6 * mm + 6.8)])
        self.write(15, 2.2 * mm, self.item["item"], size=9, color=MUTED if self.item["done"] else INK,
                   most=self.width - 20)  # fmt: skip


def _shape(canvas: Any, points: list[tuple[float, float]], x: float, y: float, size: float) -> None:
    path = canvas.beginPath()
    for n, (a, b) in enumerate(points):
        (path.lineTo if n else path.moveTo)(x + a * size, y + b * size)
    path.close()
    canvas.drawPath(path, stroke=0, fill=1)


def _plane(canvas: Any, x: float, y: float, size: float, color: Any) -> None:
    """From above, on its way to the right."""
    canvas.setFillColor(color)
    half = [(0.5, 0), (0.44, 0.055), (0.16, 0.065), (-0.12, 0.46), (-0.22, 0.46), (-0.09, 0.065), (-0.33, 0.055),
            (-0.42, 0.18), (-0.5, 0.18), (-0.44, 0)]  # fmt: skip
    _shape(canvas, half + [(a, -b) for a, b in reversed(half)], x, y, size)


def _moon(canvas: Any, x: float, y: float, color: Any) -> None:
    canvas.setFillColor(color)
    canvas.circle(x, y, 7.4, stroke=0, fill=1)
    canvas.setFillColor(white)
    canvas.circle(x + 3.6, y + 2.6, 6.2, stroke=0, fill=1)


def _thermometer(canvas: Any, x: float, y: float, color: Any) -> None:
    canvas.setStrokeColor(color)
    canvas.setFillColor(white)
    canvas.setLineWidth(1.1)
    canvas.roundRect(x - 2.4, y - 5, 4.8, 13.4, 2.4, stroke=1, fill=1)
    canvas.circle(x, y - 4.8, 3.9, stroke=1, fill=1)
    canvas.setFillColor(color)
    canvas.circle(x, y - 4.8, 2.4, stroke=0, fill=1)
    canvas.rect(x - 0.9, y - 4.8, 1.8, 8.6, stroke=0, fill=1)
    for up in (0.6, 3.2, 5.8):
        canvas.line(x + 4.4, y + up, x + 6.4, y + up)


def _bus(canvas: Canvas, x: float, y: float, color: Any) -> None:
    canvas.setFillColor(color)
    canvas.roundRect(x - 9, y - 4, 18, 10, 2, stroke=0, fill=1)
    for wheel in (x - 4.5, x + 4.5):
        canvas.circle(wheel, y - 4.2, 2.1, stroke=0, fill=1)
    canvas.setFillColor(white)
    for window in (x - 7, x - 2, x + 3):
        canvas.rect(window, y + 0.8, 4, 3.2, stroke=0, fill=1)


def _bed(canvas: Any, x: float, y: float, color: Any) -> None:
    canvas.setFillColor(color)
    canvas.rect(x - 8, y - 5, 1.6, 10, stroke=0, fill=1)
    canvas.rect(x - 8, y - 3, 16, 3.4, stroke=0, fill=1)
    canvas.rect(x + 6.4, y - 5, 1.6, 5.4, stroke=0, fill=1)
    canvas.circle(x - 4, y + 2.4, 1.7, stroke=0, fill=1)


def _sky(canvas: Any, x: float, y: float, size: float, kind: str) -> None:
    """The day's weather: weather.py's kinds."""
    cloud, drop = HexColor("#94a3b8"), HexColor("#38a3d8")
    unit = size / 10
    if kind in ("sun", "partly"):
        at = (x, y, 2.9) if kind == "sun" else (x - 1.6 * unit, y + 1.6 * unit, 2.3)
        canvas.setFillColor(AMBER)
        canvas.circle(at[0], at[1], at[2] * unit, stroke=0, fill=1)
        canvas.setStrokeColor(AMBER)
        canvas.setLineWidth(0.8 * unit)
        for a, b in ((1, 0), (-1, 0), (0, 1), (0, -1), (0.71, 0.71), (-0.71, 0.71), (0.71, -0.71), (-0.71, -0.71)):
            near, far = (at[2] + 0.9) * unit, (at[2] + 1.9) * unit
            canvas.line(at[0] + a * near, at[1] + b * near, at[0] + a * far, at[1] + b * far)
    if kind == "sun":
        return
    low = y - (1.6 if kind == "partly" else 0.4) * unit
    canvas.setFillColor(cloud)
    for a, b, r in ((-2.2, 0, 1.7), (0.3, 1.1, 2.4), (2.6, 0, 1.7)):
        canvas.circle(x + a * unit, low + b * unit, r * unit, stroke=0, fill=1)
    canvas.rect(x - 2.2 * unit, low - 1.7 * unit, 4.8 * unit, 2.2 * unit, stroke=0, fill=1)
    if kind in ("rain", "storm", "snow", "fog"):
        canvas.setStrokeColor(AMBER if kind == "storm" else drop)
        canvas.setLineWidth(0.9 * unit)
        for a in (-1.8, 0.2, 2.2):
            if kind == "snow":
                canvas.setFillColor(drop)
                canvas.circle(x + a * unit, low - 3.2 * unit, 0.6 * unit, stroke=0, fill=1)
            else:
                canvas.line(x + a * unit, low - 2.5 * unit, x + (a - 0.7) * unit, low - 4.2 * unit)


# --- The pages ---


class _Numbered(Canvas):
    """Its pages are written once all are known, for each to say how many there are."""

    foot: Callable[[Canvas, int, int], None]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.pages: list[dict] = []

    def showPage(self) -> None:  # noqa: N802 - reportlab's.
        self.pages.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        for n, page in enumerate(self.pages, 1):
            self.__dict__.update(page)
            type(self).foot(self, n, len(self.pages))
            super().showPage()
        super().save()


def _build(trip: dict, t: Words, story: list[Flowable]) -> bytes:
    dates = t.days(trip["start_date"], trip["end_date"])

    def foot(canvas: Canvas, number: int, pages: int) -> None:
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.6)
        canvas.line(MARGIN, 12.5 * mm, PAGE_W - MARGIN, 12.5 * mm)
        canvas.setFont(REGULAR, 7.5)
        canvas.setFillColor(MUTED)
        name = " · ".join(p for p in (trip["name"], dates) if p)
        canvas.drawString(MARGIN, 8.5 * mm, _cut(plain(name), REGULAR, 7.5, WIDTH - 35 * mm))
        canvas.drawRightString(PAGE_W - MARGIN, 8.5 * mm, t("pdf_page", n=str(number), of=str(pages)))

    canvas = type("Numbered", (_Numbered,), {"foot": staticmethod(foot)})
    none = {"leftPadding": 0, "rightPadding": 0, "topPadding": 0, "bottomPadding": 0}
    out = io.BytesIO()
    doc = BaseDocTemplate(out, pagesize=A4, title=plain(trip["name"]), author="", lang=t.lang, invariant=1)
    doc.addPageTemplates(PageTemplate("page", [Frame(MARGIN, FOOT, WIDTH, PAGE_H - MARGIN - FOOT, **none)]))
    doc.build(story, canvasmaker=canvas)
    return out.getvalue()


def _cropped(path: Path, shape: float) -> io.BytesIO:
    with Picture.open(path) as opened:
        return _jpeg(_crop(opened.convert("RGB"), shape))


def _crop(picture: Picture.Image, shape: float) -> Picture.Image:
    """Its middle, as wide for its height as `shape`."""
    wide, high = picture.size
    if wide / high > shape:
        cut = round(high * shape)
        return picture.crop(((wide - cut) // 2, 0, (wide - cut) // 2 + cut, high))
    cut = round(wide / shape)
    return picture.crop((0, (high - cut) // 2, wide, (high - cut) // 2 + cut))


def _jpeg(picture: Picture.Image) -> io.BytesIO:
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=86)
    out.seek(0)
    return out


# --- Its words ---


@lru_cache(maxsize=2000)
def _cut(text: str, font: str, size: float, most: float) -> str:
    if pdfmetrics.stringWidth(text, font, size) <= most:
        return text
    while text and pdfmetrics.stringWidth(text + "…", font, size) > most:
        text = text[:-1]
    return text.rstrip() + "…"


def plain(text: str) -> str:
    """With what its font can write: a letter it lacks without its accent, an emoji left out."""
    out = ""
    for c in text:
        for each in (c, unicodedata.normalize("NFKD", c)[0]):
            if ord(each) in _HAS:
                out += each
                break
    return " ".join(out.split())


def _p(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(escape(plain(text)), style)


def _said(text: str) -> str:
    """As it goes inside a paragraph with its own marks."""
    return escape(plain(text))
