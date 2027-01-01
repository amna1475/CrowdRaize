"""Calendar reporting periods: whole months, quarters and years only. Pure functions."""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta

from crowdraise.distributions.constants import ANNUALLY, FREQUENCIES, MONTHLY, QUARTERLY

_MONTHS = {MONTHLY: 1, QUARTERLY: 3, ANNUALLY: 12}


@dataclass(frozen=True)
class Period:
    start: date
    end: date


def period_for(day: date, frequency: str) -> Period:
    """The period of `frequency` that contains `day`."""
    months = _MONTHS[frequency]
    first = (day.month - 1) // months * months + 1
    last = first + months - 1
    return Period(date(day.year, first, 1), date(day.year, last, monthrange(day.year, last)[1]))


def frequency_of(start: date, end: date) -> str | None:
    """The frequency whose calendar period is exactly `start`..`end`, else None."""
    return next((f for f in FREQUENCIES if period_for(start, f) == Period(start, end)), None)


def previous(period: Period, frequency: str) -> Period:
    return period_for(period.start - timedelta(days=1), frequency)
