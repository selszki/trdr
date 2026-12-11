import os
from datetime import datetime, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.attribution import attribution_report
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
                filled_quantity, created_at, updated_at, sleeve, horizon)
               VALUES
                 ('o1', 'c1', 'i1', 'd1', 'AAPL', 'AAPL', 'buy', 10,
                  'market', 'day', 'filled', 10, %s, %s, 'tactical', 'swing'),
                 ('o2', 'c2', 'i2', 'd2', 'MSFT', 'MSFT', 'short', 5,
                  'market', 'day', 'filled', 5, %s, %s, 'fundamental', 'position')""",
            (T1, T1, T2, T2),
        )
        connection.execute(
            """INSERT INTO fills
               (fill_id, order_id, instrument_id, side, quantity, price, fee,
                slippage, filled_at)
               VALUES
                 ('f1', 'o1', 'AAPL', 'buy', 10, 100, 1, 0.5, %s),
                 ('f2', 'o2', 'MSFT', 'short', 5, 200, 1, 0.5, %s)""",
            (T1, T2),
        )
        connection.commit()
        yield connection


def test_attribution_groups_fills_by_sleeve_and_horizon(conn):
    rows = attribution_report(conn, since=T1.replace(hour=14), until=T2.replace(hour=17))
    assert [(row.sleeve, row.horizon) for row in rows] == [
        ("fundamental", "position"),
        ("tactical", "swing"),
    ]
    fundamental = rows[0]
    assert fundamental.fill_count == 1
    assert fundamental.notional == Decimal("1000")
    assert fundamental.fees == Decimal("1")
    assert fundamental.slippage == Decimal("0.5")


def test_attribution_respects_the_window(conn):
    rows = attribution_report(conn, since=T1.replace(hour=14), until=T2)
    assert [(row.sleeve, row.horizon) for row in rows] == [("tactical", "swing")]


def test_attribution_validates_the_window(conn):
    with pytest.raises(ValueError, match="precede"):
        attribution_report(conn, since=T2, until=T1)
    with pytest.raises(ValueError, match="timezone-aware"):
        attribution_report(conn, since=datetime(2026, 1, 5), until=T2)
