"""What's spent in another currency, in the trip's budget's, at the rate of the day it was spent: fawazahmed0's
currency-api (free, no key; github.com/fawazahmed0/exchange-api), a file a day since March 2024, with the peso's
official rate. The amount paid is what's kept; this one is worked out each time."""

import sqlite3
from datetime import date, timedelta

from .online import OnlineError, known, read, refresh

# The day's file, and the same one elsewhere.
SOURCES = (
    "https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@{day}/v1/currencies/usd.min.json",
    "https://{day}.currency-api.pages.dev/v1/currencies/usd.min.json",
)
# What the page offers; the first two can be a budget's.
CURRENCIES = (
    "ARS", "USD", "EUR", "BRL", "CLP", "UYU", "PYG", "BOB", "PEN", "COP", "MXN", "GBP", "CAD", "CHF", "JPY", "AUD",
    "NZD", "CNY", "KRW", "THB", "IDR", "VND", "INR", "AED", "ILS", "TRY", "ZAR", "EGP", "MAD", "CZK", "PLN", "HUF",
    "DKK", "SEK", "NOK", "ISK", "CUP", "DOP", "CRC", "HKD", "SGD", "MYR", "PHP",
)  # fmt: skip
# A day's file may come out late: the days before it that do for it, asked again after.
BACK = 3
LATE = timedelta(hours=6)


def convert(conn: sqlite3.Connection, amount: float, currency: str, to: str, day: str | None) -> dict | None:
    """`amount` in `to`, with its `rate` (how many of `currency` one of `to` is) and the day it's of; None while that
    day's rates aren't known."""
    found = known(conn, f"rates:{day}") if day else None
    if not found or currency not in found["usd"] or to not in found["usd"]:
        return None
    rate = found["usd"][currency] / found["usd"][to]
    return {"amount": round(amount / rate, 2), "currency": to, "rate": float(f"{rate:.6g}"), "rate_date": found["day"]}


def update(conn: sqlite3.Connection, days: set[str]) -> bool:
    """Read the days' rates not known yet. Whether any was. Raises OnlineError."""
    return any([refresh(conn, f"rates:{day}", _lasts(conn, day), lambda day=day: _read(day)) for day in sorted(days)])


def _lasts(conn: sqlite3.Connection, day: str) -> timedelta | None:
    found = known(conn, f"rates:{day}")
    # Another day's stands in for it only while its own may still come.
    late = found and found["day"] != day and date.fromisoformat(day) > date.today() - timedelta(days=BACK)
    return LATE if late else None


def _read(day: str) -> dict:
    failed: OnlineError | None = None
    for back in range(BACK + 1):
        asked = (date.fromisoformat(day) - timedelta(days=back)).isoformat()
        for source in SOURCES:
            try:
                usd = read(source.format(day=asked)).json()["usd"]
            except OnlineError as e:
                failed = e
                continue
            return {"day": asked, "usd": {c: usd[c.lower()] for c in CURRENCIES if usd.get(c.lower())}}
    raise failed or OnlineError("no rates")
