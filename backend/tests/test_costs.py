import os
from datetime import datetime, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.costs import cost_report
from trdr.migrations import apply_migrations


UTC = timezone.utc
T1 = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)
T2 = datetime(2026, 1, 5, 16, 0, tzinfo=UTC)


@pytest.fixture
def conn():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as connection:
        apply_migrations(connection)
        connection.execute("DELETE FROM fills")
        connection.execute("DELETE FROM order_events")
        connection.execute("DELETE FROM orders")
        connection.execute(
            """INSERT INTO orders
               (order_id, client_order_id, intent_id, risk_decision_id, instrument_id,
                symbol, side, quantity, order_type, time_in_force, status,
                filled_quantity, created_at, updated_at)
               VALUES ('o1', 'c1', 'i1', 'd1', 'AAPL', 'AAPL', 'buy', 10,
                       'market', 'day', 'filled', 10, %s, %s)""",
            (T1, T1),
        )
        yield connection


def add_fill(conn, fill_id, quantity, price, fee, slip, at):
    conn.execute(
        """INSERT INTO fills
           (fill_id, order_id, instrument_id, side, quantity, price, fee, slippage,
            filled_at)
           VALUES (%s, 'o1', 'AAPL', 'buy', %s, %s, %s, %s, %s)""",
        (fill_id, Decimal(quantity), Decimal(price), Decimal(fee), Decimal(slip), at),
    )


def test_cost_report_aggregates_notional_fees_and_slippage(conn):
    add_fill(conn, "f1", "5", "100", "1", "0.5", T1)
    add_fill(conn, "f2", "5", "110", "1", "0.5", T2)
    report = cost_report(conn, since=T1.replace(hour=14), until=T2.replace(hour=17))
    assert report.fill_count == 2
    assert report.notional == Decimal("1050")
    assert report.fees == Decimal("2")
    assert report.slippage == Decimal("1")
    assert report.by_instrument == {"AAPL": Decimal("1050")}


def test_cost_report_respects_the_window(conn):
    add_fill(conn, "f1", "5", "100", "1", "0", T1)
    add_fill(conn, "f2", "5", "110", "1", "0", T2)
    report = cost_report(conn, since=T1.replace(hour=14), until=T2)
    assert report.fill_count == 1
    assert report.notional == Decimal("500")


def test_cost_report_validates_the_window(conn):
    with pytest.raises(ValueError, match="precede"):
        cost_report(conn, since=T2, until=T1)
    with pytest.raises(ValueError, match="timezone-aware"):
        cost_report(conn, since=datetime(2026, 1, 5), until=T2)
