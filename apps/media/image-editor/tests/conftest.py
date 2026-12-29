import io

import pytest
from PIL import Image

from image_editor import db


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_EDITOR_DIR", str(tmp_path / "data"))
    return tmp_path / "data"


@pytest.fixture
def conn():
    conn = db.connect()
    yield conn
    conn.close()


def picture(width=200, height=100, color="white", mode="RGB") -> Image.Image:
    """Plain, with its top left quarter blue, to tell which way it's turned."""
    image = Image.new(mode, (width, height), color)
    image.paste("blue", (0, 0, width // 2, height // 2))
    return image


def encoded(image: Image.Image, format="PNG", **options) -> bytes:
    out = io.BytesIO()
    image.save(out, format, **options)
    return out.getvalue()


@pytest.fixture
def photo(tmp_path):
    """An image outside the library, as an attachment is."""
    path = tmp_path / "My photo.png"
    path.write_bytes(encoded(picture()))
    return path
