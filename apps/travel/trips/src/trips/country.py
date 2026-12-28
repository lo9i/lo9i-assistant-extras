"""What's useful to know of a trip's countries, from Wikidata: the emergency numbers, the currency, the plugs, the
mains and the language. Only what it says; a trip to the traveler's own country needs none of it."""

import sqlite3
from collections.abc import Iterable
from datetime import timedelta

from . import wiki
from .online import known, refresh

LASTS = timedelta(days=30)
NUMBERS, CURRENCY, PLUGS, LANGUAGE, VOLTAGE = "P2852", "P38", "P2853", "P37", "P2884"
_COUNTRY, _USE, _ENDED, _CODE, _ISO, _FREQUENCY = "P17", "P366", "P582", "P498", "P297", "P2144"
# Its facts' key: another one when what's kept of a country changes, so it's read again.
_KEPT = "country-facts"


def update(conn: sqlite3.Connection, towns: list[str], lang: str) -> None:
    """Of the countries those towns (Wikidata's items) are in. Raises OnlineError."""
    lacking = [t for t in towns if t and known(conn, f"country-of:{t}") is None]
    found = wiki.entities(lacking, "claims") if lacking else {}
    for town in lacking:
        items = _now(found.get(town, {}), _COUNTRY)
        refresh(conn, f"country-of:{town}", None, lambda items=items: items[0] if items else "")
    for item in {known(conn, f"country-of:{t}") for t in towns if t} - {"", None}:
        refresh(conn, f"{_KEPT}:{lang}:{item}", LASTS, lambda item=item: _read(item, lang))


def of(conn: sqlite3.Connection, towns: list[str], lang: str, home: str | None = None) -> list[dict]:
    """What's kept: `name`, `emergency` (what for, number), `currency` and its `money` (ISO), `plugs`
    (Wikidata's item, name), `power` (volts, hertz), `languages`; but `home`'s (ISO)."""
    items = dict.fromkeys(known(conn, f"country-of:{t}") for t in towns if t)
    found = [known(conn, f"{_KEPT}:{lang}:{i}") for i in items if i]
    return [c for c in found if c and c["code"] != home]


def items(conn: sqlite3.Connection, towns: list[str], lang: str) -> dict[str, str]:
    """Wikidata's items of the countries that are kept, by their two-letter code; home too."""
    found = dict.fromkeys(filter(None, (known(conn, f"country-of:{t}") for t in towns if t)))
    return {c["code"]: i for i in found if (c := known(conn, f"{_KEPT}:{lang}:{i}")) and c["code"]}


def _read(item: str, lang: str) -> dict:
    entity = wiki.entities([item], "claims|labels")[item]
    numbers = [(v, _uses(c)) for v, c in _claims(entity, NUMBERS)]
    wanted = [i for v, uses in numbers for i in (v, *uses)]
    for what in (CURRENCY, PLUGS, LANGUAGE):
        wanted += _now(entity, what)
    items = wiki.entities(wanted, "labels|claims") if wanted else {}

    def names(what: str) -> list[str]:
        return [name for i in _now(entity, what) if (name := _label(items.get(i, {}), lang))]

    money = _now(entity, CURRENCY)[:1]
    code = next(iter(_now(items.get(money[0], {}), _CODE)), "") if money else ""
    return {
        "name": _label(entity, lang),
        "code": next(iter(_now(entity, _ISO)), ""),
        "emergency": [
            {"for": ", ".join(filter(None, (_label(items.get(u, {}), lang) for u in uses))), "number": number}
            for v, uses in numbers
            if (number := _label(items.get(v, {}), lang))
        ],
        "currency": " · ".join(filter(None, (*names(CURRENCY)[:1], code))),
        "money": code,
        "plugs": [{"item": i, "name": _label(items.get(i, {}), lang)} for i in _now(entity, PLUGS)],
        "power": [
            {"volts": volts, "hertz": next(iter(_amounts((c.get("qualifiers") or {}).get(_FREQUENCY, ()))), None)}
            for _, c in _claims(entity, VOLTAGE)
            for volts in _amounts([c["mainsnak"]])
        ],
        "languages": names(LANGUAGE)[:4],
    }


def _claims(entity: dict, what: str) -> list[tuple[str, dict]]:
    """The ones that hold now: those preferred when there are, and none that ended."""
    held = [
        c for c in (entity.get("claims") or {}).get(what, ())
        if c.get("rank") != "deprecated" and _ENDED not in (c.get("qualifiers") or {}) and "datavalue" in c["mainsnak"]
    ]  # fmt: skip
    best = [c for c in held if c.get("rank") == "preferred"] or held
    return [(v.get("id") if isinstance(v := c["mainsnak"]["datavalue"]["value"], dict) else v, c) for c in best]


def _now(entity: dict, what: str) -> list[str]:
    return [value for value, _ in _claims(entity, what)]


def _amounts(snaks: Iterable[dict]) -> list[float]:
    return [float(s["datavalue"]["value"]["amount"]) for s in snaks if "datavalue" in s]


def _uses(claim: dict) -> list[str]:
    return [q["datavalue"]["value"]["id"] for q in (claim.get("qualifiers") or {}).get(_USE, ()) if "datavalue" in q]


def _label(entity: dict, lang: str) -> str:
    """In the language, or in the other: a number's is the same in both."""
    labels = entity.get("labels") or {}
    return next((labels[code]["value"] for code in (lang, wiki.OTHER[lang]) if code in labels), "")
