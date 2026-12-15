"""Numbers for the dashboard charts. Whole numbers only, no drawing here.

The templates turn these into a donut (SVG) and small daily bars (CSS).
"""

from dataclasses import dataclass
from datetime import date, timedelta

DONUT_UNITS = 1000   # the donut circle is drawn as 1000 units long
SLICE_GAP = 8        # units left empty between slices so they stay apart


@dataclass
class Slice:
    name: str
    paise: int
    percent: int       # whole percent; all slices add up to exactly 100
    start: int         # where the slice starts on the circle (0-1000)
    length: int        # how long it is, gap already taken off


def whole_percents(values: list[int]) -> list[int]:
    """Whole percentages that add up to exactly 100 (largest remainder method).

    Plain rounding can give 99 or 101 in total. Here everyone first gets the
    rounded-down percent; the points still missing go to the biggest leftovers.
    """
    total = sum(values)
    if total == 0:
        return [0] * len(values)
    floors = [v * 100 // total for v in values]
    leftovers = [v * 100 % total for v in values]
    missing = 100 - sum(floors)
    by_leftover = sorted(range(len(values)), key=lambda i: -leftovers[i])
    for i in by_leftover[:missing]:
        floors[i] += 1
    return floors


def donut_slices(parts: list[tuple[str, int]]) -> list[Slice]:
    """parts: (name, paise) in the order they should go round the circle."""
    parts = [(n, p) for n, p in parts if p > 0]
    total = sum(p for _, p in parts)
    if total == 0:
        return []
    percents = whole_percents([p for _, p in parts])
    slices, start = [], 0
    for (name, paise), percent in zip(parts, percents):
        size = paise * DONUT_UNITS // total
        gap = SLICE_GAP if len(parts) > 1 else 0
        slices.append(Slice(name, paise, percent, start, max(size - gap, 1)))
        start += size
    return slices


@dataclass
class DayBar:
    day: date
    paise: int
    height: int   # 0-100, percent of the tallest day


def daily_bars(spends, first_day: date, last_day: date) -> list[DayBar]:
    """One bar per day from first_day to last_day. spends: objects with spent_on and amount_paise."""
    totals: dict[date, int] = {}
    for s in spends:
        totals[s.spent_on] = totals.get(s.spent_on, 0) + s.amount_paise
    days = [first_day + timedelta(days=i) for i in range((last_day - first_day).days + 1)]
    tallest = max([totals.get(d, 0) for d in days] + [1])
    return [DayBar(d, totals.get(d, 0), totals.get(d, 0) * 100 // tallest) for d in days]


def percent_change(now: int, before: int) -> int | None:
    """Whole-percent change from before to now. None when there is nothing to compare with."""
    if before <= 0:
        return None
    change = (now - before) * 100
    # Round towards zero, so -11.6% shows as -11%, never overstating the change.
    return change // before if change >= 0 else -((-change) // before)
