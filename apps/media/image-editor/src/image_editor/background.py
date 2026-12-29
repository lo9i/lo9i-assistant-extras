"""Taking a picture's background away with U²-Net (github.com/xuebinqin/U-2-Net, Apache-2.0), a model that finds what
the picture is of. It runs on this computer, and is downloaded once, the first time, from the rembg project's releases
into the plugin's data folder (server.yaml's downloads). It's run with onnxruntime itself: rembg brings many packages
this doesn't need."""

import hashlib
import os
import tempfile
import threading
from functools import cache
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from PIL import Image

from . import db
from .edits import color as parse_color
from .files import ImageError, on_color

MODEL_URL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx"
MODEL_SHA256 = "8d10d2f3bb75ae3b6d527c77944fc5e7dcd94b29809d47a739a7a728a912b491"
# The square the model looks at, and how its colors are scaled (its own training's).
_SIDE = 320
_MEAN = (0.485, 0.456, 0.406)
_STD = (0.229, 0.224, 0.225)

_downloading = threading.Lock()


def model_path() -> Path:
    return db.folder() / "models" / "u2net.onnx"


def ensure_model() -> Path:
    """Downloads it if it isn't there. It has its name only once it's whole and checked."""
    path = model_path()
    with _downloading:
        if path.is_file():
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=path.parent, prefix="u2net-", suffix=".part")
        part = Path(name)
        try:
            digest = hashlib.sha256()
            with os.fdopen(handle, "wb") as out, httpx.stream("GET", MODEL_URL, follow_redirects=True, timeout=60) as got:
                got.raise_for_status()
                for piece in got.iter_bytes(1 << 20):
                    digest.update(piece)
                    out.write(piece)
            if digest.hexdigest() != MODEL_SHA256:
                raise ImageError("the model that finds the background came damaged; try again")
            part.replace(path)
        except httpx.HTTPError as e:
            raise ImageError(f"couldn't download the model that finds the background (176 MB): {e}") from None
        finally:
            part.unlink(missing_ok=True)
    return path


@cache
def _session(path: Path) -> Any:
    try:
        import onnxruntime
    except ImportError:
        raise ImageError("taking a background away doesn't work on Macs with an Intel processor") from None
    return onnxruntime.InferenceSession(str(path), providers=["CPUExecutionProvider"])


def subject(picture: Image.Image) -> Image.Image:
    """How much each pixel is of what the picture is of, from 0 (background) to 255."""
    small = on_color(picture, "white").resize((_SIDE, _SIDE), Image.Resampling.LANCZOS)
    pixels = np.asarray(small, dtype=np.float32)
    pixels = (pixels / max(float(pixels.max()), 1e-6) - np.array(_MEAN, np.float32)) / np.array(_STD, np.float32)
    session = _session(ensure_model())
    found = session.run(None, {session.get_inputs()[0].name: pixels.transpose(2, 0, 1)[None]})[0][0, 0]
    low, high = float(found.min()), float(found.max())
    mask = (found - low) / max(high - low, 1e-6) * 255
    return Image.fromarray(mask.astype(np.uint8)).resize(picture.size, Image.Resampling.LANCZOS)


def remove(picture: Image.Image, color: str | None = None) -> Image.Image:
    """What the picture is of, on nothing, or on a plain color."""
    behind = parse_color(color)[:3] if color else None
    mask = subject(picture)
    out = picture.convert("RGBA")
    # What was already transparent stays so.
    alpha = np.asarray(out.getchannel("A"), np.uint16) * np.asarray(mask, np.uint16) // 255
    out.putalpha(Image.fromarray(alpha.astype(np.uint8)))
    out = on_color(out, behind) if behind else out
    out.info = dict(picture.info)
    return out
