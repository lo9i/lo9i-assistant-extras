"""What the plugin does on its own, in the page's process, which lo9i keeps running while the plugin is on: the
reminders, the flights' news, the calendar and what's read outside. One at a time, each at its own pace; one that fails
is tried again later and doesn't stop the others."""

import asyncio
import logging
import time
from collections.abc import Callable

from . import calendar_sync, db, reminders, status, view

log = logging.getLogger(__name__)

# How often each looks at whether there's something to do.
PACE = 60.0
RETRY = 300.0


def _update() -> bool:
    conn = db.connect()
    try:
        view.update_coming(conn)
        return True
    finally:
        conn.close()


JOBS: tuple[tuple[Callable[[], bool], float], ...] = (
    (reminders.tell, PACE),
    (lambda: status.watch(reminders.send), PACE),
    (calendar_sync.sync, PACE),
    (_update, 1800.0),
)


async def run() -> None:
    due = [0.0] * len(JOBS)
    while True:
        for i, (job, every) in enumerate(JOBS):
            if time.monotonic() < due[i]:
                continue
            try:
                went = await asyncio.to_thread(job)
            except Exception:
                # A round that fails (a locked database) doesn't end them.
                log.exception("In the background")
                went = False
            due[i] = time.monotonic() + (every if went else max(every, RETRY))
        await asyncio.sleep(max(1.0, min(due) - time.monotonic()))
