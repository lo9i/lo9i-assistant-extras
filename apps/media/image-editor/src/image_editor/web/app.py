"""The editor's page. lo9i starts it (see server.yaml) and shows it in its web app:

    IMAGE_EDITOR_DIR=/path image-editor-web --socket /path/web.sock

It listens only on a Unix socket that only lo9i's daemon reaches, so it has no login: the daemon lets only the user's
paired devices through. The daemon serves it under a path (/image-editor/) and says which in X-Forwarded-Prefix; the
page links relative to it (<base> in base.html).

The page is one: the editor, opened at an image as images/<id>, with the last images in a menu. Its scripts draw on the image in the
browser (static/canvas.js) and ask here for the library and to save (static/page.js).
"""

import argparse
import contextlib
import hashlib
import os
import re
import socket
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import db, files, library
from ..files import ImageError, NotFound
from ..words import Words

HERE = Path(__file__).parent
# What the daemon may send as X-Forwarded-Prefix: path segments, like /image-editor.
PREFIX = re.compile(r"^(/[A-Za-z0-9_-]+)*$")
# The page's language, on the requests its scripts make: lo9i lets no page set a cookie.
LANGUAGE_HEADER = "X-Image-Editor-Language"
# A version never changes, nor is its address given to another.
FOREVER = {"Cache-Control": "private, max-age=31536000, immutable"}


def asset_url(name: str) -> str:
    """A static file's URL with a hash of its content, so a browser fetches it again after a deploy changes it
    instead of using its cached copy."""
    digest = hashlib.sha256((HERE / "static" / name).read_bytes()).hexdigest()[:10]
    return f"static/{name}?v={digest}"


templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals |= {"asset": asset_url}


def _connection() -> Iterator[sqlite3.Connection]:
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


Conn = Annotated[sqlite3.Connection, Depends(_connection)]


def _words(request: Request) -> Words:
    return Words(request.query_params.get("lang") or request.headers.get(LANGUAGE_HEADER))


def _routes(app: FastAPI) -> None:
    @app.get("/", response_class=HTMLResponse)
    @app.get("/images/{id}", response_class=HTMLResponse)
    def page(request: Request, conn: Conn, id: int | None = None) -> Response:
        """Without an image, it goes on where it was left (library.to_reopen). One that's gone is said by the page
        itself, which goes on with the rest."""
        opened = id if id is not None else library.to_reopen(conn)
        return templates.TemplateResponse(request, "editor.html", {"t": _words(request), "open": opened})

    @app.get("/library")
    def images(conn: Conn) -> dict:
        return {"stamp": library.stamp(conn), "images": [library.summary(item) for item in library.every(conn)]}

    @app.get("/images/{id}/details")
    def details(conn: Conn, id: int) -> dict:
        return library.details(conn, library.get(conn, id))

    @app.get("/images/{id}/file")
    def file(conn: Conn, id: int, v: int | None = None, download: bool = False) -> Response:
        """A version's file: as it is to download it; for the editor, one browsers show."""
        item = library.get(conn, id)
        version = item.version(v)
        if not version.path.is_file():
            raise NotFound(f"the file of image {id} is gone", "gone")
        if download:
            return FileResponse(version.path, media_type=version.media_type, filename=item.file_name(version))
        headers = FOREVER if v else {"Cache-Control": "no-cache"}
        if version.format in files.ON_THE_WEB:
            return FileResponse(version.path, media_type=version.media_type, headers=headers)
        data = files.encode(library.open_version(version).picture, "PNG")
        return Response(data, media_type="image/png", headers=headers)

    @app.get("/images/{id}/thumb")
    def thumb(conn: Conn, id: int, v: int) -> Response:
        small = library.thumbnail(library.get(conn, id).version(v))
        return FileResponse(small, media_type="image/webp", headers=FOREVER)

    @app.post("/images")
    def upload(conn: Conn, file: UploadFile) -> dict:
        return library.details(conn, library.add(conn, file.file.read(), file.filename or "image"))

    @app.post("/images/{id}/versions")
    def save(conn: Conn, id: int, file: UploadFile, base: int | None = None) -> dict:
        """The picture as the page drew it, a PNG, kept in the format of the version it was drawn on (`base`), in
        place of its draft."""
        item = library.get(conn, id)
        format = item.version(base).format
        picture = files.open_image(file.file.read()).picture
        saved = library.save(conn, item, picture, format, "page")
        library.drop_draft(conn, id)
        return library.details(conn, saved)

    @app.get("/images/{id}/draft")
    def draft(id: int) -> Response:
        path = library.draft_file(id)
        if not path.is_file():
            raise NotFound(f"image {id} has no draft", "gone")
        return FileResponse(path, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.post("/images/{id}/draft")
    def keep_draft(conn: Conn, id: int, base: int, file: UploadFile) -> dict:
        """What the page has drawn on version `base` and not saved yet."""
        library.keep_draft(conn, library.get(conn, id), base, file.file.read())
        return {}

    @app.delete("/images/{id}/draft")
    def drop_draft(conn: Conn, id: int) -> dict:
        library.drop_draft(conn, id)
        return {}

    @app.post("/images/{id}/opened")
    def opened(conn: Conn, id: int) -> dict:
        library.mark_opened(conn, library.get(conn, id))
        return {}

    @app.delete("/opened")
    def closed(conn: Conn) -> dict:
        library.forget_opened(conn)
        return {}

    @app.delete("/images/{id}")
    def remove(conn: Conn, id: int) -> dict:
        library.remove(conn, id)
        return {}


class ForwardedPrefix:
    """Takes the path the daemon serves this under from X-Forwarded-Prefix (the daemon strips it from the
    request path), so pages can link to it."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            prefix = dict(scope["headers"]).get(b"x-forwarded-prefix", b"").decode("latin-1")
            if prefix and PREFIX.match(prefix):
                # ASGI's path includes root_path; static files count on it.
                scope = {
                    **scope,
                    "root_path": prefix,
                    "path": prefix + scope["path"],
                    "raw_path": prefix.encode() + scope.get("raw_path", scope["path"].encode()),
                }
        await self.app(scope, receive, send)


def create_app() -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(ImageError)
    async def image_error(request: Request, exc: ImageError) -> Response:
        """What the page's toast says, in its language when it's one a person can cause there."""
        said = _words(request)(f"error_{exc.key}") if exc.key else str(exc)
        return JSONResponse({"error": said}, 404 if isinstance(exc, NotFound) else 400)

    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    app.add_middleware(ForwardedPrefix)
    _routes(app)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(prog="image-editor-web")
    parser.add_argument("--socket", required=True, help="Unix socket to listen on")
    args = parser.parse_args()
    db.connect().close()

    import uvicorn

    sock = listen(args.socket)  # Kept referenced: closing it would close the fd uvicorn serves.
    uvicorn.run(create_app(), fd=sock.fileno())


def listen(path: str) -> socket.socket:
    """A Unix socket only this user can connect to. The page has no login, so other users on the computer must
    not reach it (uvicorn's own `uds` makes the socket world-writable)."""
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    try:
        sock.bind(path)
    finally:
        os.umask(old)
    sock.listen(128)
    return sock
