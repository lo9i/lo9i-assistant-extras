"""Reading and writing image files with Pillow: what the library, the tools and the page share."""

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

# The formats an image is written in, with the extension and media type of their files.
EXTENSIONS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp", "GIF": "gif", "BMP": "bmp", "TIFF": "tiff"}
MEDIA_TYPES = {
    "PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif", "BMP": "image/bmp",
    "TIFF": "image/tiff",
}  # fmt: skip
# Those every browser shows.
ON_THE_WEB = ("PNG", "JPEG", "WEBP", "GIF")
WITHOUT_TRANSPARENCY = ("JPEG", "BMP")
QUALITY = 92
# A picture larger than this (a decompression bomb, or a poster scan) isn't opened: 100 megapixels take 400 MB.
MAX_PIXELS = 100_000_000


class ImageError(Exception):
    """Something about an image or what was asked of it, said so the caller can correct it. `key` names the page's
    words for it (words.py), when a person can cause it there."""

    def __init__(self, message: str, key: str = "") -> None:
        super().__init__(message)
        self.key = key


class NotFound(ImageError):
    pass


@dataclass(frozen=True)
class Opened:
    """An image as it's edited: upright, in RGB or RGBA."""

    picture: Image.Image
    format: str
    # Only the first frame of an animation is edited.
    animated: bool


def open_image(source: Path | bytes) -> Opened:
    try:
        with Image.open(io.BytesIO(source) if isinstance(source, bytes) else source) as image:
            if image.width * image.height > MAX_PIXELS:
                raise ImageError(f"the image is too large: {image.width}x{image.height}", "too_large")
            animated = getattr(image, "is_animated", False)
            kind = image.format if image.format in EXTENSIONS else "PNG"
            profile = image.info.get("icc_profile") if image.mode in ("RGB", "RGBA", "P") else None
            picture = _plain(ImageOps.exif_transpose(image))
    except Image.DecompressionBombError:
        raise ImageError("the image is too large", "too_large") from None
    except (OSError, ValueError, SyntaxError) as e:
        raise ImageError(f"not an image this can read ({', '.join(EXTENSIONS)}): {e}", "unreadable") from None
    # Only what says how its colors look is kept: where and with what a photo was taken isn't.
    picture.info = {"icc_profile": profile} if profile else {}
    return Opened(picture, kind, animated)


def _plain(image: Image.Image) -> Image.Image:
    transparent = image.mode in ("RGBA", "LA", "PA", "La", "RGBa") or "transparency" in image.info
    if image.mode.startswith("I;16"):
        # Pillow's own conversion cuts 16 bits at 255, which leaves the picture white.
        image = image.point(lambda v: v / 256).convert("L")
    return image.convert("RGBA" if transparent else "RGB")


def see_through(picture: Image.Image) -> bool:
    """Whether any of it is transparent."""
    return picture.mode == "RGBA" and picture.getchannel("A").getextrema()[0] < 255


def encode(picture: Image.Image, format: str, quality: int = QUALITY) -> bytes:
    """The file's content. A format without transparency gets white behind it."""
    options: dict[str, Any] = {}
    if profile := picture.info.get("icc_profile"):
        options["icc_profile"] = profile
    if format in WITHOUT_TRANSPARENCY:
        picture = on_color(picture, "white")
    if format in ("JPEG", "WEBP"):
        options["quality"] = quality
    if format in ("JPEG", "PNG"):
        options["optimize"] = True
    out = io.BytesIO()
    try:
        picture.save(out, format, **options)
    except (OSError, ValueError) as e:
        # WebP holds up to 16383 pixels a side, JPEG 65535.
        raise ImageError(f"couldn't write it as {format}: {e}") from None
    return out.getvalue()


def on_color(picture: Image.Image, color: str | tuple[int, int, int]) -> Image.Image:
    """The picture over a plain color, without transparency."""
    if picture.mode == "RGB":
        return picture
    rgba = picture.convert("RGBA")
    out = Image.new("RGB", rgba.size, color)
    out.paste(rgba, mask=rgba.getchannel("A"))
    return out
