"""Shared date helpers."""
from __future__ import annotations

import calendar
from datetime import date


def add_months(d: date, k: int) -> date:
    """d shifted by k calendar months, clamping the day to the target
    month's length (e.g. Jan 31 + 1 month -> Feb 28/29)."""
    total = d.month - 1 + k
    year = d.year + total // 12
    month = total % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def daterange(start: date, end: date):
    """Inclusive iterator of dates from start to end."""
    d = start
    one = date.resolution
    while d <= end:
        yield d
        d = d + one
