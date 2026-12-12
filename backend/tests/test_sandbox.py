import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.backtest import BacktestConfig
from trdr.clock import FixedClock
from trdr.knowledge import KnowledgeStore
from trdr.marketdata import Bar, BarStore
from trdr.migrations import apply_migrations
from trdr.sandbox import run_sandbox


UTC = timezone.utc
START = datetime(2026, 1, 5, 14, 30, tzinfo=UTC)
AS_OF = START + timedelta(minutes=10)


@pytest.fixture
def stores():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        conn.execute("DELETE FROM bars")
        conn.execute("DELETE FROM instrument_aliases")
        conn.execute("DELETE FROM instruments")
        conn.execute("DELETE FROM knowledge_notes")
        conn.execute("DELETE FROM audit_log")
        conn.execute(
            """INSERT INTO instruments
               (instrument_id, symbol, asset_class, active, liquid)
               VALUES ('AAPL', 'AAPL', 'equity', TRUE, TRUE)"""
        )
        conn.commit()
        yield BarStore(conn), KnowledgeStore(conn, FixedClock(AS_OF))


def bar(price, minute):
    value = Decimal(str(price))
    return Bar(
        instrument_id="AAPL",
        symbol="AAPL",
        timeframe="1Min",
        feed="SIP",
        market_at=START + timedelta(minutes=minute),
        open=value,
        high=value,
        low=value,
        close=value,
        volume=Decimal("1000000"),
    )


def config():
    return BacktestConfig(
        lookback=2,
        entry_threshold=Decimal("0.005"),
        exit_threshold=Decimal("-0.005"),
        fee=Decimal("1"),
        slippage_fraction=Decimal("0.001"),
        risk_fraction=Decimal("0.01"),
        stop_distance_fraction=Decimal("0.05"),
        max_position_fraction=Decimal("0.5"),
        initial_equity=Decimal("100000"),
    )


def test_sandbox_backtests_stored_bars_and_writes_an_estimate_note(stores):
    bar_store, knowledge = stores
    bars = [bar(price, i) for i, price in enumerate([100, 100, 101, 102, 103])]
    bar_store.add_bars(bars, START)

    result = run_sandbox(
        bar_store,
        knowledge,
        instrument_id="AAPL",
        timeframe="1Min",
        feed="SIP",
        as_of=AS_OF,
        config=config(),
    )
    assert len(result.trades) == 1
    notes = knowledge.notes()
    assert len(notes) == 1
    note = notes[0]
    assert note["label"] == "estimate"
    assert note["topic"] == "sandbox: AAPL 1Min"
    assert "net_return" in note["body"]


def test_repeating_the_same_sandbox_run_is_idempotent(stores):
    bar_store, knowledge = stores
    bar_store.add_bars([bar(price, i) for i, price in enumerate([100, 100, 101, 102, 103])], START)
    for _ in range(2):
        run_sandbox(
            bar_store,
            knowledge,
            instrument_id="AAPL",
            timeframe="1Min",
            feed="SIP",
            as_of=AS_OF,
            config=config(),
        )
    assert len(knowledge.notes()) == 1


def test_sandbox_without_bars_is_flat_and_still_audited(stores):
    bar_store, knowledge = stores
    result = run_sandbox(
        bar_store,
        knowledge,
        instrument_id="AAPL",
        timeframe="1Min",
        feed="SIP",
        as_of=AS_OF,
        config=config(),
    )
    assert result.final_equity == Decimal("100000")
    assert result.trades == ()
    assert len(knowledge.notes()) == 1
