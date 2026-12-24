"""Where a chart's marks go, for the Reports page's inline SVG (_charts.html).

Across, positions are percentages, one equal slot per month (shared by its bars, when it has several), and down they're pixels: the charts take their
card's width with their text and dots at their own size.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Mark:
    """A value's place in a chart: its slot, and its dot or its bar's top."""

    left: float
    center: float
    y: float
    value: float


@dataclass(frozen=True)
class Chart:
    # A slot's width, in %.
    slot: float
    # Where the plot starts and ends, in pixels from the top.
    top: float
    base: float
    marks: list[Mark]
    # The y axis' amounts and where each goes, from 0 up. Only 0 when every value is.
    ticks: list[tuple[float, float]]


# The part of a month's slot left empty on each side of its bars.
GAP = 0.08


def chart(values: Sequence[float], top: float, base: float, *, per_month: int = 1) -> Chart:
    """The values left to right, up to a round amount at the plot's top. With several `per_month`, a month's come
    one after the other and share its slot, less a gap on each side."""
    amounts = _ticks(max(values, default=0))
    scale = amounts[-1]

    def y(value: float) -> float:
        return round(base - (base - top) * value / scale, 1) if scale else base

    month = 100 * per_month / len(values) if values else 100
    gap = month * GAP if per_month > 1 else 0
    slot = (month - 2 * gap) / per_month
    marks = []
    for i, value in enumerate(values):
        left = i // per_month * month + gap + i % per_month * slot
        marks.append(Mark(round(left, 3), round(left + slot / 2, 3), y(value), value))
    return Chart(round(slot, 3), top, base, marks, [(a, y(a)) for a in amounts])


def _ticks(highest: float) -> list[float]:
    """0 and up to five round amounts, evenly spaced, the last at or above the highest value."""
    if highest <= 0:
        return [0.0]
    rough = highest / 4
    power = 10 ** math.floor(math.log10(rough))
    step = next(n * power for n in (1, 2, 5, 10) if n * power >= rough * (1 - 1e-9))
    return [round(i * step, 6) for i in range(math.ceil(highest / step - 1e-9) + 1)]
