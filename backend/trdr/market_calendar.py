"""US equity exchange calendar: local-time sessions, DST, holidays, half-days.

Regular hours are 09:30-16:00 America/New_York; early closes are 13:00. Holiday
observation follows the NYSE rule (Saturday -> preceding Friday, Sunday ->
following Monday), Good Friday is derived from Easter, and Juneteenth is
observed from 2022 onward. Ad-hoc closures (national days of mourning, weather)
are listed explicitly so history is not silently wrong.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

from trdr.clock import Session


EASTERN = "America/New_York"
OPEN_TIME = time(9, 30)
CLOSE_TIME = time(16, 0)
EARLY_CLOSE_TIME = time(13, 0)

# Sessions cancelled outside the recurring rules. Extend only with a date that
# is a documented exchange closure, never to paper over missing data.
EXTRA_CLOSURES: frozenset[date] = frozenset(
    {
        date(2001, 9, 11),
        date(2001, 9, 12),
        date(2001, 9, 13),
        date(2001, 9, 14),
        date(2004, 6, 11),  # Reagan national day of mourning
        date(2007, 1, 2),  # Ford national day of mourning
        date(2012, 10, 29),  # Hurricane Sandy
        date(2012, 10, 30),  # Hurricane Sandy
        date(2018, 12, 5),  # George H. W. Bush national day of mourning
        date(2025, 1, 9),  # Carter national day of mourning
    }
)

_JUNETEENTH_FIRST_YEAR = 2022


class ExchangeCalendar:
    """Regular-hours calendar for US equities (NYSE/Nasdaq)."""

    def __init__(self, timezone_name: str = EASTERN):
        self.tz = ZoneInfo(timezone_name)

    def is_trading_day(self, day: date) -> bool:
        return day.weekday() < 5 and day not in _closures(day.year)

    def session(self, day: date) -> Session | None:
        """The UTC session for ``day``, or None when the market is closed."""

        if not self.is_trading_day(day):
            return None
        close = EARLY_CLOSE_TIME if day in _early_closes(day.year) else CLOSE_TIME
        opens_at = datetime.combine(day, OPEN_TIME, tzinfo=self.tz).astimezone(
            timezone.utc
        )
        closes_at = datetime.combine(day, close, tzinfo=self.tz).astimezone(
            timezone.utc
        )
        return Session(opens_at=opens_at, closes_at=closes_at)

    def is_open(self, at: datetime) -> bool:
        _require_aware(at, "at")
        utc = at.astimezone(timezone.utc)
        session = self.session(utc.astimezone(self.tz).date())
        return session is not None and session.contains(utc)

    def next_open(self, at: datetime) -> datetime:
        """First session open at or after ``at``."""

        _require_aware(at, "at")
        utc = at.astimezone(timezone.utc)
        day = utc.astimezone(self.tz).date()
        for offset in range(0, 400):
            session = self.session(day + timedelta(days=offset))
            if session is not None and session.opens_at >= utc:
                return session.opens_at
        raise ValueError("no session open found within 400 days")

    def next_close(self, at: datetime) -> datetime:
        """First session close strictly after ``at``."""

        _require_aware(at, "at")
        utc = at.astimezone(timezone.utc)
        day = utc.astimezone(self.tz).date()
        for offset in range(0, 400):
            session = self.session(day + timedelta(days=offset))
            if session is not None and session.closes_at > utc:
                return session.closes_at
        raise ValueError("no session close found within 400 days")

    def sessions_between(self, start: date, end: date) -> list[Session]:
        """Every session in ``[start, end]`` inclusive."""

        if end < start:
            raise ValueError("end must not precede start")
        result: list[Session] = []
        day = start
        while day <= end:
            session = self.session(day)
            if session is not None:
                result.append(session)
            day += timedelta(days=1)
        return result


US_EQUITIES = ExchangeCalendar()


@lru_cache(maxsize=None)
def _closures(year: int) -> frozenset[date]:
    days: set[date] = set()

    def observe(day: date) -> None:
        observed = _observed(day)
        if observed.year == year:
            days.add(observed)

    observe(date(year, 1, 1))
    days.add(_nth_weekday(year, 1, 0, 3))  # Martin Luther King Jr. Day
    days.add(_nth_weekday(year, 2, 0, 3))  # Washington's Birthday
    days.add(_easter(year) - timedelta(days=2))  # Good Friday
    days.add(_last_weekday(year, 5, 0))  # Memorial Day
    if year >= _JUNETEENTH_FIRST_YEAR:
        observe(date(year, 6, 19))
    observe(date(year, 7, 4))
    days.add(_nth_weekday(year, 9, 0, 1))  # Labor Day
    days.add(_nth_weekday(year, 11, 3, 4))  # Thanksgiving
    observe(date(year, 12, 25))

    # New Year's Day of the following year can be observed on Dec 31.
    next_new_year = _observed(date(year + 1, 1, 1))
    if next_new_year.year == year:
        days.add(next_new_year)

    days |= {day for day in EXTRA_CLOSURES if day.year == year}
    return frozenset(days)


@lru_cache(maxsize=None)
def _early_closes(year: int) -> frozenset[date]:
    days: set[date] = set()
    thanksgiving = _nth_weekday(year, 11, 3, 4)
    days.add(thanksgiving + timedelta(days=1))

    july_third = date(year, 7, 3)
    if july_third.weekday() < 5 and july_third not in _closures(year):
        days.add(july_third)

    christmas_eve = date(year, 12, 24)
    if christmas_eve.weekday() < 5 and christmas_eve not in _closures(year):
        days.add(christmas_eve)
    return frozenset(days)


def _observed(day: date) -> date:
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The n-th given weekday (Mon=0) of a month, 1-indexed."""

    if n < 1:
        raise ValueError("n must be at least 1")
    day = date(year, month, 1)
    offset = (weekday - day.weekday()) % 7
    return day + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    if month == 12:
        day = date(year, 12, 31)
    else:
        day = date(year, month + 1, 1) - timedelta(days=1)
    return day - timedelta(days=(day.weekday() - weekday) % 7)


def _easter(year: int) -> date:
    """Gregorian Easter Sunday (Anonymous Gregorian algorithm)."""

    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _require_aware(value: datetime, name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime")
    if value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
