"""What the tools do to a picture: each takes one, in RGB or RGBA, and gives a new one."""

import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont, ImageOps

from . import files
from .files import ImageError

Unit = Literal["px", "percent"]

# Inter (rsms.me/inter, SIL Open Font License, fonts/OFL.txt): Pillow's own font has no accents.
FONT = Path(__file__).parent / "fonts" / "Inter.ttc"
MAX_SIDE = 16_000
# Shapes are drawn this many times larger and scaled down, for smooth edges, unless that takes too many pixels.
_SMOOTH = 4
_SMOOTH_PIXELS = 40_000_000


@dataclass(frozen=True)
class Box:
    """A part of a picture, in pixels from its top left corner."""

    left: int
    top: int
    right: int
    bottom: int

    @property
    def size(self) -> tuple[int, int]:
        return self.right - self.left, self.bottom - self.top

    @property
    def edges(self) -> tuple[int, int, int, int]:
        return self.left, self.top, self.right, self.bottom


def box(picture: Image.Image, x: float, y: float, width: float, height: float, unit: Unit) -> Box:
    """The part of the picture asked for, cut at its edges. Raises ImageError when none of it is inside."""
    wide, high = _scale(picture, unit)
    left, top = round(x * wide), round(y * high)
    right, bottom = round((x + width) * wide), round((y + height) * high)
    inside = Box(max(left, 0), max(top, 0), min(right, picture.width), min(bottom, picture.height))
    if min(inside.size) < 1:
        raise ImageError(f"that region has nothing of the image, which is {picture.width}x{picture.height} pixels")
    return inside


def _scale(picture: Image.Image, unit: Unit) -> tuple[float, float]:
    return (picture.width / 100, picture.height / 100) if unit == "percent" else (1, 1)


def _like(picture: Image.Image, edited: Image.Image) -> Image.Image:
    """Edited, with what the picture says of its colors."""
    edited.info = dict(picture.info)
    return edited


def _checked(width: float, height: float) -> tuple[int, int]:
    size = max(1, round(width)), max(1, round(height))
    if max(size) > MAX_SIDE or size[0] * size[1] > files.MAX_PIXELS:
        raise ImageError(f"{size[0]}x{size[1]} is too large: up to {MAX_SIDE} pixels a side", "too_large")
    return size


# --- Shape and size ---


def crop(picture: Image.Image, part: Box) -> Image.Image:
    return _like(picture, picture.crop(part.edges))


def resize(
    picture: Image.Image, width: int | None, height: int | None, percent: float | None, stretch: bool
) -> Image.Image:
    """To a width, a height or a percentage, in proportion. With both, the largest that fits in them, or exactly them
    with `stretch`."""
    if percent is not None:
        if width is not None or height is not None:
            raise ImageError("give percent, or width and height, not both")
        factors = (percent / 100, percent / 100)
    elif width is None and height is None:
        raise ImageError("give width, height or percent")
    else:
        asked = [w / of for w, of in ((width, picture.width), (height, picture.height)) if w is not None]
        factors = (asked[0], asked[-1]) if stretch else (min(asked), min(asked))
    if min(factors) <= 0:
        raise ImageError("the new size must be more than 0")
    size = _checked(picture.width * factors[0], picture.height * factors[1])
    return _like(picture, picture.resize(size, Image.Resampling.LANCZOS))


_TURNS = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}


def rotate(picture: Image.Image, degrees: float) -> Image.Image:
    """Clockwise. By other than quarter turns the picture grows to fit, its new corners transparent."""
    degrees %= 360
    if degrees == 0:
        return _like(picture, picture.copy())
    if degrees in _TURNS:
        return _like(picture, picture.transpose(_TURNS[int(degrees)]))
    turned = picture.convert("RGBA").rotate(-degrees, Image.Resampling.BICUBIC, expand=True)
    return _like(picture, turned)


def flip(picture: Image.Image, direction: Literal["horizontal", "vertical"]) -> Image.Image:
    return _like(picture, ImageOps.mirror(picture) if direction == "horizontal" else ImageOps.flip(picture))


# --- Hiding a part ---


def hide(picture: Image.Image, part: Box, how: Literal["blur", "pixelate"], strength: int) -> Image.Image:
    """Blurs a part or draws it in large squares. `strength`, 1 to 100, is how much of the part's shorter side each
    square, or the blur's reach, takes."""
    piece = picture.crop(part.edges)
    reach = max(2, round(min(part.size) * strength / 100))
    if how == "blur":
        piece = piece.filter(ImageFilter.GaussianBlur(reach))
    else:
        small = max(1, math.ceil(piece.width / reach)), max(1, math.ceil(piece.height / reach))
        piece = piece.resize(small, Image.Resampling.BOX).resize(piece.size, Image.Resampling.NEAREST)
    out = picture.copy()
    out.paste(piece, part.edges[:2])
    return _like(picture, out)


# --- Drawing on it ---


@dataclass(frozen=True)
class Shape:
    """What to draw, in the picture's pixels or percentages of its sides (`unit`)."""

    kind: Literal["circle", "rectangle", "arrow", "line", "text"]
    x: float
    y: float
    width: float | None = None
    height: float | None = None
    x2: float | None = None
    y2: float | None = None
    text: str = ""
    color: str = "#ff3b30"
    stroke: float | None = None
    size: float | None = None
    fill: str | None = None


def color(text: str) -> tuple[int, int, int, int]:
    try:
        return ImageColor.getcolor(text, "RGBA")  # type: ignore[return-value]
    except ValueError:
        raise ImageError(f"not a color: {text!r}. Give a name (red) or a hex code (#ff3b30)") from None


def annotate(picture: Image.Image, shapes: list[Shape], unit: Unit) -> Image.Image:
    if not shapes:
        raise ImageError("give at least one shape to draw")
    out = picture.convert("RGBA")
    for number, shape in enumerate(shapes, 1):
        try:
            _draw(out, shape, unit)
        except ImageError as e:
            raise ImageError(f"shape {number} ({shape.kind}): {e}") from None
    return _like(picture, out if picture.mode == "RGBA" else out.convert("RGB"))


def default_stroke(size: tuple[int, int]) -> int:
    """A line that shows on a picture of this size without covering it."""
    return max(2, round(max(size) / 200))


def _draw(picture: Image.Image, shape: Shape, unit: Unit) -> None:
    ink, fill = color(shape.color), color(shape.fill) if shape.fill else None
    stroke = shape.stroke if shape.stroke is not None else default_stroke(picture.size)
    if stroke <= 0:
        raise ImageError("its stroke must be more than 0")
    wide, high = _scale(picture, unit)
    x, y = shape.x * wide, shape.y * high
    if shape.kind == "text":
        return _write(picture, x, y, shape, ink, fill)
    if shape.kind in ("arrow", "line"):
        if shape.x2 is None or shape.y2 is None:
            raise ImageError("needs x2 and y2, where it ends")
        end = shape.x2 * wide, shape.y2 * high
        if math.dist((x, y), end) < 1:
            raise ImageError("its two ends are the same point")
        if shape.kind == "line":
            return _smooth(picture, _around([(x, y), end], stroke), lambda d, at: _segment(d, at, (x, y), end, stroke, ink))
        return _smooth(
            picture, _around([(x, y), end], _head(stroke, (x, y), end) + stroke),
            lambda d, at: _arrow(d, at, (x, y), end, stroke, ink),
        )  # fmt: skip
    if not shape.width or not shape.height or shape.width < 0 or shape.height < 0:
        raise ImageError("needs width and height, of the box it fills")
    corner = x + shape.width * wide, y + shape.height * high

    def outline(draw: ImageDraw.ImageDraw, at: "At") -> None:
        edges = [*at(x, y), *at(*corner)]
        method = draw.ellipse if shape.kind == "circle" else draw.rectangle
        method(edges, fill=fill, outline=ink, width=max(1, round(stroke * at.scale)))

    _smooth(picture, _around([(x, y), corner], stroke), outline)


@dataclass(frozen=True)
class At:
    """Where a point of the picture is on the larger copy a shape is drawn on."""

    left: int
    top: int
    scale: int

    def __call__(self, x: float, y: float) -> tuple[float, float]:
        return (x - self.left) * self.scale, (y - self.top) * self.scale


def _around(points: list[tuple[float, float]], margin: float) -> tuple[float, float, float, float]:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin


def _smooth(
    picture: Image.Image, area: tuple[float, float, float, float], draw: Callable[[ImageDraw.ImageDraw, At], None]
) -> None:
    """Draws on the part of the picture `area` covers, with smooth edges: Pillow's own are jagged."""
    left, top = max(0, math.floor(area[0])), max(0, math.floor(area[1]))
    right, bottom = min(picture.width, math.ceil(area[2])), min(picture.height, math.ceil(area[3]))
    if right <= left or bottom <= top:
        raise ImageError(f"it's outside the image, which is {picture.width}x{picture.height} pixels")
    width, height = right - left, bottom - top
    scale = _SMOOTH
    while scale > 1 and width * height * scale * scale > _SMOOTH_PIXELS:
        scale -= 1
    layer = Image.new("RGBA", (width * scale, height * scale), (0, 0, 0, 0))
    draw(ImageDraw.Draw(layer), At(left, top, scale))
    if scale > 1:
        layer = layer.resize((width, height), Image.Resampling.BOX)
    picture.alpha_composite(layer, (left, top))


def _segment(
    draw: ImageDraw.ImageDraw, at: At, start: tuple[float, float], end: tuple[float, float], stroke: float,
    ink: tuple[int, int, int, int],
) -> None:  # fmt: skip
    """A line with round ends."""
    half = stroke * at.scale / 2
    points = [at(*start), at(*end)]
    draw.line(points, fill=ink, width=max(1, round(stroke * at.scale)))
    for px, py in points:
        draw.ellipse([px - half, py - half, px + half, py + half], fill=ink)


def _head(stroke: float, start: tuple[float, float], end: tuple[float, float]) -> float:
    """How long an arrow's head is: a short arrow's takes up to half of it."""
    return min(stroke * 5, math.dist(start, end) / 2)


def _arrow(
    draw: ImageDraw.ImageDraw, at: At, start: tuple[float, float], end: tuple[float, float], stroke: float,
    ink: tuple[int, int, int, int],
) -> None:  # fmt: skip
    """Pointing at `end`."""
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    long = _head(stroke, start, end)
    neck = end[0] - long * 0.8 * math.cos(angle), end[1] - long * 0.8 * math.sin(angle)
    _segment(draw, at, start, neck, stroke, ink)
    sides = [
        (end[0] - long * math.cos(angle + turn), end[1] - long * math.sin(angle + turn)) for turn in (0.45, -0.45)
    ]  # fmt: skip
    draw.polygon([at(*end), at(*sides[0]), at(*sides[1])], fill=ink)


def _write(
    picture: Image.Image, x: float, y: float, shape: Shape, ink: tuple[int, int, int, int],
    fill: tuple[int, int, int, int] | None,
) -> None:  # fmt: skip
    """Text whose top left corner is at x, y, over a box of `fill` when given."""
    if not shape.text.strip():
        raise ImageError("needs text")
    size = shape.size if shape.size is not None else max(14, max(picture.size) / 30)
    if not 1 <= size <= 2000:
        raise ImageError("its size must be between 1 and 2000 pixels")
    font = ImageFont.truetype(FONT, round(size))
    layer = Image.new("RGBA", picture.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    edges = draw.multiline_textbbox((x, y), shape.text, font=font)
    if edges[0] >= picture.width or edges[1] >= picture.height or edges[2] <= 0 or edges[3] <= 0:
        raise ImageError(f"it's outside the image, which is {picture.width}x{picture.height} pixels")
    if fill:
        pad = size / 4
        draw.rounded_rectangle([edges[0] - pad, edges[1] - pad, edges[2] + pad, edges[3] + pad], size / 5, fill=fill)
    draw.multiline_text((x, y), shape.text, font=font, fill=ink)
    picture.alpha_composite(layer)


# --- Smaller files ---

_LOWEST_QUALITY = 40
_QUALITY_STEP = 8


def compress(
    picture: Image.Image, format: str, quality: int, max_bytes: int | None, max_side: int | None
) -> tuple[Image.Image, bytes]:
    """The picture and its file, made smaller: at `quality`, and, to fit in `max_bytes`, at a lower one and then with
    fewer pixels. A PNG, which has no quality, gets up to 256 colors."""
    if max_side is not None and max(picture.size) > max_side:
        picture = resize(picture, max_side, max_side, None, stretch=False)
    data = _small(picture, format, quality)
    while max_bytes is not None and len(data) > max_bytes:
        if format in ("JPEG", "WEBP") and quality > _LOWEST_QUALITY:
            quality = max(_LOWEST_QUALITY, quality - _QUALITY_STEP)
        elif max(picture.size) > 64:
            picture = resize(picture, None, None, 85, stretch=False)
        else:
            raise ImageError(f"it can't be made to fit in {max_bytes // 1000} KB")
        data = _small(picture, format, quality)
    return picture, data


def _small(picture: Image.Image, format: str, quality: int) -> bytes:
    if format != "PNG":
        return files.encode(picture, format, quality)
    # Only the octree takes transparency.
    few = _like(picture, picture.quantize(256, method=Image.Quantize.FASTOCTREE))
    return min(files.encode(few, "PNG"), files.encode(picture, "PNG"), key=len)
