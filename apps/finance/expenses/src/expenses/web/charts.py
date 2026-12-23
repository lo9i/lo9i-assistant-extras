"""Where a chart's marks go, for the Reports page's inline SVG (_charts.html).

Across, positions are percentages, one equal slot per month, and down they're pixels: the charts take their
card's width with their text and dots at their own size.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Mark:
    """A month's place in a chart: its slot, and its dot or its bar's top."""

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
    # The highest mark, the latest of equals. None when every value is 0.
    peak: Mark | None


def chart(values: Sequence[float], top: float, base: float, *, axis: bool = True) -> Chart:
    """The values left to right. With an axis the plot's top is a round amount, else the highest value."""
    highest = max(values, default=0)
    amounts = _ticks(highest) if axis else [0.0]
    scale = amounts[-1] if axis else highest

    def y(value: float) -> float:
        return round(base - (base - top) * value / scale, 1) if scale else base

    slot = 100 / len(values) if values else 100
    marks = [Mark(round(i * slot, 3), round((i + 0.5) * slot, 3), y(v), v) for i, v in enumerate(values)]
    peak = next((m for m in reversed(marks) if m.value == highest), None) if highest else None
    return Chart(round(slot, 3), top, base, marks, [(a, y(a)) for a in amounts], peak)


def _ticks(highest: float) -> list[float]:
    """0 and up to five round amounts, evenly spaced, the last at or above the highest value."""
    if highest <= 0:
        return [0.0]
    rough = highest / 4
    power = 10 ** math.floor(math.log10(rough))
    step = next(n * power for n in (1, 2, 5, 10) if n * power >= rough * (1 - 1e-9))
    return [round(i * step, 6) for i in range(math.ceil(highest / step - 1e-9) + 1)]
