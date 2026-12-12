from datetime import date, datetime, timedelta, timezone

import pytest

from trdr.market_calendar import US_EQUITIES, ExchangeCalendar


UTC = timezone.utc
calendar = US_EQUITIES


def test_regular_session_uses_eastern_standard_time():
    session = calendar.session(date(2026, 1, 5))
    assert session is not None
    assert session.opens_at == datetime(2026, 1, 5, 14, 30, tzinfo=UTC)
    assert session.closes_at == datetime(2026, 1, 5, 21, 0, tzinfo=UTC)


def test_regular_session_follows_daylight_saving():
    session = calendar.session(date(2026, 7, 6))
    assert session is not None
    assert session.opens_at == datetime(2026, 7, 6, 13, 30, tzinfo=UTC)
    assert session.closes_at == datetime(2026, 7, 6, 20, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "day",
    [
        date(2026, 1, 1),  # New Year's Day
        date(2026, 1, 19),  # Martin Luther King Jr. Day
        date(2026, 2, 16),  # Washington's Birthday
        date(2026, 4, 3),  # Good Friday
        date(2026, 5, 25),  # Memorial Day
        date(2026, 6, 19),  # Juneteenth
        date(2026, 7, 3),  # Independence Day observed (July 4 is Saturday)
        date(2026, 9, 7),  # Labor Day
        date(2026, 11, 26),  # Thanksgiving
        date(2026, 12, 25),  # Christmas
    ],
)
def test_market_holidays_are_closed(day):
    assert calendar.session(day) is None
    assert not calendar.is_trading_day(day)


def test_weekend_is_closed():
    assert calendar.session(date(2026, 1, 10)) is None


def test_thanksgiving_friday_and_christmas_eve_close_early():
    thanksgiving_friday = calendar.session(date(2026, 11, 27))
    christmas_eve = calendar.session(date(2026, 12, 24))
    assert thanksgiving_friday is not None and christmas_eve is not None
    assert thanksgiving_friday.closes_at == datetime(2026, 11, 27, 18, 0, tzinfo=UTC)
    assert christmas_eve.closes_at == datetime(2026, 12, 24, 18, 0, tzinfo=UTC)


def test_new_year_on_saturday_closes_the_prior_friday():
    assert not calendar.is_trading_day(date(2021, 12, 31))
    assert calendar.is_trading_day(date(2022, 1, 3))


def test_juneteenth_is_not_observed_before_2022():
    assert calendar.is_trading_day(date(2021, 6, 18))


def test_is_open_respects_the_half_open_session():
    assert not calendar.is_open(datetime(2026, 1, 5, 14, 0, tzinfo=UTC))
    assert calendar.is_open(datetime(2026, 1, 5, 14, 30, tzinfo=UTC))
    assert calendar.is_open(datetime(2026, 1, 5, 20, 59, tzinfo=UTC))
    assert not calendar.is_open(datetime(2026, 1, 5, 21, 0, tzinfo=UTC))


def test_next_open_skips_friday_evening_and_the_weekend():
    friday_close = datetime(2026, 1, 9, 22, 0, tzinfo=UTC)
    assert calendar.next_open(friday_close) == datetime(2026, 1, 12, 14, 30, tzinfo=UTC)


def test_next_close_returns_current_close_during_the_session():
    assert calendar.next_close(datetime(2026, 1, 5, 16, 0, tzinfo=UTC)) == datetime(
        2026, 1, 5, 21, 0, tzinfo=UTC
    )


def test_sessions_between_counts_only_weekdays():
    sessions = calendar.sessions_between(date(2026, 1, 5), date(2026, 1, 11))
    assert len(sessions) == 5


def test_naive_query_is_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        calendar.is_open(datetime(2026, 1, 5, 15, 0))


def test_calendar_can_use_another_exchange_timezone():
    with pytest.raises(Exception):
        ExchangeCalendar("Not/AZone")
