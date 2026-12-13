"""Alerts on WhatsApp, through the whatsapp plugin, which holds the user's linked account: its process listens on a
Unix socket in its data folder that only this user can open (its src/lo9i_whatsapp/tools.py), a line of JSON
each way. `tell` writes to the user's chat with themselves, where the assistant talks to them; `send` to another
number. Without the whatsapp plugin on and linked, nothing is sent, and the page says why."""

import asyncio
import json
import os
from pathlib import Path

from .folder import folder

TIMEOUT = 60.0


class NotSentError(Exception):
    """Why the alert didn't go out, in plain words."""


def socket_path() -> Path:
    """server.yaml's WHATSAPP_SOCKET: the whatsapp plugin's data folder is next to this plugin's."""
    given = os.environ.get("WHATSAPP_SOCKET")
    return Path(given).expanduser() if given else folder().parent.parent / "whatsapp" / "tools.sock"


async def whatsapp(text: str, to: str = "", path: Path | None = None) -> str:
    """Sends `text` to `to` (a phone number), or to the user's own chat when it's empty or their own number. Returns
    where it went. Raises NotSentError."""
    path = path or socket_path()
    if to:
        try:
            return str(await _ask(path, {"op": "send", "to": to, "text": text}))
        except NotSentError as e:
            if "own number" not in str(e):
                raise
    await _ask(path, {"op": "tell", "text": text})
    return "your WhatsApp chat with yourself"


async def _ask(path: Path, request: dict) -> object:
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(str(path)), TIMEOUT)
    except (OSError, TimeoutError) as e:
        raise NotSentError("WhatsApp isn't running: the whatsapp plugin is off, not installed, or starting") from e
    try:
        writer.write(json.dumps(request).encode() + b"\n")
        await writer.drain()
        answer = json.loads(await asyncio.wait_for(reader.readline(), TIMEOUT) or b"{}")
    except (OSError, TimeoutError, ValueError) as e:
        raise NotSentError(f"WhatsApp didn't answer: {e or type(e).__name__}") from e
    finally:
        writer.close()
    if not answer.get("ok"):
        raise NotSentError(str(answer.get("error") or "WhatsApp didn't take it"))
    return answer.get("result")
