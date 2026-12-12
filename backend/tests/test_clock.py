from datetime import date, datetime, timedelta, timezone

import pytest

from trdr.clock import (
    FixedClock,
    Session,
    SystemClock,
    in_session,
    next_close,
    next_open,
    session_for,
)


UTC = timezone.utc
WEEKDAYS = frozenset({0, 1, 2, 3, 4})


def test_fixed_clock_requires_timezone():
    with pytest.raises(ValueError, match="timezone-aware"):
        FixedClock(datetime(2026, 1, 5, 14, 30))


def test_fixed_clock_advances_but_never_backwards():
    clock = FixedClock(datetime(2026, 1, 5, 14, 30, tzinfo=UTC))
    assert clock.advance(timedelta(minutes=5)) == datetime(2026, 1, 5, 14, 35, tzinfo=UTC)
    with pytest.raises(ValueError, match="backwards"):
        clock.advance(timedelta(minutes=-1))
    with pytest.raises(ValueError, match="backwards"):
        clock.set(datetime(2026, 1, 5, 14, 0, tzinfo=UTC))


def test_system_clock_is_timezone_aware_utc():
    now = SystemClock().now()
    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(0)


def test_session_is_half_open():
    session = session_for(date(2026, 1, 5), 13 * 60 + 30, 21 * 60)
    assert session.contains(session.opens_at)
    assert not session.contains(session.closes_at)
    assert session.closes_at - session.opens_at == timedelta(hours=7, minutes=30)


def test_session_rejects_inverted_window():
    with pytest.raises(ValueError, match="0 <= open < close"):
        session_for(date(2026, 1, 5), 21 * 60, 13 * 60)
    with pytest.raises(ValueError, match="Session must close"):
        Session(
            opens_at=datetime(2026, 1, 5, 21, tzinfo=UTC),
            closes_at=datetime(2026, 1, 5, 13, tzinfo=UTC),
        )


def test_in_session_checks_weekday_and_minute_window():
    monday_open = datetime(2026, 1, 5, 14, 0, tzinfo=UTC)
    assert in_session(monday_open, 13 * 60 + 30, 21 * 60, WEEKDAYS)
    assert not in_session(monday_open, 14 * 60 + 1, 21 * 60, WEEKDAYS)
    saturday = datetime(2026, 1, 10, 15, 0, tzinfo=UTC)
    assert not in_session(saturday, 13 * 60 + 30, 21 * 60, WEEKDAYS)


def test_next_open_skips_the_weekend():
    friday_close = datetime(2026, 1, 9, 21, 0, tzinfo=UTC)
    assert next_open(friday_close, 13 * 60 + 30, 21 * 60, WEEKDAYS) == datetime(
        2026, 1, 12, 13, 30, tzinfo=UTC
    )


def test_next_close_uses_the_current_session_when_still_open():
    monday = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)
    assert next_close(monday, 13 * 60 + 30, 21 * 60, WEEKDAYS) == datetime(
        2026, 1, 5, 21, 0, tzinfo=UTC
    )


def test_naive_datetime_is_rejected_everywhere():
    with pytest.raises(ValueError, match="timezone-aware"):
        in_session(datetime(2026, 1, 5, 15, 0), 13 * 60 + 30, 21 * 60, WEEKDAYS)
    with pytest.raises(ValueError, match="timezone-aware"):
        next_open(datetime(2026, 1, 5, 15, 0), 13 * 60 + 30, 21 * 60, WEEKDAYS)
