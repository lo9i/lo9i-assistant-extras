"""The sockets of a trip's countries, drawn for its PDF (pdf.py): each of the types with a letter (IEC's World Plugs), by
its item in Wikidata. They're drawn here, not read, so they're always there and are nobody's picture."""

from typing import Any

# Their letter, and the standard they're known by.
TYPES = {
    "Q24288454": ("A", "NEMA 1-15"),
    "Q24288456": ("B", "NEMA 5-15"),
    "Q1378312": ("C", "Europlug"),
    "Q60740126": ("D", "BS 546, 5 A"),
    "Q2335536": ("E", "NF C 61-314"),
    "Q1123613": ("F", "Schuko"),
    "Q1528507": ("G", "BS 1363"),
    "Q1266396": ("H", "SI 32"),
    "Q2335539": ("I", "AS/NZS 3112"),
    "Q2335530": ("J", "SN 441011"),
    "Q1502017": ("K", "DS 60884-2-D1"),
    "Q1520890": ("L", "CEI 23-50"),
    "Q1383497": ("M", "BS 546, 15 A"),
    "Q1653438": ("N", "IEC 60906-1"),
}

# A socket's face is 40 mm a side, from its middle, as they are from the front. Its recess: how far each corner of it is,
# or a round one's radius. Its holes: round (x, y, radius) or flat (x, y, width, height, degrees it's turned).
SIDE = 40
_ROUND = 16.5
_HEX = [(-15.5, 0), (-9, 9), (9, 9), (15.5, 0), (9, -9), (-9, -9)]
_PAIR = [(-9.5, 0, 2.5), (9.5, 0, 2.5)]
FACES: dict[str, tuple[Any, list[tuple]]] = {
    "A": (None, [(-6.35, 0, 2, 8.5, 0), (6.35, 0, 2, 7, 0)]),
    "B": (None, [(-6.35, 4, 2, 8.5, 0), (6.35, 4, 2, 7, 0), (0, -7.5, 2.7)]),
    "C": ([(-15, 0), (-11, 6), (11, 6), (15, 0), (11, -6), (-11, -6)], _PAIR),
    "D": (None, [(-9.5, -6, 2.8), (9.5, -6, 2.8), (0, 9, 3.8)]),
    "E": (_ROUND, [*_PAIR, (0, 10, 2.5)]),
    "F": (_ROUND, [*_PAIR, (0, 15, 5, 3, 0), (0, -15, 5, 3, 0)]),
    "G": (None, [(0, 10, 4.5, 8.5, 0), (-11, -9, 7, 4.5, 0), (11, -9, 7, 4.5, 0)]),
    "H": (None, [(-9.5, 5, 2.6), (9.5, 5, 2.6), (0, -8, 2.6)]),
    "I": (None, [(-7, 5, 2.2, 7.5, -30), (7, 5, 2.2, 7.5, 30), (0, -8.5, 2.2, 8, 0)]),
    "J": (_HEX, [(-9.5, 0, 2.4), (9.5, 0, 2.4), (0, -5, 2.4)]),
    "K": (_ROUND, [(-9.5, 3, 2.5), (9.5, 3, 2.5), (0, -8, 7, 4, 0)]),
    "L": (None, [(0, 11, 2.8), (0, 0, 2.8), (0, -11, 2.8)]),
    "M": (None, [(-12.7, -8, 3.8), (12.7, -8, 3.8), (0, 12, 4.8)]),
    "N": (_HEX, [(-9.5, 0, 2.5), (9.5, 0, 2.5), (0, 3, 2.5)]),
}


def draw(
    canvas: Any, letter: str, x: float, y: float, side: float, plate: Any, edge: Any, recess: Any, hole: Any
) -> None:
    """One, in a square of `side` with its lower left corner there, in those colors."""
    hollow, holes = FACES[letter]
    canvas.saveState()
    canvas.translate(x + side / 2, y + side / 2)
    canvas.scale(side / SIDE, side / SIDE)
    canvas.setStrokeColor(edge)
    canvas.setLineWidth(1)
    canvas.setFillColor(plate)
    canvas.roundRect(-SIDE / 2, -SIDE / 2, SIDE, SIDE, 5, fill=1)
    canvas.setFillColor(recess)
    if isinstance(hollow, list):
        path = canvas.beginPath()
        path.moveTo(*hollow[0])
        for corner in hollow[1:]:
            path.lineTo(*corner)
        path.close()
        canvas.drawPath(path, fill=1)
    elif hollow:
        canvas.circle(0, 0, hollow, fill=1)
    canvas.setFillColor(hole)
    for cx, cy, *size in holes:
        if len(size) == 1:
            canvas.circle(cx, cy, size[0], stroke=0, fill=1)
            continue
        wide, high, turned = size
        canvas.saveState()
        canvas.translate(cx, cy)
        canvas.rotate(turned)
        canvas.roundRect(-wide / 2, -high / 2, wide, high, 0.5, stroke=0, fill=1)
        canvas.restoreState()
    canvas.restoreState()
