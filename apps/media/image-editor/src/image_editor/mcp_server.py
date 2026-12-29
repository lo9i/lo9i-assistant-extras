"""MCP server over the library and the edits, over stdio. lo9i starts it (see server.yaml) with IMAGE_EDITOR_DIR set:

    IMAGE_EDITOR_DIR=/path image-editor-mcp
"""

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Image as Shown
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from PIL import Image
from pydantic import BaseModel, Field

from . import background, db, edits, files, library
from .edits import Unit
from .files import ImageError
from .library import Item, Version

INSTRUCTIONS = """\
Edits images: crop, resize, rotate, flip, convert, compress, annotate, blur a
region, remove the background.

- `image` is the full path of an image on this computer, such as an attachment
  of the conversation, or one of the library: its id, its page_path or a path
  a tool gave. An image from outside is copied to the library, and its file is
  never changed. Every edit is saved as a new version and returned, shown to
  the user.
- To edit the result again, give the `path` or `id` the last tool returned,
  not the first file: that would start over with another copy.
- Positions are from the top left corner, in pixels or, with unit percent,
  percentages of the width and height. A large image is seen scaled down, so
  pixels read off it are wrong: use percent for what was located by eye.
- page_path is where the image opens on the plugin's page, to edit it by hand.
"""

mcp = MCPServer("image-editor", instructions=INSTRUCTIONS)

READ_ONLY = ToolAnnotations(read_only_hint=True)

ImageArg = Annotated[str, Field(description="Full path of the image, or its id or page_path in the library")]
UnitArg = Annotated[Unit, Field(description="What positions and sizes are in: px, or percent of the width and height")]
FormatName = Literal["png", "jpeg", "webp", "gif", "bmp", "tiff"]
# A larger file than this is shown as a smaller copy.
_MAX_SHOWN = 8_000_000
_SHOWN_SIDE = 2400


@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    """A connection per call. What's wrong reaches the model as a tool error it can act on."""
    conn = db.connect()
    try:
        yield conn
    except ImageError as e:
        raise ToolError(str(e)) from None
    finally:
        conn.close()


def _result(item: Item, version: Version | None = None, **more: Any) -> list:
    """What an image is and where, with the image itself, which lo9i shows in the conversation."""
    version = version or item.latest
    return [library.summary(item, version) | more, _shown(version)]


def _shown(version: Version) -> Shown:
    data, kind = version.path.read_bytes(), version.format
    if kind not in files.ON_THE_WEB or len(data) > _MAX_SHOWN:
        picture = library.open_version(version).picture
        picture.thumbnail((_SHOWN_SIDE, _SHOWN_SIDE))
        kind = "WEBP" if files.see_through(picture) else "JPEG"
        data = files.encode(picture, kind, quality=85)
    return Shown(data=data, format=kind.lower())


def _edit(image: str, made_by: str, change: Callable[[Image.Image], Image.Image]) -> list:
    """Saves the image, changed, as a new version, in its own format."""
    with _db() as conn, library.asked(conn, image) as (item, version):
        opened = library.open_version(version)
        item = library.save(conn, item, change(opened.picture), opened.format, made_by)
        return _result(item, **_note(opened))


def _note(opened: files.Opened) -> dict[str, str]:
    return {"note": "It's an animation: only its first frame was edited."} if opened.animated else {}


# --- The library ---


@mcp.tool(annotations=READ_ONLY)
def list_images(limit: Annotated[int, Field(ge=1, le=200)] = 30) -> list[dict]:
    """The images of the library, the last changed first."""
    with _db() as conn:
        return [library.summary(item) for item in library.every(conn)[:limit]]


@mcp.tool(structured_output=False)
def add_image(image: ImageArg) -> list:
    """Add an image to the library as it is, for the user to edit it by hand at its page_path, or to know its size.
    One already there is only returned."""
    with _db() as conn, library.asked(conn, image) as (item, version):
        return _result(item, version)


# --- Shape and size ---


@mcp.tool(structured_output=False)
def crop(image: ImageArg, x: float, y: float, width: float, height: float, unit: UnitArg = "px") -> list:
    """Keep only a rectangle of an image: x, y is its top left corner."""
    return _edit(image, "crop", lambda p: edits.crop(p, edits.box(p, x, y, width, height, unit)))


@mcp.tool(structured_output=False)
def resize(
    image: ImageArg,
    width: Annotated[int | None, Field(description="In pixels")] = None,
    height: Annotated[int | None, Field(description="In pixels")] = None,
    percent: Annotated[float | None, Field(description="Instead of width and height: 50 is half the size")] = None,
    stretch: Annotated[bool, Field(description="Make it exactly width x height, out of proportion")] = False,
) -> list:
    """Change an image's size, in proportion. With both width and height, it's the largest that fits in them."""
    return _edit(image, "resize", lambda p: edits.resize(p, width, height, percent, stretch))


@mcp.tool(structured_output=False)
def rotate(image: ImageArg, degrees: Annotated[float, Field(description="Clockwise; negative the other way")]) -> list:
    """Turn an image. By other than quarter turns it grows to fit, with transparent corners."""
    return _edit(image, "rotate", lambda p: edits.rotate(p, degrees))


@mcp.tool(structured_output=False)
def flip(
    image: ImageArg,
    direction: Annotated[Literal["horizontal", "vertical"], Field(description="horizontal swaps left and right")],
) -> list:
    """Mirror an image."""
    return _edit(image, "flip", lambda p: edits.flip(p, direction))


# --- Files ---


@mcp.tool(structured_output=False)
def convert(
    image: ImageArg,
    format: FormatName,
    quality: Annotated[int, Field(ge=1, le=100, description="Of a jpeg or webp")] = files.QUALITY,
) -> list:
    """Change an image's format. JPEG and BMP have no transparency: it becomes white."""
    with _db() as conn, library.asked(conn, image) as (item, version):
        opened = library.open_version(version)
        data = files.encode(opened.picture, format.upper(), quality)
        item = library.save(conn, item, opened.picture, format.upper(), "convert", data)
        return _result(item, **_note(opened))


@mcp.tool(structured_output=False)
def compress(
    image: ImageArg,
    quality: Annotated[int, Field(ge=1, le=100, description="Of a jpeg or webp; lower is smaller")] = 80,
    max_kb: Annotated[int | None, Field(ge=1, description="Make the file fit in this many KB")] = None,
    max_side: Annotated[int | None, Field(ge=1, description="Longest side, in pixels")] = None,
    format: Annotated[
        Literal["png", "jpeg", "webp"] | None, Field(description="Absent keeps it; webp is the smallest")
    ] = None,
) -> list:
    """Make an image's file smaller. To fit in max_kb it lowers the quality first, then the size. A PNG gets up to 256
    colors; a photo in PNG gets much smaller as webp or jpeg."""
    with _db() as conn, library.asked(conn, image) as (item, version):
        opened = library.open_version(version)
        kind = format.upper() if format else opened.format
        if kind not in ("PNG", "JPEG", "WEBP"):
            kind = "WEBP"
        limit = max_kb * 1000 if max_kb else None
        picture, data = edits.compress(opened.picture, kind, quality, limit, max_side)
        if len(data) >= version.bytes and picture.size == opened.picture.size and not format:
            raise ToolError(
                f"It's already as small as this makes it: {version.bytes} bytes. "
                "Try a lower quality, max_kb, max_side or format webp."
            )
        item = library.save(conn, item, picture, kind, "compress", data)
        return _result(item, bytes_before=version.bytes, **_note(opened))


# --- Drawing ---


class ShapeArg(BaseModel):
    """One thing to draw."""

    type: Literal["circle", "rectangle", "arrow", "line", "text"]
    x: float = Field(description="Left edge of a circle's or rectangle's box or of a text; where an arrow or line starts")
    y: float = Field(description="Top edge of it, or where an arrow or line starts")
    width: float | None = Field(None, description="circle, rectangle: of its box")
    height: float | None = Field(None, description="circle, rectangle: of its box")
    x2: float | None = Field(None, description="arrow, line: where it ends; an arrow points there")
    y2: float | None = Field(None, description="arrow, line: where it ends")
    text: str = Field("", description="text: what it says")
    color: str = Field("#ff3b30", description="A name or a hex code")
    stroke_width: float | None = Field(None, description="Of the line, always in pixels; absent fits the image's size")
    font_size: float | None = Field(None, description="text: always in pixels; absent fits the image's size")
    fill: str | None = Field(None, description="Color inside a circle or rectangle, or behind a text")


@mcp.tool(structured_output=False)
def annotate(image: ImageArg, shapes: list[ShapeArg], unit: UnitArg = "px") -> list:
    """Draw on an image: circles (an ellipse in its box), rectangles, arrows, lines and text, in order. To circle
    something, give a box a little larger than it."""
    asked = [
        edits.Shape(
            s.type, s.x, s.y, s.width, s.height, s.x2, s.y2, s.text, s.color, s.stroke_width, s.font_size, s.fill
        )
        for s in shapes
    ]
    return _edit(image, "annotate", lambda p: edits.annotate(p, asked, unit))


class RegionArg(BaseModel):
    x: float
    y: float
    width: float
    height: float


@mcp.tool(structured_output=False)
def blur_region(
    image: ImageArg,
    regions: Annotated[list[RegionArg], Field(min_length=1, description="Rectangles; x, y is the top left corner")],
    mode: Literal["blur", "pixelate"] = "blur",
    strength: Annotated[int, Field(ge=1, le=100, description="How much is lost")] = 20,
    unit: UnitArg = "px",
) -> list:
    """Blur or pixelate parts of an image, like faces or license plates. For a password or a number that must not be
    recovered, cover it with annotate instead: a rectangle with fill."""

    def change(picture: Image.Image) -> Image.Image:
        for region in regions:
            part = edits.box(picture, region.x, region.y, region.width, region.height, unit)
            picture = edits.hide(picture, part, mode, strength)
        return picture

    return _edit(image, mode, change)


@mcp.tool(structured_output=False)
def remove_background(
    image: ImageArg,
    color: Annotated[str | None, Field(description="Put this color behind instead of nothing")] = None,
) -> list:
    """Take away what's behind the subject of an image, which becomes transparent. It runs on this computer; the first
    time it downloads its model (176 MB), which can take a few minutes."""
    return _edit(image, "remove_background", lambda p: background.remove(p, color))


def main() -> None:
    # Fail now on a bad folder, not on the first tool call.
    db.connect().close()
    mcp.run()


if __name__ == "__main__":
    main()
