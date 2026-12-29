import re
from itertools import pairwise
from pathlib import Path

import pytest
from conftest import encoded, picture
from fastapi.testclient import TestClient
from PIL import Image

from image_editor import library
from image_editor.web.app import create_app
from image_editor.words import TEXTS

STATIC = Path(__file__).parents[1] / "src" / "image_editor" / "web" / "static"


@pytest.fixture
def client():
    return TestClient(create_app())


def upload(client, image=None, name="Beach.png", format="PNG"):
    r = client.post("/images", files={"file": (name, encoded(image or picture(), format))})
    assert r.status_code == 200, r.text
    return r.json()


def test_the_page_is_in_the_apps_language_and_under_its_prefix(client):
    page = client.get("/?lang=es", headers={"X-Forwarded-Prefix": "/image-editor"}).text
    assert '<base href="/image-editor/">' in page and "Editor de imágenes" in page and "/_lo9i/ask-card.js" in page
    assert "Image editor" in client.get("/").text
    # Opened at an image, as lo9i does for ?path=images/3.
    assert 'data-open="3"' in client.get("/images/3").text


def test_uploading_and_saving_a_version(client):
    added = upload(client)
    assert (added["name"], added["version"], added["page_path"]) == ("Beach", 1, "images/1")
    drawn = encoded(picture(50, 40))
    saved = client.post("/images/1/versions?base=1", files={"file": ("image.png", drawn)}).json()
    assert (saved["version"], saved["width"], saved["height"]) == (2, 50, 40)
    assert [v["made_by"] for v in saved["versions"]] == ["original", "page"]
    listed = client.get("/library").json()
    assert [i["version"] for i in listed["images"]] == [2]


def test_a_saved_picture_keeps_its_format_unless_it_has_transparency(client):
    upload(client, format="JPEG", name="a.jpg")
    drawn = encoded(picture(mode="RGBA"))
    assert client.post("/images/1/versions?base=1", files={"file": drawn}).json()["format"] == "jpeg"
    erased = encoded(Image.new("RGBA", (10, 10), (0, 0, 0, 0)))
    assert client.post("/images/1/versions?base=1", files={"file": erased}).json()["format"] == "png"


def test_the_files_of_an_image(client):
    upload(client, format="TIFF", name="Scan.tiff")
    assert client.get("/images/1/file?v=1").headers["content-type"] == "image/png"
    whole = client.get("/images/1/file?v=1&download=true")
    assert whole.headers["content-type"] == "image/tiff" and "Scan.tiff" in whole.headers["content-disposition"]
    assert client.get("/images/1/thumb?v=1").headers["content-type"] == "image/webp"


def test_removing_takes_its_files_too(client, folder):
    upload(client)
    before = client.get("/library").json()["stamp"]
    assert client.delete("/images/1").status_code == 200
    assert not (folder / "images" / "1").exists()
    assert client.get("/library").json() != before
    gone = client.get("/images/1/details", headers={"X-Image-Editor-Language": "es"})
    assert gone.status_code == 404 and gone.json()["error"] == TEXTS["es"]["error_gone"]


def test_what_isnt_an_image_is_said(client):
    r = client.post("/images", files={"file": ("a.png", b"hello")})
    assert r.status_code == 400 and r.json()["error"] == TEXTS["en"]["error_unreadable"]


def test_every_change_has_another_stamp(client, conn):
    stamps = [library.stamp(conn)]
    upload(client)
    stamps.append(library.stamp(conn))
    client.post("/images/1/versions", files={"file": encoded(picture())})
    stamps.append(library.stamp(conn))
    client.delete("/images/1")
    stamps.append(library.stamp(conn))
    assert all(before != after for before, after in pairwise(stamps))


def test_both_languages_have_every_word_the_page_uses():
    assert TEXTS["en"].keys() == TEXTS["es"].keys()
    script = (STATIC / "page.js").read_text()
    used = set(re.findall(r"words\.(\w+)", script)) | set(re.findall(r'say\("(\w+)"', script))
    assert used <= TEXTS["en"].keys()
    tools = {"crop", "resize", "rotate", "flip", "convert", "compress", "annotate", "blur", "pixelate", "remove_background"}
    assert {f"by_{name}" for name in tools | {"original", "page"}} <= TEXTS["en"].keys()
