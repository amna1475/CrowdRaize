"""Reporting periods (DIST-F01): whole calendar months, quarters and years. Pure functions."""

import calendar
from dataclasses import dataclass
from datetime import date, timedelta

from crowdraise.distributions.constants import ANNUALLY, FREQUENCIES, MONTHLY, QUARTERLY

_MONTHS = {MONTHLY: 1, QUARTERLY: 3, ANNUALLY: 12}


@dataclass(frozen=True)
class Period:
    frequency: str
    start: date
    end: date


def period_for(day: date, frequency: str) -> Period:
    """The calendar period of `frequency` that contains `day`."""
    if frequency not in FREQUENCIES:
        raise ValueError(f"unknown frequency {frequency!r}")
    size = _MONTHS[frequency]
    first = (day.month - 1) // size * size + 1
    last = first + size - 1
    return Period(frequency, date(day.year, first, 1), date(day.year, last, calendar.monthrange(day.year, last)[1]))


def frequency_of(start: date, end: date) -> str | None:
    """`monthly`, `quarterly` or `annually` when start and end are exactly one calendar period, else None."""
    for frequency in FREQUENCIES:
        period = period_for(start, frequency)
        if (period.start, period.end) == (start, end):
            return frequency
    return None


def previous(period: Period) -> Period:
    return period_for(period.start - timedelta(days=1), period.frequency)
