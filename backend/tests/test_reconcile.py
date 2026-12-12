import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.alerts import Alerter, RecordingSink
from trdr.broker.base import BrokerOrder
from trdr.broker.paper import PaperBroker
from trdr.clock import FixedClock
from trdr.decisions import Instrument, RiskDecision, TradeIntent, digest
from trdr.migrations import apply_migrations
from trdr.oms import OrderManager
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
        broker = PaperBroker(lambda symbol: Decimal("100"))
        yield OrderManager(conn, broker, FixedClock(NOW)), broker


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


def submitted_order(manager):
    intent = make_intent()
    return manager.submit(intent, make_decision(intent), actor="test")


class MissingBroker:
    def get(self, broker_order_id):
        raise KeyError(broker_order_id)

    def open_orders(self):
        return []

    def submit(self, request):
        raise AssertionError

    def cancel(self, broker_order_id):
        raise AssertionError


class UnavailableBroker(MissingBroker):
    def get(self, broker_order_id):
        raise RuntimeError("broker down")

    def open_orders(self):
        raise RuntimeError("broker down")


class ExtraOrderBroker:
    def __init__(self, order):
        self.order = order

    def get(self, broker_order_id):
        return BrokerOrder(
            broker_order_id=broker_order_id,
            client_order_id=self.order.client_order_id,
            status="acknowledged",
            quantity=self.order.quantity,
        )

    def open_orders(self):
        return [
            self.get(self.order.broker_order_id),
            BrokerOrder(
                broker_order_id="ghost-1",
                client_order_id="ghost-client",
                status="acknowledged",
                quantity=Decimal("1"),
            ),
        ]

    def submit(self, request):
        raise AssertionError

    def cancel(self, broker_order_id):
        raise AssertionError


def test_clean_reconciliation_reports_no_drift(booking):
    manager, broker = booking
    order = submitted_order(manager)
    report = Reconciler(manager, broker).reconcile()
    assert report.checked == 1
    assert report.updated == 0
    assert report.drift == ()
    assert report.incident_id is None
    assert report.paused is False
    assert manager.get(order.order_id).status == "acknowledged"


def test_reconciliation_applies_a_fill(booking):
    manager, broker = booking
    order = submitted_order(manager)
    broker.fill(order.broker_order_id)
    report = Reconciler(manager, broker).reconcile()
    assert report.updated == 1
    assert report.drift == ()
    assert manager.get(order.order_id).status == "filled"


def test_missing_broker_order_becomes_unknown(booking):
    manager, _ = booking
    order = submitted_order(manager)
    report = Reconciler(manager, MissingBroker()).reconcile()
    assert report.updated == 1
    assert manager.get(order.order_id).status == "unknown"


def test_unexplained_broker_order_opens_an_incident_and_pauses(booking):
    manager, _ = booking
    order = submitted_order(manager)
    report = Reconciler(manager, ExtraOrderBroker(order)).reconcile()
    assert any("ghost-1" in item for item in report.drift)
    assert report.incident_id is not None
    assert report.paused is True
    assert manager.kill_switch_engaged() is True
    incidents = manager.conn.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
    assert incidents == 1


def test_drift_can_be_recorded_without_pausing(booking):
    manager, _ = booking
    order = submitted_order(manager)
    report = Reconciler(manager, ExtraOrderBroker(order)).reconcile(
        pause_on_drift=False
    )
    assert report.incident_id is not None
    assert report.paused is False
    assert manager.kill_switch_engaged() is False


def test_unavailable_broker_is_reported_as_drift(booking):
    manager, _ = booking
    submitted_order(manager)
    report = Reconciler(manager, UnavailableBroker()).reconcile()
    assert "broker unavailable" in " ".join(report.drift)
    assert "open-order lookup unavailable" in " ".join(report.drift)
    assert report.paused is True


def test_drift_sends_one_deduplicated_alert(booking):
    manager, _ = booking
    order = submitted_order(manager)
    sink = RecordingSink()
    alerter = Alerter(sink, FixedClock(NOW))
    report = Reconciler(
        manager, ExtraOrderBroker(order), alerter=alerter
    ).reconcile(pause_on_drift=False)
    assert report.incident_id is not None
    assert len(sink.alerts) == 1
    assert sink.alerts[0].kind == "reconciliation_drift"
    assert sink.alerts[0].severity == "critical"
