"""What each airline lets on board: the size and weight of the personal item, the carry-on and the checked bag, and
which of them each fare includes. The assistant reads it on the airline's own site and saves it (set_airline_baggage)
with its address and the day, since it changes; nothing here comes with the plugin or is guessed."""

import json
import re
import sqlite3
from datetime import date, timedelta
from typing import Any
from urllib.parse import urlsplit

KINDS = ("personal_item", "carry_on", "checked_bag")
# Older than this, it's to be read again for a flight to come.
LASTS = timedelta(days=90)
# "SKY" and "SKY Airline" are the same one.
_SUFFIX = re.compile(r"-(airlines?|airways|lineas-aereas)$")


def key_of(slug: str) -> str:
    return _SUFFIX.sub("", slug)


def save(conn: sqlite3.Connection, key: str, source: str, bags: dict[str, dict | None], fares: list[dict], notes: str,
         checked_on: str) -> None:  # fmt: skip
    """Raises ValueError, saying what's wrong. Replaces what the airline had."""
    url = urlsplit(source.strip())
    if url.scheme != "https" or not url.hostname:
        raise ValueError("source must be the https address of the airline's own page")
    if date.fromisoformat(checked_on) > date.today():
        raise ValueError("checked_on can't be in the future")
    rules = {kind: _bag(kind, bag) for kind in KINDS if (bag := bags.get(kind))}
    if not rules:
        raise ValueError(f"give at least one of {list(KINDS)}")
    said = []
    for fare in fares:
        includes = [k for k in KINDS if k in fare["includes"]]
        if not fare["name"].strip() or set(fare["includes"]) - set(KINDS):
            raise ValueError(f"a fare needs its name, and includes some of {list(KINDS)}")
        said.append({"name": fare["name"].strip(), "includes": includes})
    value = json.dumps({"bags": rules, "fares": said, "notes": notes.strip()}, ensure_ascii=False)
    with conn:
        conn.execute("INSERT OR REPLACE INTO baggage VALUES (?, ?, ?, ?)", (key, value, source.strip(), checked_on))


def _bag(kind: str, bag: dict) -> dict:
    size, linear, weight = bag.get("size_cm"), bag.get("linear_cm"), bag.get("weight_kg")
    if size is not None and len(size) != 3:
        raise ValueError(f"{kind}'s size_cm is three numbers: height, width and depth")
    numbers = [n for n in (*(size or []), linear, weight) if n is not None]
    if not numbers or not all(0 < n < 500 for n in numbers):
        raise ValueError(f"{kind} needs its size or its weight, in centimeters and kilos")
    return {"size_cm": size and sorted(size, reverse=True), "linear_cm": linear, "weight_kg": weight}


def of(conn: sqlite3.Connection, key: str, fare: str) -> dict[str, Any] | None:
    """The airline's, None when it was never read: each of `bags` with whether it's `included`, in the flight's fare or,
    when that isn't known, in every one; None when it depends on the fare. `old`: to be read again."""
    row = conn.execute("SELECT * FROM baggage WHERE airline = ?", (key,)).fetchone()
    if not row:
        return None
    rules = json.loads(row["rules"])
    wanted = " ".join(fare.lower().split())
    theirs = [f for f in rules["fares"] if wanted and f["name"].lower() == wanted]
    fares = theirs or ([] if wanted else rules["fares"])

    def included(kind: str) -> bool | None:
        has = {kind in f["includes"] for f in fares}
        return has.pop() if len(has) == 1 else None

    bags = {k: b | {"included": included(k)} for k, b in rules["bags"].items()}
    old = date.fromisoformat(row["checked_on"]) < date.today() - LASTS
    about = {"source": row["source"], "checked_on": row["checked_on"], "old": old}
    return {"bags": bags, "fares": rules["fares"], "notes": rules["notes"]} | about
