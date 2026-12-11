import os
from datetime import datetime, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.attribution import attribution_report
from trdr.backtest import BacktestConfig
from trdr.broker.paper import PaperBroker
from trdr.clock import FixedClock
from trdr.costs import cost_report
from trdr.decisions import Instrument
from trdr.knowledge import KnowledgeStore
from trdr.marketdata import Bar, BarStore
from trdr.migrations import apply_migrations
from trdr.oms import OrderManager
from trdr.sandbox import run_risk_gated_sandbox, sandbox_policy


UTC = timezone.utc
START = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)
AS_OF = datetime(2026, 1, 9, 16, 0, tzinfo=UTC)


@pytest.fixture
def env():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        conn.execute("DELETE FROM fills")
        conn.execute("DELETE FROM order_events")
        conn.execute("DELETE FROM orders")
        conn.execute("DELETE FROM incidents")
        conn.execute("DELETE FROM bars")
        conn.execute("DELETE FROM instrument_aliases")
        conn.execute("DELETE FROM instruments")
        conn.execute("DELETE FROM knowledge_notes")
        conn.execute("DELETE FROM audit_log")
        conn.execute(
            """INSERT INTO instruments
               (instrument_id, symbol, asset_class, sector, active, liquid)
               VALUES ('AAPL', 'AAPL', 'equity', 'technology', TRUE, TRUE)"""
        )
        conn.commit()
        broker = PaperBroker(lambda symbol: Decimal("0"))
        yield {
            "conn": conn,
            "bars": BarStore(conn),
            "knowledge": KnowledgeStore(conn, FixedClock(AS_OF)),
            "orders": OrderManager(conn, broker, FixedClock(START), origin="sandbox"),
            "live_orders": OrderManager(conn, broker, FixedClock(START), origin="live"),
            "broker": broker,
        }


def daily_bar(day, price):
    value = Decimal(str(price))
    return Bar(
        instrument_id="AAPL",
        symbol="AAPL",
        timeframe="1Day",
        feed="SIP",
        market_at=datetime(2026, 1, day, 15, 0, tzinfo=UTC),
        open=value,
        high=value,
        low=value,
        close=value,
        volume=Decimal("1000000"),
    )


def instrument():
    return Instrument(
        instrument_id="AAPL",
        symbol="AAPL",
        asset_class="equity",
        sector="technology",
        active=True,
        liquid=True,
    )


def config():
    return BacktestConfig(
        lookback=2,
        entry_threshold=Decimal("0.005"),
        exit_threshold=Decimal("-0.005"),
        fee=Decimal("1"),
        slippage_fraction=Decimal("0.001"),
        lot_size=Decimal("1"),
        risk_fraction=Decimal("0.01"),
        stop_distance_fraction=Decimal("0.05"),
        max_position_fraction=Decimal("0.5"),
        initial_equity=Decimal("100000"),
    )


def test_risk_gated_sandbox_trades_through_risk_and_the_paper_broker(env):
    bars = [daily_bar(day, price) for day, price in zip((5, 6, 7, 8, 9), (100, 100, 101, 102, 103))]
    env["bars"].add_bars(bars, datetime(2026, 1, 1, tzinfo=UTC))

    report = run_risk_gated_sandbox(
        env["bars"],
        env["knowledge"],
        env["orders"],
        env["broker"],
        policy=sandbox_policy("AAPL"),
        instrument=instrument(),
        timeframe="1Day",
        feed="SIP",
        as_of=AS_OF,
        config=config(),
    )
    assert report.bars == 5
    assert report.approved == 1
    assert report.fills == 1
    assert report.final_equity > Decimal("100000")

    assert len(env["orders"].all_orders()) == 1
    assert env["live_orders"].all_orders() == []
    assert env["live_orders"].open_orders() == []

    live_costs = cost_report(
        env["conn"], since=START.replace(hour=0), until=AS_OF
    )
    assert live_costs.fill_count == 0
    assert attribution_report(
        env["conn"], since=START.replace(hour=0), until=AS_OF
    ) == []

    sandbox_fills = env["conn"].execute(
        "SELECT origin, fee, slippage FROM fills"
    ).fetchall()
    assert len(sandbox_fills) == 1
    assert sandbox_fills[0][0] == "sandbox"
    assert sandbox_fills[0][1] == Decimal("1")
    assert sandbox_fills[0][2] > 0

    notes = env["knowledge"].notes()
    assert len(notes) == 1
    assert notes[0]["label"] == "estimate"
    assert notes[0]["topic"] == "sandbox-risk: AAPL 1Day"
    assert "final_equity" in notes[0]["body"]


def test_risk_gated_sandbox_requires_an_isolated_origin(env):
    with pytest.raises(ValueError, match="origin='sandbox'"):
        run_risk_gated_sandbox(
            env["bars"],
            env["knowledge"],
            env["live_orders"],
            env["broker"],
            policy=sandbox_policy("AAPL"),
            instrument=instrument(),
            timeframe="1Day",
            feed="SIP",
            as_of=AS_OF,
            config=config(),
        )
