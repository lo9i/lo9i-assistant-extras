"""The page's scripts in a real browser: selecting, and what's done with a selection. Skipped without Playwright's
Chromium (uv run playwright install chromium)."""

import io
import re
import socket
import threading
import time

from pathlib import Path

import pytest
import uvicorn
from conftest import encoded, picture
from PIL import Image
from playwright.sync_api import Error, sync_playwright

from image_editor import db, library
from image_editor.web.app import create_app

BLUE, WHITE, NOTHING = (0, 0, 255, 255), (255, 255, 255, 255), (0, 0, 0, 0)


# lo9i serves these to every page (its docs/page-assets.md); here they come from its checkout, beside this repository's.
LO9I_ASSETS = Path(__file__).parents[5] / "lo9i/src/lo9i/daemon/page_assets"


def _with_lo9i(context):
    """The page as lo9i serves it, with its styles and its cards."""
    if not LO9I_ASSETS.is_dir():
        pytest.skip(f"no lo9i checkout at {LO9I_ASSETS}")
    context.route("**/_lo9i/*", lambda route: route.fulfill(path=LO9I_ASSETS / route.request.url.rsplit("/", 1)[1]))
    return context


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except Error as e:
            pytest.skip(f"no Chromium: {e.message.splitlines()[0]}")
        yield browser
        browser.close()


@pytest.fixture
def address():
    sock = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(create_app(), log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    server.should_exit = True
    thread.join(5)


class Page:
    """The page with an image open, whose places are in the image's own pixels."""

    def __init__(self, page):
        self.page = page
        self.key = page.keyboard.press

    def do(self, name):
        self.page.click(f"[data-action={name}]")

    def drag(self, start, end, drop=True):
        box = self.page.locator("#picture").bounding_box()
        scale = box["width"] / self.size[0]
        (x, y), (to_x, to_y) = ((box["x"] + px * scale, box["y"] + py * scale) for px, py in (start, end))
        self.page.mouse.move(x, y)
        self.page.mouse.down()
        self.page.mouse.move((x + to_x) / 2, (y + to_y) / 2)
        self.page.mouse.move(to_x, to_y)
        if drop:
            self.page.mouse.up()

    @property
    def size(self):
        return tuple(self.page.evaluate("[document.getElementById('picture').width, document.getElementById('picture').height]"))

    def at(self, x, y):
        read = "([x, y]) => [...document.getElementById('picture').getContext('2d').getImageData(x, y, 1, 1).data]"
        return tuple(self.page.evaluate(read, [x, y]))

    @property
    def selection(self):
        """Its left, top, width and height, or None."""
        box = self.page.locator("#marquee").bounding_box()
        if box is None:
            return None
        whole = self.page.locator("#picture").bounding_box()
        scale = whole["width"] / self.size[0]
        edges = (box["x"] - whole["x"], box["y"] - whole["y"], box["width"], box["height"])
        return tuple(round(edge / scale) for edge in edges)


@pytest.fixture
def opened(browser, address, conn):
    """Opens a picture, 200x100 with its top left quarter blue, in a format."""
    context = _with_lo9i(browser.new_context(viewport={"width": 1300, "height": 800}))
    failed = []

    def open_as(format="PNG", size=(200, 100)) -> Page:
        item = library.add(conn, encoded(picture(*size), format), "a")
        page = context.new_page()
        page.on("pageerror", lambda e: failed.append(str(e)))
        page.goto(f"{address}/{item.page_path}")
        page.wait_for_selector("#stage", state="visible")
        page.click("[data-tool=select]")
        return Page(page)

    yield open_as
    context.close()
    assert failed == []


def test_a_selection_is_drawn_resized_and_taken_off(opened):
    on = opened()
    assert not on.page.is_visible("[data-action=crop]")
    on.drag((20, 10), (80, 40))
    assert on.selection == (20, 10, 60, 30) and on.page.is_visible("[data-action=crop]")
    on.drag((80, 40), (120, 70))
    on.drag((20, 40), (10, 40))
    assert on.selection == (10, 10, 110, 60)
    # Nothing was changed by it.
    assert on.page.is_disabled("#save")
    on.key("Escape")
    assert on.selection is None
    on.drag((20, 10), (80, 40))
    on.drag((150, 80), (150, 80))
    assert on.selection is None


@pytest.mark.parametrize(("format", "hole"), [("PNG", NOTHING), ("WEBP", NOTHING), ("BMP", WHITE)])
def test_moving_leaves_a_hole_and_each_drop_is_a_step(opened, format, hole):
    on = opened(format)
    on.drag((20, 10), (60, 40))
    on.drag((40, 25), (140, 75))
    assert on.selection == (120, 60, 40, 30)
    assert on.at(40, 25) == hole
    assert on.at(140, 75)[2] > 250 and on.at(140, 75)[0] < 10
    # Moved again, what it was dropped on is as it was.
    on.drag((140, 75), (140, 25))
    assert on.at(140, 75) == WHITE or format == "WEBP"
    assert on.at(140, 25)[0] < 10
    on.key("ControlOrMeta+z")
    assert on.at(140, 75)[0] < 10 and on.selection is None
    on.key("ControlOrMeta+z")
    assert on.at(40, 25)[2] > 250 and on.page.is_disabled("#save")
    on.key("ControlOrMeta+Shift+z")
    assert on.at(40, 25) == hole


def test_escape_takes_back_a_move_on_its_way(opened):
    on = opened()
    on.drag((20, 10), (60, 40))
    on.drag((40, 25), (140, 75), drop=False)
    assert on.at(40, 25) == NOTHING
    on.key("Escape")
    on.page.mouse.up()
    assert on.at(40, 25) == BLUE and on.selection is None and on.page.is_disabled("#save")


def test_cropping_to_the_selection(opened):
    on = opened()
    on.drag((50, 20), (150, 80))
    on.do("crop")
    assert on.size == (100, 60) and on.selection is None
    assert (on.at(10, 10), on.at(90, 50)) == (BLUE, WHITE)
    on.do("undo")
    assert on.size == (200, 100)


def test_turning_only_the_selection(opened):
    on = opened()
    on.drag((80, 40), (140, 60))
    on.do("rotate_right")
    assert on.size == (200, 100) and on.selection == (100, 20, 20, 60)
    # Its blue corner went to its top right.
    assert (on.at(118, 22), on.at(102, 22), on.at(85, 45), on.at(10, 10)) == (BLUE, WHITE, NOTHING, BLUE)
    on.do("undo")
    on.key("ControlOrMeta+a")
    on.do("flip_h")
    assert on.at(190, 10) == BLUE and on.at(10, 10) == WHITE
    # Without one, the whole image.
    on.key("Escape")
    on.do("rotate_right")
    assert on.size == (100, 200)


def test_copying_cutting_deleting_and_pasting(opened):
    on = opened()
    on.drag((10, 10), (50, 40))
    on.key("ControlOrMeta+c")
    assert on.page.is_disabled("#save")
    on.key("ControlOrMeta+v")
    # In the middle, selected, to be moved.
    assert on.selection == (80, 35, 40, 30) and on.at(115, 60) == BLUE and on.at(20, 20) == BLUE
    on.drag((100, 50), (170, 80))
    assert on.at(170, 80) == BLUE and on.at(115, 60) == WHITE
    on.key("Delete")
    assert on.at(170, 80) == WHITE and on.selection is None
    on.drag((10, 10), (50, 40))
    on.key("ControlOrMeta+x")
    assert on.at(20, 20) == NOTHING
    on.do("paste")
    assert on.at(115, 60) == BLUE
    on.key("Escape")
    on.key("ControlOrMeta+a")
    on.key("Backspace")
    assert on.at(150, 80) == NOTHING
    on.key("ControlOrMeta+z")
    assert on.at(150, 80) == WHITE


def test_pasted_pixels_are_scaled_by_their_handles(opened):
    on = opened()
    on.drag((10, 10), (50, 40))
    on.do("copy")
    on.do("paste")
    on.drag((120, 65), (160, 95))
    assert on.selection == (80, 35, 80, 60) and on.at(155, 90) == BLUE
    on.do("undo")
    assert on.at(155, 90) == WHITE


def test_an_image_from_another_app_is_pasted_on_the_open_one(opened):
    on = opened()
    on.drag((10, 10), (50, 40))
    on.do("copy")
    red = list(encoded(Image.new("RGB", (400, 400), "red")))
    # What the browser gives when another app copied last.
    on.page.evaluate(
        """(bytes) => {
          const data = new DataTransfer();
          data.items.add(new File([new Uint8Array(bytes)], "image.png", { type: "image/png" }));
          document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true }));
        }""",
        red,
    )
    on.page.wait_for_selector("#marquee")
    on.page.wait_for_function("document.getElementById('save').disabled === false")
    # It fits in the image.
    assert on.selection == (50, 0, 100, 100) and on.at(100, 50) == (255, 0, 0, 255)


def test_a_moved_selection_is_saved(opened, conn):
    on = opened()
    on.drag((20, 10), (60, 40))
    on.drag((40, 25), (140, 75))
    on.page.click("#save")
    on.page.wait_for_selector("#toast")
    version = library.get(db.connect(), 1).latest
    saved = Image.open(io.BytesIO(version.path.read_bytes()))
    assert (version.number, version.format) == (2, "PNG")
    assert (saved.getpixel((40, 25)), saved.getpixel((140, 75))) == (NOTHING, BLUE)


def test_the_recent_images_open_from_their_menu_and_are_removed_there(opened, conn):
    others = [library.add(conn, encoded(picture(30 + n, 20)), f"Other {n}") for n in range(11)]
    on = opened()
    page = on.page
    menu, rows = page.locator("#recents"), page.locator("#images li")
    assert not menu.is_visible()
    page.click("#recent")
    # The last ten, the open one among them.
    assert menu.is_visible() and rows.count() == 10
    assert rows.nth(0).locator(".name").inner_text() == "a"
    assert rows.nth(1).inner_text().split("\n") == ["Other 10", "40 × 20"]
    page.keyboard.press("Escape")
    assert not menu.is_visible()
    page.click("#recent")
    page.locator("#name").click()
    assert not menu.is_visible()
    page.click("#recent")
    rows.nth(1).locator(".pick").click()
    page.wait_for_function("document.getElementById('name').textContent === 'Other 10'")
    assert not menu.is_visible() and page.url.endswith(others[-1].page_path)
    page.click("#recent")
    rows.nth(1).locator(".remove").click()
    page.click("#ask-yes")
    page.wait_for_selector("#recents", state="visible")
    assert rows.count() == 10 and "Other 10" not in menu.inner_text()
    assert page.locator("#nothing").is_visible() and page.locator("#open").is_visible()


def test_a_file_is_opened_or_dropped_and_its_details_are_on_one_line(browser, address):
    context = _with_lo9i(browser.new_context())
    page = context.new_page()
    page.goto(address)
    assert not page.is_visible("[data-tool=select]")
    with page.expect_file_chooser() as chosen:
        page.click("#open")
    chosen.value.set_files({"name": "Beach.png", "mimeType": "image/png", "buffer": encoded(picture())})
    page.wait_for_selector("#stage", state="visible")
    assert page.inner_text("#name") == "Beach"
    assert re.fullmatch(r"200 × 100 px · 1 kB · \d+:\d\d\s[AP]M", page.inner_text("#facts"))
    assert page.locator("#opened").bounding_box()["height"] < 60
    page.evaluate(
        """(bytes) => {
          const data = new DataTransfer();
          data.items.add(new File([new Uint8Array(bytes)], "Dropped.png", { type: "image/png" }));
          document.getElementById("stage").dispatchEvent(new DragEvent("drop", { dataTransfer: data, bubbles: true }));
        }""",
        list(encoded(picture(50, 40))),
    )
    page.wait_for_function("document.getElementById('name').textContent === 'Dropped'")
    context.close()


def _drafted(page, number=1, there=True):
    """Once the server has the image's draft, or none."""
    until = time.monotonic() + 5
    details = page.evaluate("(n) => new URL(`images/${n}/details`, document.baseURI).href", number)
    while bool(page.request.get(details).json()["draft"]) != there:
        assert time.monotonic() < until
        page.wait_for_timeout(20)


def _again(on, address):
    """Leaves the page and comes back to it, without saying which image."""
    on.page.goto("about:blank")
    on.page.goto(address)
    on.page.wait_for_selector("#stage", state="visible")
    on.page.click("[data-tool=select]")


def test_changes_not_saved_are_there_on_coming_back(opened, address, conn):
    on = opened()
    asked = []
    on.page.on("dialog", lambda dialog: (asked.append(dialog.type), dialog.accept()))
    assert not on.page.is_visible("#discard")
    on.drag((20, 10), (60, 40))
    on.key("Delete")
    _drafted(on.page)
    _again(on, address)
    assert on.at(40, 25) == NOTHING and on.page.is_visible("#unsaved") and on.page.is_visible("#discard")
    assert asked == [] and on.page.url.endswith("images/1")
    # Undone to what's saved, there's no draft.
    on.do("undo")
    assert on.at(40, 25) == BLUE and not on.page.is_visible("#unsaved")
    _drafted(on.page, there=False)
    on.do("redo")
    _drafted(on.page)
    on.page.click("#save")
    on.page.wait_for_selector("#toast")
    _drafted(on.page, there=False)
    assert library.get(conn, 1).latest.number == 2
    _again(on, address)
    assert on.at(40, 25) == NOTHING and not on.page.is_visible("#unsaved")


def test_discarding_closes_the_image_and_it_isnt_opened_again(opened, address, conn):
    on = opened()
    on.drag((20, 10), (60, 40))
    on.key("Delete")
    _drafted(on.page)
    on.page.click("#discard")
    on.page.click("#ask [data-close]")
    assert on.page.is_visible("#stage") and on.page.is_visible("#unsaved")
    on.page.click("#discard")
    on.page.click("#ask-yes")
    on.page.wait_for_selector("#nothing", state="visible")
    assert not on.page.is_visible("#opened") and not on.page.is_visible("#discard")
    assert library.get(conn, 1).latest.number == 1
    _drafted(on.page, there=False)
    on.page.goto(address)
    on.page.wait_for_load_state("networkidle")
    assert on.page.is_visible("#nothing") and not on.page.is_visible("#stage")


def test_another_image_opens_without_asking_and_the_changes_wait_in_theirs(opened, conn):
    library.add(conn, encoded(picture(50, 40)), "Other")
    on = opened()
    on.drag((20, 10), (60, 40))
    on.key("Delete")
    # At once, before the draft was kept.
    for name in ("Other", "a"):
        on.page.click("#recent")
        on.page.locator("#images .pick", has_text=name).click()
        on.page.wait_for_function("(name) => document.getElementById('name').textContent === name", arg=name)
        assert not on.page.locator("#ask").is_visible()
        assert on.page.is_visible("#unsaved") is (name == "a")
    assert on.at(40, 25) == NOTHING


def _on_screen(on, x, y):
    """Where a place of the image is on the screen."""
    box = on.page.locator("#picture").bounding_box()
    scale = box["width"] / on.size[0]
    return box["x"] + x * scale, box["y"] + y * scale


def _zoom(on):
    return int(on.page.inner_text("#zoom-fit").rstrip("%"))


def test_zooming_keeps_what_is_under_the_pointer_and_scrolling_pans(opened):
    on = opened()
    assert _zoom(on) == 100
    on.page.evaluate("addEventListener('wheel', (e) => (window.prevented = e.defaultPrevented))")
    # On a whole pixel, as a wheel's event says where it was.
    before = tuple(map(round, _on_screen(on, 50, 25)))
    box = on.page.locator("#picture").bounding_box()
    under = (before[0] - box["x"], before[1] - box["y"])
    on.page.mouse.move(*before)
    on.page.keyboard.down("Control")
    for _ in range(9):
        on.page.mouse.wheel(0, -100)
    on.page.keyboard.up("Control")
    on.page.wait_for_function("parseInt(document.getElementById('zoom-fit').textContent) > 900")
    assert on.page.evaluate("[window.prevented, devicePixelRatio]") == [True, 1]
    assert _on_screen(on, *under) == pytest.approx(before, abs=2)
    on.page.mouse.wheel(40, 30)
    on.page.wait_for_timeout(100)
    assert _on_screen(on, *under) == pytest.approx((before[0] - 40, before[1] - 30), abs=2)
    # Its edge goes no further than the stage's middle.
    for _ in range(4):
        on.page.mouse.wheel(-3000, -3000)
    on.page.wait_for_timeout(100)
    stage = on.page.locator("#stage").bounding_box()
    assert _on_screen(on, 0, 0) == pytest.approx((stage["x"] + stage["width"] / 2, stage["y"] + stage["height"] / 2), abs=2)
    on.page.click("#zoom-fit")
    assert _zoom(on) == 100 and _on_screen(on, *under) == pytest.approx(before, abs=1)


def test_zooming_from_the_keyboard_and_the_toolbar(opened):
    on = opened()
    on.key("ControlOrMeta+=")
    assert _zoom(on) == 125
    on.do("zoom_in")
    assert _zoom(on) == 156
    on.key("ControlOrMeta+-")
    assert _zoom(on) == 125
    on.key("ControlOrMeta+0")
    assert _zoom(on) == 100
    for _ in range(20):
        on.key("ControlOrMeta+=")
    assert _zoom(on) == 1600 and on.page.is_disabled("[data-action=zoom_in]")
    # A picture of another size fits again.
    on.key("ControlOrMeta+a")
    on.key("Escape")
    on.do("rotate_right")
    assert _zoom(on) == 100


def _middle(on, part):
    box = on.page.locator(part).bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def test_zooming_out_goes_below_the_fit_in_the_middle(opened):
    on = opened(size=(3000, 1500))
    fit = _zoom(on)
    assert 20 < fit < 60
    on.do("zoom_out")
    assert _zoom(on) == pytest.approx(fit / 1.25, abs=1)
    on.key("ControlOrMeta+-")
    below = _zoom(on)
    assert below == pytest.approx(fit / 1.25**2, abs=1)
    # Only what fits follows the stage's size.
    on.page.set_viewport_size({"width": 900, "height": 700})
    on.page.wait_for_timeout(100)
    assert _zoom(on) == below
    on.page.click("#zoom-fit")
    smaller = _zoom(on)
    assert smaller < fit
    on.page.set_viewport_size({"width": 1300, "height": 800})
    on.page.wait_for_function("(fit) => parseInt(document.getElementById('zoom-fit').textContent) === fit", arg=fit)
    # Around the pointer or not, it's in the middle, down to the least.
    on.page.mouse.move(*_on_screen(on, 300, 300))
    on.page.keyboard.down("Control")
    for _ in range(12):
        on.page.mouse.wheel(0, 100)
    on.page.keyboard.up("Control")
    on.page.wait_for_selector("[data-action=zoom_out]:disabled")
    assert _zoom(on) == 10 and _middle(on, "#picture") == pytest.approx(_middle(on, "#stage"), abs=1)
    on.do("zoom_in")
    assert not on.page.is_disabled("[data-action=zoom_out]")
    # The tools find their place there too.
    on.drag((600, 300), (1800, 900))
    assert on.selection == pytest.approx((600, 300, 1200, 600), abs=10)


def test_a_very_large_image_zooms_out_further(opened):
    on = opened(size=(9000, 300))
    assert _zoom(on) < 20
    for _ in range(12):
        if on.page.is_enabled("[data-action=zoom_out]"):
            on.do("zoom_out")
    assert _zoom(on) == 5 and on.page.is_disabled("[data-action=zoom_out]")


def test_the_tools_work_zoomed_in(opened):
    on = opened()
    for _ in range(5):
        on.do("zoom_in")
    assert _zoom(on) > 300
    on.drag((70, 40), (120, 60))
    assert on.selection == (70, 40, 50, 20)
    on.drag((120, 60), (130, 70))
    assert on.selection == (70, 40, 60, 30)
    on.drag((80, 45), (90, 35))
    assert on.selection == (80, 30, 60, 30)
    assert (on.at(72, 42), on.at(82, 32), on.at(138, 58)) == (NOTHING, BLUE, WHITE)
    # Undoing keeps the zoom.
    zoom = _zoom(on)
    on.key("ControlOrMeta+z")
    assert _zoom(on) == zoom and on.at(72, 42) == BLUE
    on.page.click("[data-tool=pencil]")
    on.page.fill("#color", "#ff0000")
    on.drag((110, 60), (130, 60))
    assert on.at(120, 60) == (255, 0, 0, 255) and on.at(120, 66) == WHITE
    # Zoomed while it's typed, the text stays where it was put.
    on.page.click("[data-tool=text]")
    on.page.mouse.click(*_on_screen(on, 80, 55))
    on.page.keyboard.type("I")
    left = on.page.locator("#typing").bounding_box()["x"]
    assert left == pytest.approx(_on_screen(on, 80, 0)[0], abs=1)
    on.key("ControlOrMeta+=")
    left = on.page.locator("#typing").bounding_box()["x"]
    assert left == pytest.approx(_on_screen(on, 80, 0)[0], abs=1)


def test_two_fingers_zoom_and_take_back_what_the_first_drew(opened):
    on = opened()
    on.page.click("[data-tool=pencil]")
    touch = on.page.context.new_cdp_session(on.page)

    def fingers(kind, *points):
        touch.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [
            {"x": x, "y": y, "id": n} for n, (x, y) in enumerate(points)
        ]})  # fmt: skip

    x, y = _on_screen(on, 100, 50)
    fingers("touchStart", (x - 20, y))
    fingers("touchMove", (x - 25, y))
    fingers("touchStart", (x - 25, y), (x + 25, y))
    fingers("touchMove", (x - 50, y), (x + 50, y))
    fingers("touchMove", (x - 75, y + 10), (x + 75, y + 10))
    on.page.wait_for_function("parseInt(document.getElementById('zoom-fit').textContent) >= 295")
    assert _zoom(on) == pytest.approx(300, abs=3)
    fingers("touchEnd", (x - 75, y + 10))
    fingers("touchMove", (x - 40, y + 10))
    fingers("touchEnd")
    on.page.wait_for_timeout(50)
    assert on.page.is_disabled("#save") and on.at(78, 50) == WHITE and on.at(78, 48) == BLUE
    # One finger draws.
    x, y = _on_screen(on, 120, 60)
    fingers("touchStart", (x, y))
    fingers("touchMove", (x + 30, y))
    fingers("touchEnd")
    on.page.wait_for_selector("#save:enabled")
    assert on.at(122, 60) != WHITE


@pytest.mark.parametrize("said", ["save", "discard"])
def test_closing_with_changes_asks_and_it_isnt_opened_again(opened, address, conn, said):
    on = opened()
    on.drag((20, 10), (60, 40))
    on.key("Delete")
    _drafted(on.page)
    on.page.click("#close")
    on.page.click("#close-dialog [data-close]")
    assert on.page.is_visible("#stage") and on.page.is_visible("#unsaved")
    on.page.click("#close")
    on.page.click(f"#close-dialog [value={said}]")
    on.page.wait_for_selector("#nothing", state="visible")
    assert not on.page.is_visible("#opened") and on.page.is_visible("#open") and not on.page.is_visible("#unsaved")
    assert library.get(conn, 1).latest.number == (2 if said == "save" else 1)
    _drafted(on.page, there=False)
    on.page.goto(address)
    on.page.wait_for_load_state("networkidle")
    assert on.page.is_visible("#nothing") and not on.page.is_visible("#stage")


def test_what_is_done_with_the_image_is_in_its_header_in_order(opened):
    on = opened()
    shown = "[...document.querySelectorAll('#opened > *')].filter((e) => e.offsetWidth).map((e) => e.id)"
    assert on.page.evaluate(shown) == ["save", "download", "close"] and on.page.is_disabled("#save")
    on.do("flip_h")
    assert on.page.evaluate(shown) == ["save", "discard", "download", "close"]
    details = "[...document.querySelectorAll('#which > *')].map((e) => e.id)"
    assert on.page.evaluate(details) == ["facts", "version", "unsaved"] and on.page.inner_text("#name") == "a"
    assert on.page.is_enabled("#save") and on.page.locator(".page-head button").count() == 0
    assert on.page.get_attribute("#discard", "title") == "Discard changes"
    on.key("ControlOrMeta+s")
    on.page.wait_for_selector("#save:disabled")
    on.page.wait_for_selector("#discard", state="hidden")


def test_closing_without_changes_asks_nothing(opened):
    on = opened()
    on.page.click("#close")
    on.page.wait_for_selector("#nothing", state="visible")
    assert not on.page.is_visible("#close-dialog")


def test_on_a_phone_the_toolbar_keeps_its_height(opened):
    on = opened()
    on.page.set_viewport_size({"width": 390, "height": 800})
    on.page.wait_for_timeout(100)
    tools = on.page.locator("[role=toolbar]")
    before = tools.bounding_box()["height"]
    on.drag((20, 10), (150, 80))
    assert on.page.is_visible("[data-action=crop]") and tools.bounding_box()["height"] == before
    assert on.page.evaluate("document.documentElement.scrollWidth") <= 390
