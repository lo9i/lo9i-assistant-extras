"""What was spent month by month, in all and by asset, for the web UI's Reports page.

A bill counts in the month it's for, as on the Bills page: its period, or its due date's month for a
one-off. Unpaid and estimated bills count too.
"""

import sqlite3
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from . import service
from .models import Asset, Bill, Obligation

MONTHS = 12


@dataclass(frozen=True)
class Month:
    # YYYY-MM.
    month: str
    total: float
    # Against the month before.
    change: float
    # The change as a fraction of the month before (0.25 is 25% more). None when nothing was spent then.
    ratio: float | None


@dataclass(frozen=True)
class Line:
    """An obligation's bills, or an asset's one-off ones (`obligation` None)."""

    obligation: Obligation | None
    # By month, only those with bills.
    months: dict[str, float]
    total: float


@dataclass(frozen=True)
class Group:
    """An asset's bills, or those of no asset (`asset` None)."""

    asset: Asset | None
    # By month, every month of the report.
    months: dict[str, float]
    total: float
    lines: list[Line]


def last_months(today: date, count: int = MONTHS) -> list[str]:
    """The last `count` months as YYYY-MM, this one first."""
    this = today.year * 12 + today.month - 1
    return [f"{m // 12:04d}-{m % 12 + 1:02d}" for m in range(this, this - count, -1)]


def month_of(bill: Bill) -> str:
    return bill.period or bill.due_date[:7]


def monthly(bills: Iterable[Bill], today: date) -> list[Month]:
    """Each of the last months' total, this one first, against the month before it. The oldest is compared
    too, with a month that isn't listed."""
    months = last_months(today, MONTHS + 1)
    sums = _by_month(bills)
    out = []
    for month, before in zip(months, months[1:], strict=False):
        total, previous = sums.get(month, 0.0), sums.get(before, 0.0)
        change = round(total - previous, 2)
        out.append(Month(month, total, change, change / previous if previous else None))
    return out


def by_asset(conn: sqlite3.Connection, bills: Iterable[Bill], today: date) -> list[Group]:
    """A group per asset, in the assets' order, then one for bills of no asset. Each has a line per
    obligation, and one for its one-off bills when it has any."""
    months = last_months(today)
    shown = set(months)
    found: dict[str | None, dict[int | None, list[Bill]]] = defaultdict(lambda: defaultdict(list))
    for b in bills:
        if month_of(b) in shown:
            found[b.asset_id][b.obligation_id].append(b)
    obligations = service.list_obligations(conn)

    def group(asset: Asset | None) -> Group:
        asset_id = asset.id if asset else None
        mine = found.get(asset_id, {})
        lines = [_line(o, mine.get(o.id, [])) for o in obligations if o.asset_id == asset_id]
        if None in mine:
            lines.append(_line(None, mine[None]))
        sums = _by_month(b for some in mine.values() for b in some)
        return Group(asset, {m: sums.get(m, 0.0) for m in months}, _sum(sums.values()), lines)

    return [group(a) for a in [*service.list_assets(conn), None]]


def _line(obligation: Obligation | None, bills: list[Bill]) -> Line:
    sums = _by_month(bills)
    return Line(obligation, dict(sorted(sums.items(), reverse=True)), _sum(sums.values()))


def _by_month(bills: Iterable[Bill]) -> dict[str, float]:
    sums: dict[str, float] = defaultdict(float)
    for b in bills:
        sums[month_of(b)] += b.amount
    return {m: round(v, 2) for m, v in sums.items()}


def _sum(amounts: Iterable[float]) -> float:
    return round(sum(amounts), 2)
