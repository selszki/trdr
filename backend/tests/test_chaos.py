import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.broker.base import BrokerOrder
from trdr.broker.paper import PaperBroker
from trdr.clock import FixedClock
from trdr.decisions import Instrument, RiskDecision, TradeIntent, digest
from trdr.migrations import apply_migrations
from trdr.oms import (
    BrokerSubmissionError,
    InvalidTransition,
    OrderManager,
    client_order_id,
)
from trdr.reconcile import Reconciler


UTC = timezone.utc
NOW = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


@pytest.fixture
def booking():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        conn.execute("DELETE FROM fills")
        conn.execute("DELETE FROM order_events")
        conn.execute("DELETE FROM orders")
        conn.execute("DELETE FROM incidents")
        conn.execute("DELETE FROM audit_log")
        conn.execute(
            """UPDATE kill_switch_state
               SET engaged = FALSE, reason = NULL, actor = NULL, updated_at = now()
               WHERE id = 1"""
        )
        conn.commit()
        yield conn, PaperBroker(lambda symbol: Decimal("100"))


def make_intent():
    return TradeIntent(
        intent_id="i1",
        instrument=Instrument(
            instrument_id="AAPL",
            symbol="AAPL",
            asset_class="equity",
            sector="technology",
            active=True,
            liquid=True,
        ),
        sleeve="tactical",
        side="buy",
        quantity="2",
        reference_price="100",
        estimated_cost="1",
        daily_volume="1000000",
        spread_bps="5",
        market_data_available_at=NOW,
        created_at=NOW,
        expires_at=NOW + timedelta(minutes=10),
        signal_at=NOW,
        market_data_at=NOW - timedelta(minutes=15),
        feed="SIP",
        strategy_id="s1",
        strategy_version=1,
        evidence_ids=("e1",),
        holding_period_hours=24,
        mode="paper",
    )


def make_decision(intent):
    return RiskDecision(
        decision_id="d1",
        intent_id=intent.intent_id,
        approved=True,
        reasons=(),
        evaluated_at=NOW,
        valid_until=NOW + timedelta(seconds=60),
        intent_digest=digest(intent),
        portfolio_digest="a" * 64,
        policy_digest="b" * 64,
        estimated_notional=intent.notional,
        reservation_digest="c" * 64,
        projected_cash="900",
        mode="paper",
    )


class LostResponseBroker(PaperBroker):
    """Accepts the order, then loses the HTTP response."""

    def __init__(self):
        super().__init__(lambda symbol: Decimal("100"))
        self.lose_next = True

    def submit(self, request):
        order = super().submit(request)
        if self.lose_next:
            self.lose_next = False
            raise TimeoutError("response lost after acceptance")
        return order

    def get_by_client_order_id(self, client_order_id):
        broker_id = self._by_client.get(client_order_id)
        return self.get(broker_id) if broker_id else None


def test_lost_response_after_acceptance_is_recovered_by_client_order_id(booking):
    conn, _ = booking
    broker = LostResponseBroker()
    manager = OrderManager(conn, broker, FixedClock(NOW))
    intent = make_intent()
    decision = make_decision(intent)

    with pytest.raises(BrokerSubmissionError):
        manager.submit(intent, decision, actor="test")
    order = manager.by_client_order_id(client_order_id(intent, decision))
    assert order is not None and order.status == "unknown"

    report = Reconciler(manager, broker).reconcile()
    assert report.updated == 1
    assert report.drift == ()
    assert manager.get(order.order_id).status == "acknowledged"


def test_order_state_survives_a_restarted_manager(booking):
    conn, broker = booking
    manager = OrderManager(conn, broker, FixedClock(NOW))
    intent = make_intent()
    order = manager.submit(intent, make_decision(intent), actor="test")
    broker.fill(order.broker_order_id)

    restarted = OrderManager(conn, broker, FixedClock(NOW))
    Reconciler(restarted, broker).reconcile()
    assert restarted.get(order.order_id).status == "filled"


def test_partial_fill_then_cancel_is_applied_in_order(booking):
    conn, broker = booking
    manager = OrderManager(conn, broker, FixedClock(NOW))
    intent = make_intent()
    order = manager.submit(intent, make_decision(intent), actor="test")

    broker.fill(order.broker_order_id, quantity="1")
    Reconciler(manager, broker).reconcile()
    assert manager.get(order.order_id).status == "partially_filled"

    broker.cancel(order.broker_order_id)
    Reconciler(manager, broker).reconcile()
    assert manager.get(order.order_id).status == "cancelled"


def test_a_terminal_conflict_is_refused(booking):
    conn, broker = booking
    manager = OrderManager(conn, broker, FixedClock(NOW))
    intent = make_intent()
    order = manager.submit(intent, make_decision(intent), actor="test")
    broker.fill(order.broker_order_id)
    Reconciler(manager, broker).reconcile()
    assert manager.get(order.order_id).status == "filled"

    conflicting = BrokerOrder(
        broker_order_id=order.broker_order_id,
        client_order_id=order.client_order_id,
        status="cancelled",
        quantity=order.quantity,
        filled_quantity=order.quantity,
        average_price=Decimal("100"),
    )
    with pytest.raises(InvalidTransition):
        manager.apply(conflicting, actor="test")
