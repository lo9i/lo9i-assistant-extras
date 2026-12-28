"""The maps of a trip's PDF (pdf.py): one up close of where most of its places are, each pin with its name and its day's
color; beside it, a small one for the places far from there and another for the flights. The streets are OpenStreetMap's
tiles; the pins and names are drawn over them, so they print sharp."""

import io
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from PIL import Image as Picture
from reportlab.lib.colors import HexColor, white
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Flowable

from . import places
from .online import read

TILE = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
CREDIT = "© OpenStreetMap"
SIZE = 256
# Places this near one another go on the same map.
TOGETHER_KM = 25
# Pixels in a millimeter of paper: fewer would blur, more would make the streets' names too small to read.
FINE, COARSE = 9.5, 5.5
CLOSEST = 15
HIGH, GAP, ASIDE = 77 * mm, 4 * mm, 56 * mm
INK, LINE, FLIGHT, HOTEL, TOWN = (HexColor(c) for c in ("#0f172a", "#e2e8f0", "#0284c7", "#7c3aed", "#16a34a"))


@dataclass
class Pin:
    lat: float
    lon: float
    name: str
    color: Any
    # A place's pin, its tip at the exact point; else an airport's dot with its code.
    airport: bool = False


@dataclass
class View:
    """One map: its pins, and its lines between two points each."""

    title: str
    pins: list[Pin]
    lines: list[tuple[tuple[float, float], tuple[float, float]]] = field(default_factory=list)


def views(found: dict, colors: dict[str, Any], flights: str) -> list[View]:
    """The main one first, then up to two more places, and the flights' (`flights` is its title). `colors` are those of
    the itinerary's places, by their key."""
    kinds = {"place": None, "hotel": HOTEL}
    pins = [
        Pin(p["lat"], p["lon"], p["title"], colors.get(p["key"]) or kinds[p["kind"]] or INK)
        for p in found["points"]
        if p["kind"] in kinds
    ]
    groups: list[list[Pin]] = []
    for pin in pins:
        near = (g for g in groups if places.km((g[0].lat, g[0].lon), (pin.lat, pin.lon)) <= TOGETHER_KM)
        group = next(near, None)
        if group is None:
            groups.append([pin])
        else:
            group.append(pin)
    if not groups:
        towns = [Pin(p["lat"], p["lon"], p["title"], TOWN) for p in found["points"] if p["kind"] == "destination"]
        groups = [[t] for t in towns]
    groups.sort(key=len, reverse=True)
    out = [View("", g) for g in groups[:3]]
    if found["routes"]:
        airports = {r[end]["code"]: r[end] for r in found["routes"] for end in ("from", "to")}
        dots = [Pin(a["lat"], a["lon"], code, FLIGHT, airport=True) for code, a in airports.items()]
        lines = [tuple((r[end]["lat"], r[end]["lon"]) for end in ("from", "to")) for r in found["routes"]]
        out.append(View(flights, dots, lines))
    return out


class Maps(Flowable):
    """The first view large, the others in a column at its right. Raises OnlineError without the tiles."""

    def __init__(self, shown: list[View], width: float, plain: Any, stacked: bool = False) -> None:
        super().__init__()
        self.shown, self.width, self.height = shown, width, HIGH
        rest = shown[1:]
        aside = ASIDE if rest else 0
        boxes = [(0.0, 0.0, width - (aside + GAP if rest else 0), HIGH)]
        each = (HIGH - GAP * (len(rest) - 1)) / len(rest) if rest else 0
        boxes += [(width - aside, HIGH - each * (n + 1) - GAP * n, aside, each) for n in range(len(rest))]
        if stacked:
            boxes, self.height = _stacked(len(rest), width)
        self.drawn = [
            (_Drawn(v, w, h, n == 0), x, y) for n, (v, (x, y, w, h)) in enumerate(zip(shown, boxes, strict=True))
        ]
        self.plain = plain

    def narrow(self, width: float) -> "Maps":
        """The same for a phone: the others under the first."""
        return Maps(self.shown, width, self.plain, stacked=True)

    def wrap(self, *_: float) -> tuple[float, float]:
        return self.width, self.height

    def draw(self) -> None:
        for drawn, x, y in self.drawn:
            self.canv.saveState()
            self.canv.translate(x, y)
            drawn.draw(self.canv, self.plain)
            self.canv.restoreState()


def _stacked(rest: int, width: float) -> tuple[list[tuple[float, float, float, float]], float]:
    """The boxes (x, y, width, height) of the first map and, two by two under it, the others; and how high it all is."""
    first, small, gap = 66 * mm, 44 * mm, 2.5 * mm
    rows = -(-rest // 2)
    high = first + rows * (small + gap)
    out = [(0.0, high - first, width, first)]
    for n in range(rest):
        alone = n == rest - 1 and n % 2 == 0
        each = width if alone else (width - gap) / 2
        out.append((n % 2 * (each + gap), high - first - (n // 2 + 1) * (small + gap), each, small))
    return out, high


class _Drawn:
    def __init__(self, view: View, width: float, height: float, main: bool) -> None:
        self.view, self.width, self.height, self.main = view, width, height, main
        # Everything around the first point, so a trip over the Pacific isn't drawn around the world.
        self.middle = view.pins[0].lon
        spots = [self._world(p.lat, p.lon) for p in view.pins]
        xs, ys = [x for x, _ in spots], [y for _, y in spots]
        # Room for the names at the sides and the pins' heads above.
        room = (width - (44 if main else 24) * mm) / mm, (height - (26 if main else 20) * mm) / mm
        for zoom in range(CLOSEST if len(spots) > 1 else 13, 0, -1):
            scale = SIZE * 2**zoom
            fine = max((max(xs) - min(xs)) * scale / room[0], (max(ys) - min(ys)) * scale / room[1], COARSE)
            if fine <= FINE:
                break
        self.scale, self.fine = scale, fine / mm
        wide, high = round(width * self.fine), round(height * self.fine)
        self.left = (min(xs) + max(xs)) / 2 * scale - wide / 2
        # A little lower than the middle: a pin is over its point.
        self.top = (min(ys) + max(ys)) / 2 * scale - high / 2 - (2 * mm * self.fine)
        self.picture = self._streets(zoom, wide, high)

    def _world(self, lat: float, lon: float) -> tuple[float, float]:
        """Web Mercator, the whole world from 0 to 1."""
        lon -= 360 * round((lon - self.middle) / 360)
        sine = math.sin(math.radians(max(-85.0, min(85.0, lat))))
        return lon / 360 + 0.5, 0.5 - math.log((1 + sine) / (1 - sine)) / (4 * math.pi)

    def _on(self, lat: float, lon: float) -> tuple[float, float]:
        x, y = self._world(lat, lon)
        return (x * self.scale - self.left) / self.fine, self.height - (y * self.scale - self.top) / self.fine

    def _streets(self, zoom: int, wide: int, high: int) -> io.BytesIO:
        picture = Picture.new("RGB", (wide, high), "#e5e7eb")
        tiles = [
            (x, y)
            for x in range(math.floor(self.left / SIZE), math.floor((self.left + wide - 1) / SIZE) + 1)
            for y in range(math.floor(self.top / SIZE), math.floor((self.top + high - 1) / SIZE) + 1)
            if 0 <= y < 2**zoom
        ]
        # OpenStreetMap asks for two at a time at most.
        with ThreadPoolExecutor(2) as pool:
            for (x, y), data in zip(tiles, pool.map(lambda at: tile(zoom, at[0] % 2**zoom, at[1]), tiles), strict=True):
                part = Picture.open(io.BytesIO(data)).convert("RGB")
                picture.paste(part, (round(x * SIZE - self.left), round(y * SIZE - self.top)))
        # Paler, so what's seen is the pins, and it takes little ink.
        picture = Picture.blend(picture, Picture.new("RGB", picture.size, "white"), 0.5)
        out = io.BytesIO()
        picture.save(out, "JPEG", quality=88)
        out.seek(0)
        return out

    def draw(self, canvas: Any, plain: Any) -> None:
        canvas.saveState()
        path = canvas.beginPath()
        path.roundRect(0, 0, self.width, self.height, 6)
        canvas.clipPath(path, stroke=0, fill=0)
        canvas.drawImage(ImageReader(self.picture), 0, 0, self.width, self.height)
        canvas.setStrokeColor(FLIGHT)
        canvas.setLineWidth(1.3)
        canvas.setDash(4, 2.5)
        for ends in self.view.lines:
            canvas.line(*self._on(*ends[0]), *self._on(*ends[1]))
        canvas.setDash()
        size = 7.5 if self.main else 6.8
        spots = [(p, *self._on(p.lat, p.lon)) for p in self.view.pins]
        # Those lower down are in front.
        spots.sort(key=lambda s: -s[2])
        heads = [(x, y if p.airport else y + 10, 4 if p.airport else 7) for p, x, y in spots]
        taken: list[tuple[float, float, float, float]] = []
        if self.view.title:
            text = plain(self.view.title)
            wide = canvas.stringWidth(text, "Inter-SemiBold", 7) + 10
            taken.append((4, self.height - 17, 4 + wide, self.height - 4))
            canvas.setFillColor(white)
            canvas.roundRect(4, self.height - 17, wide, 13, 3, stroke=0, fill=1)
            canvas.setFillColor(INK)
            canvas.setFont("Inter-SemiBold", 7)
            canvas.drawString(9, self.height - 13, text)
        for pin, x, y in spots:
            _dot(canvas, x, y, pin.color) if pin.airport else _pin(canvas, x, y, pin.color)
        for (pin, *_), head in zip(spots, heads, strict=True):
            self._name(canvas, plain(pin.name), pin, head, heads, taken, size)
        self._credit(canvas)
        canvas.restoreState()
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.7)
        canvas.roundRect(0, 0, self.width, self.height, 6, stroke=1, fill=0)

    def _name(self, canvas: Any, text: str, pin: Pin, head: tuple, heads: list, taken: list, size: float) -> None:
        """Beside its pin's head, on the side where it covers the least; one that would cover another is left out."""
        font = "Inter-SemiBold"
        most = self.width * 0.55
        while canvas.stringWidth(text, font, size) > most and len(text) > 4:
            text = text[:-2].rstrip() + "…"
        wide, high = canvas.stringWidth(text, font, size) + 8, size + 5
        x, y, r = head
        sides = [(x + r + 2, y - high / 2), (x - r - 2 - wide, y - high / 2), (x - wide / 2, y + r + 2),
                 (x - wide / 2, y - (r + 2 if pin.airport else 13) - high)]  # fmt: skip
        best = None
        for left, low in sides:
            box = (left, low, left + wide, low + high)
            covers = sum(_over(box, o, 1) for o in taken) * 100
            covers += sum(_over(box, (a - b, c - b, a + b, c + b)) for a, c, b in heads) * 10
            inside = box[0] >= 2 and box[1] >= 2 and box[2] <= self.width - 2 and box[3] <= self.height - 2
            covers += 0 if inside else 50
            if best is None or covers < best[0]:
                best = (covers, box)
        covers, box = best
        if covers >= 100:
            return
        taken.append(box)
        canvas.setFillColor(pin.color if pin.airport else white)
        canvas.setStrokeColor(pin.color)
        canvas.setLineWidth(0.8)
        canvas.roundRect(box[0], box[1], wide, high, 3, stroke=1, fill=1)
        canvas.setFillColor(white if pin.airport else INK)
        canvas.setFont(font, size)
        canvas.drawString(box[0] + 4, box[1] + high / 2 - size * 0.36, text)

    def _credit(self, canvas: Any) -> None:
        wide = canvas.stringWidth(CREDIT, "Inter-Regular", 5) + 6
        canvas.setFillColor(white)
        canvas.rect(self.width - wide, 0, wide, 8, stroke=0, fill=1)
        canvas.setFillColor(HexColor("#475569"))
        canvas.setFont("Inter-Regular", 5)
        canvas.drawString(self.width - wide + 3, 2.4, CREDIT)


def _pin(canvas: Any, x: float, y: float, color: Any) -> None:
    """The page's teardrop (map.js's PIN): its tip at the point, its head 10 over it."""
    path = canvas.beginPath()
    path.moveTo(x, y)
    path.curveTo(x - 1.6, y + 2.2, x - 6.6, y + 5.6, x - 6.6, y + 10.2)
    path.curveTo(x - 6.6, y + 13.9, x - 3.7, y + 16.8, x, y + 16.8)
    path.curveTo(x + 3.7, y + 16.8, x + 6.6, y + 13.9, x + 6.6, y + 10.2)
    path.curveTo(x + 6.6, y + 5.6, x + 1.6, y + 2.2, x, y)
    path.close()
    canvas.setFillColor(color)
    canvas.setStrokeColor(white)
    canvas.setLineWidth(0.9)
    canvas.drawPath(path, stroke=1, fill=1)
    canvas.setFillColor(white)
    canvas.circle(x, y + 10.2, 2.3, stroke=0, fill=1)


def _dot(canvas: Any, x: float, y: float, color: Any) -> None:
    canvas.setFillColor(color)
    canvas.setStrokeColor(white)
    canvas.setLineWidth(1)
    canvas.circle(x, y, 3.2, stroke=1, fill=1)


def _over(a: tuple, b: tuple, gap: float = 0) -> bool:
    return a[0] < b[2] + gap and b[0] < a[2] + gap and a[1] < b[3] + gap and b[1] < a[3] + gap


@lru_cache(maxsize=200)
def tile(z: int, x: int, y: int) -> bytes:
    return read(TILE.format(z=z, x=x, y=y)).content
