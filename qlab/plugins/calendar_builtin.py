"""calendar.builtin - trading calendars for multi-asset alignment (registry "calendar").

A calendar answers one question: on which dates is the venue expected to print a daily bar?
That separates a *closed* day (weekend, holiday: the last price is carried and marked stale)
from a *missing* bar (expected but absent: stays NaN).

Built-ins (rule-based, no third-party calendar package):

* ``crypto_24_7``  every calendar day
* ``fx_24_5``      Monday-Friday, closed 1 Jan and 25 Dec
* ``weekdays``     Monday-Friday
* ``nyse``         Monday-Friday minus NYSE full-day holidays (rules since 1998 incl. weekend
                   observance, Juneteenth from 2022) plus listed one-off closures

A bar that exists on a date the calendar calls closed is still accepted (data wins over rules
for open days); it is only an *expected* bar that can be missing. Add your own calendar with
``ctx.register("calendar", name, obj)`` where obj has ``sessions(start, end)``.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

NYSE_SPECIAL_CLOSURES = (
    "2001-09-11", "2001-09-12", "2001-09-13", "2001-09-14",   # September 11
    "2004-06-11",                                             # Reagan funeral
    "2007-01-02",                                             # Ford funeral
    "2012-10-29", "2012-10-30",                               # Hurricane Sandy
    "2018-12-05",                                             # G.H.W. Bush funeral
    "2025-01-09",                                             # Carter funeral
)


def _easter(y: int) -> date:
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(y, month, day)


def _nth_weekday(y: int, month: int, weekday: int, n: int) -> date:
    d = date(y, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_weekday(y: int, month: int, weekday: int) -> date:
    d = date(y + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _observed(d: date) -> date:
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def nyse_holidays(y: int) -> set:
    hol = set()
    ny = date(y, 1, 1)
    if ny.weekday() == 6:
        hol.add(ny + timedelta(days=1))
    elif ny.weekday() != 5:          # NYSE does not observe New Year on the prior Friday
        hol.add(ny)
    hol.add(_nth_weekday(y, 1, 0, 3))          # Martin Luther King Jr. Day
    hol.add(_nth_weekday(y, 2, 0, 3))          # Presidents' Day
    hol.add(_easter(y) - timedelta(days=2))    # Good Friday
    hol.add(_last_weekday(y, 5, 0))            # Memorial Day
    if y >= 2022:
        hol.add(_observed(date(y, 6, 19)))     # Juneteenth
    hol.add(_observed(date(y, 7, 4)))          # Independence Day
    hol.add(_nth_weekday(y, 9, 0, 1))          # Labor Day
    hol.add(_nth_weekday(y, 11, 3, 4))         # Thanksgiving
    hol.add(_observed(date(y, 12, 25)))        # Christmas
    return hol


class Calendar:
    def __init__(self, name: str, weekdays=(0, 1, 2, 3, 4, 5, 6), holidays=None):
        self.name = name
        self.weekdays = set(weekdays)
        self._holidays = holidays

    def holidays(self, start: pd.Timestamp, end: pd.Timestamp) -> set:
        if self._holidays is None:
            return set()
        out = set()
        for y in range(start.year, end.year + 1):
            out |= {pd.Timestamp(d) for d in self._holidays(y)}
        return out

    def sessions(self, start, end) -> pd.DatetimeIndex:
        s, e = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
        if s.tzinfo is not None:
            s, e = s.tz_localize(None), e.tz_localize(None)
        days = pd.date_range(s, e, freq="D")
        days = days[np.isin(np.asarray(days.day_of_week), sorted(self.weekdays))]
        hol = self.holidays(s, e)
        return days[~days.isin(list(hol))] if hol else days


def _fx_holidays(y):
    return {date(y, 1, 1), date(y, 12, 25)}


def _nyse(y):
    return nyse_holidays(y) | {pd.Timestamp(d).date() for d in NYSE_SPECIAL_CLOSURES
                               if pd.Timestamp(d).year == y}


CALENDARS = {
    "crypto_24_7": Calendar("crypto_24_7"),
    "fx_24_5": Calendar("fx_24_5", range(5), _fx_holidays),
    "weekdays": Calendar("weekdays", range(5)),
    "nyse": Calendar("nyse", range(5), _nyse),
}


def apply(ctx, config):
    for name, cal in CALENDARS.items():
        ctx.register("calendar", name, cal)
