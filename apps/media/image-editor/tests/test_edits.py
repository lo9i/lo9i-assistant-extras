import pytest
from conftest import encoded, picture
from PIL import Image

from image_editor import edits, files
from image_editor.edits import Shape
from image_editor.files import ImageError

BLUE, WHITE, RED = (0, 0, 255), (255, 255, 255), (255, 0, 0)


def test_a_region_is_in_pixels_or_percent_and_cut_at_the_edges():
    image = picture()
    assert edits.box(image, 10, 20, 30, 40, "px").edges == (10, 20, 40, 60)
    assert edits.box(image, 50, 50, 25, 50, "percent").edges == (100, 50, 150, 100)
    assert edits.box(image, -10, 90, 1000, 1000, "px").edges == (0, 90, 200, 100)
    with pytest.raises(ImageError, match="200x100"):
        edits.box(image, 300, 0, 10, 10, "px")


@pytest.mark.parametrize(
    ("asked", "size"),
    [
        ((100, None, None, False), (100, 50)),
        ((None, 50, None, False), (100, 50)),
        ((100, 100, None, False), (100, 50)),
        ((100, 100, None, True), (100, 100)),
        ((None, None, 150, False), (300, 150)),
    ],
)
def test_resizing_keeps_proportions_unless_stretched(asked, size):
    assert edits.resize(picture(), *asked).size == size


@pytest.mark.parametrize("asked", [(None, None, None), (100, None, 50), (0, None, None), (90_000, None, None)])
def test_a_size_that_makes_no_sense_is_refused(asked):
    with pytest.raises(ImageError):
        edits.resize(picture(), *asked, stretch=False)


def test_turning_is_clockwise():
    right = edits.rotate(picture(), 90)
    assert right.size == (100, 200)
    assert (right.getpixel((99, 0)), right.getpixel((0, 0))) == (BLUE, WHITE)
    assert edits.rotate(picture(), -90).getpixel((0, 199)) == BLUE
    tilted = edits.rotate(picture(), 30)
    assert tilted.width > 200 and tilted.getpixel((0, 0))[3] == 0


def test_flipping():
    assert edits.flip(picture(), "horizontal").getpixel((199, 0)) == BLUE
    assert edits.flip(picture(), "vertical").getpixel((0, 99)) == BLUE


@pytest.mark.parametrize("how", ["blur", "pixelate"])
def test_hiding_changes_only_the_region(how):
    image = picture()
    out = edits.hide(image, edits.box(image, 80, 30, 40, 40, "px"), how, 40)
    assert out.crop((80, 30, 120, 70)).tobytes() != image.crop((80, 30, 120, 70)).tobytes()
    assert out.crop((0, 0, 80, 100)).tobytes() == image.crop((0, 0, 80, 100)).tobytes()


def test_shapes_are_drawn_where_asked():
    image = Image.new("RGB", (200, 100), "white")
    out = edits.annotate(image, [
        Shape("rectangle", 10, 10, 40, 40, color="red", stroke=4),
        Shape("circle", 100, 10, 40, 40, color="red", stroke=4, fill="blue"),
        Shape("line", 10, 80, x2=90, y2=80, color="red", stroke=4),
        Shape("arrow", 110, 80, x2=190, y2=80, color="red", stroke=4),
    ], "px")  # fmt: skip
    assert out.getpixel((11, 30)) == RED and out.getpixel((30, 30)) == WHITE
    assert out.getpixel((120, 30)) == BLUE and out.getpixel((101, 11)) == WHITE
    assert out.getpixel((50, 80)) == RED
    # Its head is wider than its line, and points at its end.
    assert out.getpixel((174, 85)) == RED and out.getpixel((130, 85)) == WHITE
    assert image.getpixel((11, 30)) == WHITE


def test_percent_and_text_with_accents():
    image = Image.new("RGB", (400, 200), "white")
    out = edits.annotate(image, [Shape("text", 50, 50, text="Ñandú", color="black", size=40)], "percent")
    changed = Image.eval(out.convert("L"), lambda v: 255 - v).getbbox()
    assert changed and changed[0] >= 195 and changed[1] >= 95


@pytest.mark.parametrize(
    ("shape", "why"),
    [
        (Shape("arrow", 1, 1), "x2 and y2"),
        (Shape("circle", 1, 1), "width and height"),
        (Shape("text", 1, 1), "needs text"),
        (Shape("line", 1, 1, x2=50, y2=50, color="reddish"), "not a color"),
        (Shape("rectangle", 500, 500, 10, 10), "outside"),
    ],
)
def test_a_shape_that_cant_be_drawn_says_why(shape, why):
    with pytest.raises(ImageError, match=f"shape 1 .*{why}"):
        edits.annotate(picture(), [shape], "px")


def test_compressing_fits_in_what_was_asked():
    noise = Image.effect_noise((600, 400), 90).convert("RGB")
    for format in ("JPEG", "WEBP", "PNG"):
        smaller, data = edits.compress(noise, format, 80, 20_000, None)
        assert len(data) <= 20_000 and files.open_image(data).picture.size == smaller.size
    assert edits.compress(noise, "JPEG", 80, None, 300)[0].size == (300, 200)


def test_opening_turns_a_photo_upright_and_drops_where_it_was_taken():
    exif = Image.Exif()
    exif[0x0112] = 6
    opened = files.open_image(encoded(picture(), "JPEG", exif=exif))
    assert (opened.format, opened.picture.size) == ("JPEG", (100, 200))
    assert not Image.open(__import__("io").BytesIO(files.encode(opened.picture, "JPEG"))).getexif()


def test_sixteen_bits_keep_their_grays():
    opened = files.open_image(encoded(Image.new("I;16", (4, 4), 32768)))
    assert opened.picture.getpixel((0, 0)) == (128, 128, 128)


def test_what_isnt_an_image_is_refused(monkeypatch):
    with pytest.raises(ImageError, match="not an image"):
        files.open_image(b"hello")
    monkeypatch.setattr(files, "MAX_PIXELS", 100)
    with pytest.raises(ImageError, match="too large"):
        files.open_image(encoded(picture()))
