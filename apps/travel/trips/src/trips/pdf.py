"""A trip as a PDF to send to the family: what share.py lets them see (its days, flights and hotels, never costs, codes,
documents or notes), with a map of it when OpenStreetMap's tiles can be read."""

import io
import math
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from typing import Any
from xml.sax.saxutils import escape

from PIL import Image as Picture
from PIL import ImageDraw, ImageFont
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Flowable, Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import airports, share
from .online import OnlineError, read
from .words import Words

TILE = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
CREDIT = "© OpenStreetMap"
SIZE = 256
# The map's, in pixels, which is twice what it takes on the page, and how near its edges a point may be.
WIDE, HIGH, EDGE = 1100, 480, 70
# What of the map's points the family may see (places.trip_map): not the saved places, which aren't in share.seen.
SHOWN = {"destination": "#16a34a", "airport": "#0284c7", "hotel": "#7c3aed", "place": "#be185d"}

INK, MUTED, LINE = HexColor("#0f172a"), HexColor("#64748b"), HexColor("#e2e8f0")
MARGIN = 18 * mm
# Its frame has 6 points of padding on each side.
WIDTH = A4[0] - 2 * MARGIN - 12


def _style(name: str, size: float, **more: Any) -> ParagraphStyle:
    return ParagraphStyle(name, fontName="Helvetica", fontSize=size, leading=size * 1.35, textColor=INK, **more)


# Letters the fonts lack that no accent explains.
INSTEAD = str.maketrans({"→": "–", "Ł": "L", "ł": "l", "Đ": "D", "đ": "d", "ı": "i"})

TITLE = _style("title", 22)
H2 = _style("h2", 13, spaceBefore=14, spaceAfter=4)
DAY = _style("day", 10.5, spaceBefore=8, spaceAfter=2)
TEXT = _style("text", 10.5)
SMALL = _style("small", 9)
SMALL.textColor = MUTED


def render(trip: dict, found: dict, t: Words) -> bytes:
    """`trip` as share.seen gives it, `found` its map (places.trip_map)."""
    about = [trip["destination"] if trip["destination"] != trip["name"] else "",
             t.days(trip["start_date"], trip["end_date"]), ", ".join(trip["travelers"])]  # fmt: skip
    story: list[Flowable] = [_p(trip["name"], TITLE, bold=True), _p(" · ".join(a for a in about if a), SMALL)]
    try:
        drawn = draw_map(found)
    except OnlineError:
        # Without internet it goes without its map.
        drawn = None
    if drawn:
        story += [Spacer(1, 10), Image(io.BytesIO(drawn), WIDTH, WIDTH * HIGH / WIDE)]
    if trip["flights"]:
        story += _section(t("flights"), [[_flight(f, t)] for f in trip["flights"]])
    if trip["hotels"]:
        story += _section(t("hotels"), [[_hotel(h, t)] for h in trip["hotels"]])
    if trip["itinerary"]:
        days = [
            [_p(t.moment(day), DAY, bold=True), *(_event(e) for e in events)]
            for day, events in share.days(trip).items()
        ]
        story += _section(t("itinerary"), days)
    out = io.BytesIO()
    SimpleDocTemplate(
        out, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN, bottomMargin=MARGIN,
        title=plain(trip["name"]), author="", invariant=1,
    ).build(story)  # fmt: skip
    return out.getvalue()


def plain(text: str) -> str:
    """With what the PDF's own fonts can write: a letter they lack without its accent, an emoji left out."""
    out = ""
    for c in text.translate(INSTEAD):
        for each in (c, unicodedata.normalize("NFKD", c)[0]):
            if each.encode("cp1252", "ignore"):
                out += each
                break
    return " ".join(out.split())


def _p(text: str, style: ParagraphStyle, bold: bool = False) -> Paragraph:
    said = escape(plain(text))
    return Paragraph(f"<b>{said}</b>" if bold else said, style)


def _section(title: str, parts: list[list[Flowable]]) -> list[Flowable]:
    """Each part whole on its page, the title on the first one's."""
    return [KeepTogether([_p(title, H2, bold=True), *parts[0]]), *(KeepTogether(p) for p in parts[1:])]


def _flight(f: dict, t: Words) -> Flowable:
    name = " ".join(p for p in (f["provider"], f["flight_number"]) if p)
    lasts = t.duration(f["minutes_in_air"]) if f["minutes_in_air"] else ""
    about = " · ".join(p for p in (t.moment(f["start_date"]), lasts) if p)
    next_day = " +1" if f["end_date"] and f["start_date"] and f["end_date"] > f["start_date"] else ""
    ends = []
    for time, code in ((f["start_time"], f["from_airport"]), (f["end_time"], f["to_airport"])):
        airport = airports.find(code) if code else None
        ends.append(
            [
                _p(f"{time or '—'}{next_day if len(ends) else ''}  {code or ''}", TEXT, bold=True),
                _p(f"{airport['city']}, {airport['name']}" if airport else "", SMALL),
            ]
        )
    return _box([[[_p(name, TEXT, bold=True), _p(about, SMALL)], *ends]], [0.3, 0.35, 0.35])


def _hotel(h: dict, t: Words) -> Flowable:
    about = " · ".join(p for p in (t.days(h["start_date"], h["end_date"]), h["address"]) if p)
    return _box([[[_p(h["provider"], TEXT, bold=True), _p(about, SMALL)]]], [1])


def _event(event: dict) -> Flowable:
    said = [_p(event["title"], TEXT), *([_p(event["detail"], SMALL)] if event["detail"] else [])]
    table = Table([[_p(event["time"] or "", SMALL), said]], [14 * mm, WIDTH - 14 * mm])
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))  # fmt: skip
    return table


def _box(rows: list, widths: list[float]) -> Table:
    table = Table(rows, [w * WIDTH for w in widths], spaceAfter=5)
    table.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, LINE), ("ROUNDEDCORNERS", [5, 5, 5, 5]),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 6),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 7), ("LEFTPADDING", (0, 0), (-1, -1), 9)]))  # fmt: skip
    return table


# --- The map ---


def draw_map(found: dict) -> bytes | None:
    """A PNG with the trip's places and its flights; None without any. Raises OnlineError without its tiles."""
    points = [p for p in found["points"] if p["kind"] in SHOWN]
    if not points:
        return None
    # Everything around the first point, so a trip over the Pacific isn't drawn around the world.
    middle = points[0]["lon"]
    spots = [(p, _world(p["lat"], _near(p["lon"], middle))) for p in points]
    xs, ys = [xy[0] for _, xy in spots], [xy[1] for _, xy in spots]
    zoom = _zoom(max(xs) - min(xs), max(ys) - min(ys))
    scale = SIZE * 2**zoom
    left = (min(xs) + max(xs)) / 2 * scale - WIDE / 2
    top = (min(ys) + max(ys)) / 2 * scale - HIGH / 2
    picture = Picture.new("RGB", (WIDE, HIGH), "#e5e7eb")
    places = [
        (x, y)
        for x in range(math.floor(left / SIZE), math.floor((left + WIDE - 1) / SIZE) + 1)
        for y in range(math.floor(top / SIZE), math.floor((top + HIGH - 1) / SIZE) + 1)
        if 0 <= y < 2**zoom
    ]
    # OpenStreetMap asks for two at a time at most.
    with ThreadPoolExecutor(2) as pool:
        tiles = pool.map(lambda at: _tile(zoom, at[0] % 2**zoom, at[1]), places)
        for (x, y), data in zip(places, tiles, strict=True):
            tile = Picture.open(io.BytesIO(data)).convert("RGB")
            picture.paste(tile, (round(x * SIZE - left), round(y * SIZE - top)))
    draw = ImageDraw.Draw(picture)

    def on(lat: float, lon: float) -> tuple[float, float]:
        x, y = _world(lat, _near(lon, middle))
        return x * scale - left, y * scale - top

    for r in found["routes"]:
        ends = [on(r[end]["lat"], r[end]["lon"]) for end in ("from", "to")]
        draw.line(ends, fill=SHOWN["airport"], width=4)
    font, taken = ImageFont.load_default(20), list[tuple[float, float, float, float]]()
    for p, (x, y) in sorted(spots, key=lambda s: s[0]["kind"] == "airport"):
        x, y = x * scale - left, y * scale - top
        draw.ellipse((x - 9, y - 9, x + 9, y + 9), fill=SHOWN[p["kind"]], outline="white", width=3)
        if p["kind"] in ("airport", "hotel"):
            _label(draw, (x, y), plain(p["title"])[:30], SHOWN[p["kind"]], font, taken)
    small = ImageFont.load_default(15)
    wide = draw.textlength(CREDIT, font=small)
    draw.rectangle((WIDE - wide - 12, HIGH - 24, WIDE, HIGH), fill="white")
    draw.text((WIDE - wide - 6, HIGH - 21), CREDIT, fill="#334155", font=small)
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


def _label(draw: ImageDraw.ImageDraw, at: tuple[float, float], text: str, color: str, font: Any, taken: list) -> None:
    """Beside its point, on the first side where it's inside and over no other (`taken`)."""
    (x, y), wide = at, draw.textlength(text, font=font) + 12
    sides = [(x + 14, y - 14), (x - 14 - wide, y - 14), (x - wide / 2, y + 14), (x - wide / 2, y - 42)]
    boxes = [(left, top, left + wide, top + 28) for left, top in sides]
    free = [
        b for b in boxes
        if b[0] > 0 and b[1] > 0 and b[2] < WIDE and b[3] < HIGH
        and not any(b[0] < o[2] and o[0] < b[2] and b[1] < o[3] and o[1] < b[3] for o in taken)
    ]  # fmt: skip
    box = (free or boxes)[0]
    taken.append(box)
    draw.rounded_rectangle(box, 6, fill=color)
    draw.text((box[0] + 6, box[1] + 14), text, fill="white", font=font, anchor="lm")


def _world(lat: float, lon: float) -> tuple[float, float]:
    """Web Mercator, the whole world from 0 to 1."""
    sine = math.sin(math.radians(max(-85.0, min(85.0, lat))))
    return lon / 360 + 0.5, 0.5 - math.log((1 + sine) / (1 - sine)) / (4 * math.pi)


def _near(lon: float, middle: float) -> float:
    return lon - 360 * round((lon - middle) / 360)


def _zoom(wide: float, high: float) -> int:
    """The closest one where it all fits; a single place, its city."""
    for zoom in range(12, 1, -1):
        if wide * SIZE * 2**zoom <= WIDE - 2 * EDGE and high * SIZE * 2**zoom <= HIGH - 2 * EDGE:
            return zoom
    return 1


@lru_cache(maxsize=200)
def _tile(z: int, x: int, y: int) -> bytes:
    return read(TILE.format(z=z, x=x, y=y)).content
