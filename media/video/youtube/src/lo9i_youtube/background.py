"""Downloads as lo9i's background work (its docs/background-work.md), so several run at once and none holds
the conversation for minutes: the tool returns as soon as one starts (work_started, which keeps lo9i from
stopping this server as idle meanwhile, and lists it in the conversation it was asked in, by its URL until the
video's title is known), and its end is told to the conversation it was asked in
(work_finished, with the call's `_meta["lo9i/origin"]`). A call without that origin isn't from lo9i, so there's
nobody to tell: it waits for the download instead."""

import asyncio
import itertools
import logging
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from lo9i_youtube import downloads

log = logging.getLogger(__name__)

STARTED = "notifications/lo9i/work_started"
FINISHED = "notifications/lo9i/work_finished"
ORIGIN = "lo9i/origin"


class _Notification(BaseModel):
    """A notification of lo9i's own. The session sends any model with a method and params (it dumps it),
    though its type names MCP's."""

    method: str
    params: dict[str, Any]


def origin(meta: Any) -> dict | None:
    """The conversation in lo9i a call was made in, from its `_meta`."""
    meta = meta or {}
    found = meta.get(ORIGIN) if isinstance(meta, dict) else getattr(meta, ORIGIN, None)
    return found if isinstance(found, dict) else None


_numbers = itertools.count(1)
# The downloads in progress, so they aren't garbage-collected while they run.
_running: set[asyncio.Task] = set()


# A download, which calls what it's given with the video's title once it knows it.
Titled = Callable[[Callable[[str], None]], downloads.Download]


async def start(session: Any, origin: dict, what: str, url: str, download: Titled) -> str:
    """Starts `download` (blocking, so in a thread) and returns the work's name; its end is told on `session`."""
    work = f"{what}-{next(_numbers)}"
    await _send(session, STARTED, {"work": work, "origin": origin, "title": url})
    task = asyncio.create_task(_run(session, origin, work, url, download))
    _running.add(task)
    task.add_done_callback(_running.discard)
    return work


async def _run(session: Any, origin: dict, work: str, url: str, download: Titled) -> None:
    loop = asyncio.get_running_loop()

    def titled(title: str) -> None:
        """Called in the download's thread. Sent before its end, which is sent once the thread is done."""
        said = {"work": work, "origin": origin, "title": title}
        asyncio.run_coroutine_threadsafe(_send(session, STARTED, said), loop)

    try:
        done = await asyncio.to_thread(download, titled)
    except downloads.DownloadError as e:
        ok, text = False, f"Couldn't download {url}: {e}"
    except Exception as e:  # whatever went wrong, the work has to end
        log.exception("downloading %s", url)
        ok, text = False, f"Couldn't download {url}: {e}"
    else:
        ok, text = True, f"Downloaded {done.title} to {done.path} ({done.megabytes} MB)."
    await _send(session, FINISHED, {"work": work, "origin": origin, "ok": ok, "text": text})


async def _send(session: Any, method: str, params: dict[str, Any]) -> None:
    try:
        await session.send_notification(_Notification(method=method, params=params))
    except Exception:
        # The connection went (lo9i stopped): the work no longer holds anything.
        log.warning("couldn't tell lo9i %s", method)
