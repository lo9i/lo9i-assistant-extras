"""What each traveler may need to get into the trip's countries: the Passport Index's list by nationality
(github.com/ilyankou/passport-index-dataset, MIT), free and without a key. It's a hint, never a certainty: it doesn't
know residents, ID cards accepted instead of passports, minors or rules that changed since, so whoever shows it says to
confirm it (CONFIRM)."""

import csv
import io
import sqlite3
from datetime import timedelta

from .online import known, read, refresh

SOURCE = "https://raw.githubusercontent.com/ilyankou/passport-index-dataset/master/passport-index-tidy-iso2.csv"
SOURCE_PAGE = "https://www.passportindex.org/"
# IATA's, what airlines check at the counter.
CONFIRM = "https://www.iata.org/en/services/compliance/timatic/travel-documentation/"
LASTS = timedelta(days=7)
# The list's words, and the ones for a stay without a visa: its days.
_KINDS = {
    "visa free": "free", "visa on arrival": "on_arrival", "eta": "eta", "e-visa": "e_visa", "visa required": "visa",
    "no admission": "refused",
}  # fmt: skip


def countries(trip: dict) -> list[str]:
    """Those they sleep in, but home's."""
    return list(
        dict.fromkeys(s["country"] for s in trip["stays"] if s["country"] and s["country"] != s["home_country"])
    )


def notes(conn: sqlite3.Connection, trip: dict) -> list[dict]:
    """By traveler with a nationality and country: `needs` (free, on_arrival, eta, e_visa, visa, refused) and the `days`
    without a visa when the list says."""
    out = []
    for d in trip["documents"]:
        found = known(conn, f"entry:{d['nationality']}") if d["nationality"] else None
        for country in countries(trip) if found else []:
            said = (found or {}).get(country)
            if said and country != d["nationality"]:
                days = int(said) if said.isdigit() else None
                needs = "free" if days else _KINDS.get(said)
                if needs:
                    out.append({"traveler": d["traveler"], "country": country, "needs": needs, "days": days})
    return out


def update(conn: sqlite3.Connection, trip: dict) -> bool:
    """Read the list for the travelers' nationalities, when there's a country to tell about. Raises OnlineError."""
    if not countries(trip):
        return False
    wanted = {d["nationality"] for d in trip["documents"] if d["nationality"]}
    rows: list[dict] = []

    def ask(nationality: str) -> dict[str, str]:
        # One file has them all.
        if not rows:
            rows.extend(csv.DictReader(io.StringIO(read(SOURCE).text)))
        return {r["Destination"]: r["Requirement"] for r in rows if r["Passport"] == nationality}

    return any([refresh(conn, f"entry:{n}", LASTS, lambda n=n: ask(n)) for n in sorted(wanted)])
