"""Alerts through lo9i's plugin notices (lo9i's docs/plugin-notices.md): this plugin declares `notify: true`, so its
processes get the daemon's address and a token of its own (LO9I_URL, LO9I_PLUGIN, LO9I_PLUGIN_TOKEN), and lo9i sends
each alert on the channels named: Telegram to the user's own chat with the bot, email from their default account to
one of their own addresses. Each channel goes on its own and lo9i answers how each went, so an alert counts as sent
on a channel only when that channel took it."""

import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass

import httpx

TIMEOUT = 90.0
SUBJECT = "Server health"


@dataclass(frozen=True)
class Delivery:
    channel: str
    ok: bool
    # Where it went, or why it didn't.
    detail: str

    def as_dict(self) -> dict:
        return asdict(self)


async def send(
    text: str, channels: tuple[str, ...], email_to: str = "", env: Mapping[str, str] | None = None
) -> list[Delivery]:
    """Each channel's delivery; never raises: lo9i unreachable fails every channel, with why."""
    env = os.environ if env is None else env
    url, plugin, token = env.get("LO9I_URL", ""), env.get("LO9I_PLUGIN", ""), env.get("LO9I_PLUGIN_TOKEN", "")
    if not (url and plugin and token):
        return _failed(channels, "lo9i gave this plugin no way to send notices (it needs a newer lo9i)")
    subject = f"{SUBJECT}: {_first_problem(text)}"
    body = {"text": text, "channels": list(channels), "subject": subject[:200], "email_to": email_to}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            answer = await client.post(
                f"{url}/plugins/{plugin}/notices",
                json=body,
                # lo9i answers only requests that say which client they come from.
                headers={"Authorization": f"Bearer {token}", "X-Lo9i-Client": plugin},
            )
    except httpx.HTTPError as e:
        return _failed(channels, f"lo9i didn't answer: {e or type(e).__name__}")
    if answer.status_code != 200:
        return _failed(channels, f"lo9i refused it ({answer.status_code}): {_detail(answer)}")
    return [Delivery(str(d["channel"]), bool(d["ok"]), str(d["detail"])) for d in answer.json()["deliveries"]]


def _failed(channels: tuple[str, ...], why: str) -> list[Delivery]:
    return [Delivery(c, False, why) for c in channels]


def _detail(answer: httpx.Response) -> str:
    try:
        return str(answer.json().get("detail", ""))
    except ValueError:
        return answer.text[:200]


def _first_problem(text: str) -> str:
    """The email's subject: the alert's first check, without its mark ("web1 disk / at 93%")."""
    lines = [line.strip() for line in text.splitlines()[1:] if line.strip()]
    return lines[0].split(" ", 1)[-1] if lines else text.splitlines()[0]
