"""Clock abstraction and UTC trading-session boundaries.

Deterministic code never calls ``datetime.now()`` directly: replay, the sandbox
and workers all take a :class:`Clock`, so time can be fixed or advanced
explicitly and every run stays reproducible.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Protocol


class Clock(Protocol):
    """Anything that can report the current UTC instant."""

    def now(self) -> datetime: ...


class SystemClock:
    """Wall clock. Only API/worker entry points should use this."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)


@dataclass
class FixedClock:
    """Advanceable clock for tests, replay and the sandbox."""

    _now: datetime

    def __post_init__(self) -> None:
        _require_aware(self._now, "FixedClock")

    def now(self) -> datetime:
        return self._now

    def set(self, at: datetime) -> None:
        _require_aware(at, "FixedClock")
        if at < self._now:
            raise ValueError("FixedClock cannot move backwards")
        self._now = at

    def advance(self, delta: timedelta) -> datetime:
        if delta < timedelta(0):
            raise ValueError("FixedClock cannot move backwards")
        self._now += delta
        return self._now


@dataclass(frozen=True)
class Session:
    """A half-open UTC trading window: ``opens_at <= at < closes_at``."""

    opens_at: datetime
    closes_at: datetime

    def __post_init__(self) -> None:
        _require_aware(self.opens_at, "Session.opens_at")
        _require_aware(self.closes_at, "Session.closes_at")
        if self.closes_at <= self.opens_at:
            raise ValueError("Session must close after it opens")

    def contains(self, at: datetime) -> bool:
        _require_aware(at, "at")
        return self.opens_at <= at < self.closes_at


def session_for(day: date, open_utc_minute: int, close_utc_minute: int) -> Session:
    """Build the UTC session for a calendar day from minute offsets."""

    _validate_window(open_utc_minute, close_utc_minute)
    midnight = datetime.combine(day, time(0), tzinfo=timezone.utc)
    return Session(
        opens_at=midnight + timedelta(minutes=open_utc_minute),
        closes_at=midnight + timedelta(minutes=close_utc_minute),
    )


def in_session(
    at: datetime,
    open_utc_minute: int,
    close_utc_minute: int,
    weekdays: frozenset[int] | tuple[int, ...],
) -> bool:
    """True when ``at`` falls inside the configured UTC weekday window."""

    _require_aware(at, "at")
    _validate_window(open_utc_minute, close_utc_minute)
    utc = at.astimezone(timezone.utc)
    if utc.weekday() not in weekdays:
        return False
    minute = utc.hour * 60 + utc.minute
    return open_utc_minute <= minute < close_utc_minute


def next_open(
    at: datetime,
    open_utc_minute: int,
    close_utc_minute: int,
    weekdays: frozenset[int] | tuple[int, ...],
) -> datetime:
    """The first session open at or after ``at`` (searches up to eight days)."""

    _require_aware(at, "at")
    utc = at.astimezone(timezone.utc)
    day = utc.date()
    for offset in range(8):
        candidate_day = day + timedelta(days=offset)
        if candidate_day.weekday() not in weekdays:
            continue
        session = session_for(candidate_day, open_utc_minute, close_utc_minute)
        if session.opens_at >= utc:
            return session.opens_at
    raise ValueError("no session open found within eight days")


def next_close(
    at: datetime,
    open_utc_minute: int,
    close_utc_minute: int,
    weekdays: frozenset[int] | tuple[int, ...],
) -> datetime:
    """The first session close after ``at`` (searches up to eight days)."""

    _require_aware(at, "at")
    utc = at.astimezone(timezone.utc)
    day = utc.date()
    for offset in range(8):
        candidate_day = day + timedelta(days=offset)
        if candidate_day.weekday() not in weekdays:
            continue
        session = session_for(candidate_day, open_utc_minute, close_utc_minute)
        if session.closes_at > utc:
            return session.closes_at
    raise ValueError("no session close found within eight days")


def _require_aware(value: datetime, name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime")
    if value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _validate_window(open_utc_minute: int, close_utc_minute: int) -> None:
    if not 0 <= open_utc_minute < close_utc_minute <= 24 * 60:
        raise ValueError("session window must satisfy 0 <= open < close <= 1440")
