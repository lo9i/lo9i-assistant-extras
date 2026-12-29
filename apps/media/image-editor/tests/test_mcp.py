import asyncio
import base64
import hashlib
import io
import json
import re
from pathlib import Path

import httpx
import numpy as np
import pytest
import yaml
from conftest import encoded, picture
from mcp import Client
from PIL import Image

from image_editor import background
from image_editor.mcp_server import mcp


def call(name: str, **args):
    async def run():
        async with Client(mcp) as client:
            return await client.call_tool(name, args)

    return asyncio.run(run())


def payload(result) -> dict:
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


def shown(result) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(result.content[1].data)))


def test_an_edit_is_saved_in_the_library_and_shown(photo, folder):
    before = photo.read_bytes()
    result = call("crop", image=str(photo), x=0, y=0, width=50, height=50, unit="percent")
    said = payload(result)
    assert (said["name"], said["version"], said["width"], said["height"]) == ("My photo", 2, 100, 50)
    # Where it is on the page, for a link to it.
    assert said["page_path"] == "images/1"
    assert Path(said["path"]).is_relative_to(folder) and Path(said["path"]).is_file()
    assert shown(result).size == (100, 50) and result.content[1].mime_type == "image/png"
    assert photo.read_bytes() == before


def test_edits_go_on_from_a_path_an_id_or_a_page_path(photo):
    first = payload(call("add_image", image=str(photo)))
    turned = payload(call("rotate", image=first["path"], degrees=90))
    assert (turned["id"], turned["version"], turned["width"]) == (1, 2, 100)
    assert payload(call("flip", image="1", direction="vertical"))["width"] == 100
    assert payload(call("resize", image="images/1", width=50))["version"] == 4
    # From an earlier version.
    assert payload(call("resize", image=first["path"], width=50))["height"] == 25
    assert len(call("list_images").structured_content["result"]) == 1


def test_an_edit_that_fails_leaves_nothing(photo, tmp_path):
    failed = call("crop", image=str(photo), x=900, y=0, width=5, height=5)
    assert failed.is_error and "200x100" in failed.content[0].text
    assert call("list_images").structured_content["result"] == []
    assert call("add_image", image=str(tmp_path / "no.png")).is_error
    assert call("add_image", image="photo.png").is_error
    assert call("add_image", image="7").is_error


def test_converting_and_compressing(photo):
    result = call("convert", image=str(photo), format="jpeg")
    assert payload(result)["format"] == "jpeg" and result.content[1].mime_type == "image/jpeg"
    # Browsers don't show a TIFF: the conversation gets a copy they do.
    assert call("convert", image="1", format="tiff").content[1].mime_type == "image/jpeg"
    noise = photo.with_name("noise.png")
    noise.write_bytes(encoded(Image.effect_noise((600, 400), 90).convert("RGB")))
    said = payload(call("compress", image=str(noise), max_kb=30, format="webp"))
    assert said["bytes"] <= 30_000 < said["bytes_before"]


def test_drawing_and_hiding(photo):
    result = call("annotate", image=str(photo), shapes=[
        {"type": "circle", "x": 120, "y": 10, "width": 60, "height": 60},
        {"type": "text", "x": 10, "y": 60, "text": "Aquí", "fill": "black", "color": "white"},
    ])  # fmt: skip
    assert payload(result)["version"] == 2
    assert shown(result).getpixel((121, 40))[:3] == (255, 59, 48)
    hidden = payload(call("blur_region", image="1", regions=[{"x": 0, "y": 0, "width": 50, "height": 50}], mode="pixelate"))
    assert hidden["version"] == 3


def test_a_jpeg_with_transparent_corners_becomes_a_png(tmp_path):
    path = tmp_path / "a.jpg"
    path.write_bytes(encoded(picture(), "JPEG"))
    assert payload(call("rotate", image=str(path), degrees=90))["format"] == "jpeg"
    assert payload(call("rotate", image=str(path), degrees=10))["format"] == "png"


def test_removing_the_background(photo, monkeypatch):
    # The model's answer: the left half is the subject.
    class Session:
        def get_inputs(self):
            return [type("Input", (), {"name": "in"})]

        def run(self, _, given):
            assert given["in"].shape == (1, 3, 320, 320)
            found = np.zeros((1, 1, 320, 320), np.float32)
            found[..., :160] = 1
            return [found]

    monkeypatch.setattr(background, "ensure_model", lambda: Path("model"))
    monkeypatch.setattr(background, "_session", lambda path: Session())
    alone = shown(call("remove_background", image=str(photo)))
    assert alone.getpixel((10, 50))[3] == 255 and alone.getpixel((190, 50))[3] == 0
    on_red = shown(call("remove_background", image=str(photo), color="red"))
    assert on_red.getpixel((190, 50))[:3] == (255, 0, 0)


def test_the_model_is_kept_only_when_it_came_whole(folder, monkeypatch):
    def answering(content):
        transport = httpx.MockTransport(lambda request: httpx.Response(200, content=content))
        client = httpx.Client(transport=transport)
        monkeypatch.setattr(background.httpx, "stream", client.stream)

    monkeypatch.setattr(background, "MODEL_SHA256", hashlib.sha256(b"model").hexdigest())
    answering(b"mod")
    with pytest.raises(background.ImageError, match="damaged"):
        background.ensure_model()
    assert list((folder / "models").iterdir()) == []
    answering(b"model")
    path = background.ensure_model()
    assert path.read_bytes() == b"model"
    # server.yaml tells lo9i where it is, for its disk use.
    declared = yaml.safe_load((Path(__file__).parents[1] / "server.yaml").read_text())["downloads"]
    assert Path(declared["default"].replace("{data}", str(folder))) == path.parent
    assert re.fullmatch(declared["files"][0], path.name)


def test_only_listing_is_read_only():
    async def run():
        async with Client(mcp) as client:
            return (await client.list_tools()).tools

    tools = asyncio.run(run())
    assert {t.name for t in tools if t.annotations and t.annotations.read_only_hint} == {"list_images"}
    assert {t.name for t in tools} == {
        "list_images", "add_image", "crop", "resize", "rotate", "flip", "convert", "compress", "annotate",
        "blur_region", "remove_background",
    }  # fmt: skip
