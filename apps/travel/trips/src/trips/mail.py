"""A trip's PDF sent by email to whoever the user picks: the people from the contacts plugin, the email with lo9i's own
send_email, which attaches only files from this plugin's data folder (server.yaml; lo9i's docs/plugin-calls.md)."""

import os
import re
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from . import service
from .online import OnlineError, call
from .service import ValidationError
from .words import Words

MOST = 10
# How many people a name shows.
FOUND = 6
_ADDRESS = re.compile(r"[^\s@,;:<>()\"\\]+@[^\s@,;:<>()\"\\]+\.[^\s@,;:<>()\"\\]+")

Call = Callable[[str, str, dict[str, Any]], dict[str, Any]]


class UnsureError(OnlineError):
    """Nobody said how it went in time: it may have been sent."""


def find(names: list[str], calling: Call | None = None) -> list[dict]:
    """The contacts with an email that match any of `names`: `name` and `address`, one for each of their emails."""
    out: dict[str, dict] = {}
    for name in names:
        found = (calling or call)("contacts", "find_contact", {"query": name})["structured"] or {}
        emails = [
            {"name": person["name"], "address": email["value"].strip()}
            for person in found.get("result", [])
            for email in person["emails"]
        ]
        for one in emails[:FOUND]:
            if _ADDRESS.fullmatch(one["address"]):
                out.setdefault(one["address"].lower(), one)
    return list(out.values())


def addresses(picked: list[str], typed: str) -> list[str]:
    """Those picked and those typed, once each."""
    every = [*picked, *(a for a in re.split(r"[\s,;]+", typed) if a)]
    for one in every:
        if not _ADDRESS.fullmatch(one):
            raise ValidationError(f"{one} isn't an email address", "bad_address")
    out = list({a.lower(): a for a in every}.values())
    if not out:
        raise ValidationError("pick who to send it to", "nobody")
    if len(out) > MOST:
        raise ValidationError(f"at most {MOST} people", "too_many")
    return out


def send(trip: dict, pdf: bytes, to: list[str], note: str, t: Words, calling: Call | None = None) -> None:
    """Raises OnlineError when it wasn't sent, and UnsureError when it may have been."""
    about = f"{trip['name']} ({days})" if (days := t.days(trip["start_date"], trip["end_date"])) else trip["name"]
    body = "\n\n".join(p for p in (note.strip(), t("mail_body", trip=about)) if p)
    folder = Path(tempfile.mkdtemp(prefix="sending-", dir=Path(os.environ["TRIPS_DB"]).parent))
    try:
        file = folder / filename(trip)
        file.write_bytes(pdf)
        email = {"to": to, "subject": " ".join(about.split())[:200], "body": body, "attachments": [str(file)]}
        (calling or call)("lo9i", "send_email", email)
    except OnlineError as e:
        # lo9i got it and took too long to answer (504), or this end stopped waiting (online.call keeps why behind it).
        if e.status == 504 or isinstance(e.__context__, httpx.ReadTimeout):
            raise UnsureError(str(e), e.status) from e
        raise
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def filename(trip: dict) -> str:
    return f"{service.slugify(trip['name']) or 'trip'}.pdf"
