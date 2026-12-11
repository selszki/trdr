import os
from datetime import datetime, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.marketdata.alpaca import Bar
from trdr.marketdata.store import BarStore
from trdr.migrations import apply_migrations


UTC = timezone.utc
INGESTED = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


@pytest.fixture
def store():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        conn.execute("DELETE FROM bars")
        conn.execute("DELETE FROM instrument_aliases")
        conn.execute("DELETE FROM instruments")
        conn.execute(
            """INSERT INTO instruments
               (instrument_id, symbol, asset_class, active, liquid)
               VALUES ('AAPL', 'AAPL', 'equity', TRUE, TRUE)"""
        )
        conn.commit()
        yield BarStore(conn)


def make_bar(*, minute: int, close: str = "100.00") -> Bar:
    return Bar(
        instrument_id="AAPL",
        symbol="AAPL",
        timeframe="1Min",
        feed="iex",
        market_at=datetime(2026, 1, 5, 14, minute, tzinfo=UTC),
        open=Decimal("99.00"),
        high=Decimal("101.00"),
        low=Decimal("98.00"),
        close=Decimal(close),
        volume=Decimal("1000"),
    )


def test_add_bars_is_idempotent_for_identical_payloads(store):
    bars = [make_bar(minute=30), make_bar(minute=31)]
    assert store.add_bars(bars, INGESTED) == 2
    assert store.add_bars(bars, INGESTED) == 0


def test_as_of_excludes_bars_after_the_market_time(store):
    ingested = datetime(2026, 1, 5, 14, 0, tzinfo=UTC)
    store.add_bars([make_bar(minute=30), make_bar(minute=31)], ingested)
    bars = store.as_of(
        "AAPL",
        timeframe="1Min",
        feed="iex",
        as_of=datetime(2026, 1, 5, 14, 30, 30, tzinfo=UTC),
    )
    assert [bar.market_at.minute for bar in bars] == [30]


def test_as_of_excludes_a_bar_ingested_after_the_requested_time(store):
    store.add_bars([make_bar(minute=30)], INGESTED)
    before = datetime(2026, 1, 5, 14, 59, tzinfo=UTC)
    assert store.as_of("AAPL", timeframe="1Min", feed="iex", as_of=before) == []


def test_a_revision_is_kept_and_the_latest_known_print_wins(store):
    original = make_bar(minute=30, close="100.00")
    revision = make_bar(minute=30, close="101.00")
    store.add_bars([original], INGESTED)
    store.add_bars([revision], datetime(2026, 1, 5, 15, 5, tzinfo=UTC))

    early = store.as_of(
        "AAPL",
        timeframe="1Min",
        feed="iex",
        as_of=datetime(2026, 1, 5, 15, 2, tzinfo=UTC),
    )
    late = store.as_of(
        "AAPL",
        timeframe="1Min",
        feed="iex",
        as_of=datetime(2026, 1, 5, 15, 6, tzinfo=UTC),
    )
    assert [bar.close for bar in early] == [Decimal("100.00")]
    assert [bar.close for bar in late] == [Decimal("101.00")]


def test_bars_require_a_registered_instrument(store):
    unknown = Bar(
        instrument_id="MSFT",
        symbol="MSFT",
        timeframe="1Min",
        feed="iex",
        market_at=datetime(2026, 1, 5, 14, 30, tzinfo=UTC),
        open=Decimal("1"),
        high=Decimal("1"),
        low=Decimal("1"),
        close=Decimal("1"),
        volume=Decimal("1"),
    )
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        store.add_bars([unknown], INGESTED)
    store.conn.rollback()
