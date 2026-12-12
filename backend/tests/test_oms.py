import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.broker.paper import PaperBroker
from trdr.clock import FixedClock
from trdr.decisions import (
    Instrument,
    PortfolioSnapshot,
    RiskDecision,
    TradeIntent,
    digest,
)
from trdr.migrations import apply_migrations
from trdr.oms import (
    BrokerSubmissionError,
    InvalidTransition,
    KillSwitchEngaged,
    OmsError,
    OrderManager,
    client_order_id,
)
from trdr.sandbox import sandbox_policy


UTC = timezone.utc
NOW = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


@pytest.fixture
def oms():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        conn.execute("DELETE FROM fills")
        conn.execute("DELETE FROM order_events")
        conn.execute("DELETE FROM orders")
        conn.execute("DELETE FROM audit_log")
        conn.execute(
            """UPDATE kill_switch_state
               SET engaged = FALSE, reason = NULL, actor = NULL, updated_at = now()
               WHERE id = 1"""
        )
        conn.commit()
        broker = PaperBroker(lambda symbol: Decimal("100"))
        yield OrderManager(conn, broker, FixedClock(NOW)), broker


def make_intent(**overrides):
    values = dict(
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
    values.update(overrides)
    return TradeIntent(**values)


def make_decision(intent, **overrides):
    values = dict(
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
        mode=intent.mode,
    )
    values.update(overrides)
    return RiskDecision(**values)


def event_types(conn, order_id):
    return [
        row[0]
        for row in conn.execute(
            "SELECT event_type FROM order_events WHERE order_id = %s ORDER BY id",
            (order_id,),
        ).fetchall()
    ]


def test_submit_records_proposed_and_broker_status_and_is_idempotent(oms):
    manager, broker = oms
    intent = make_intent()
    decision = make_decision(intent)
    order = manager.submit(intent, decision, actor="test")
    assert order.status == "acknowledged"
    assert order.broker_order_id is not None
    assert order.client_order_id == client_order_id(intent, decision)
    assert event_types(manager.conn, order.order_id) == ["proposed", "acknowledged"]

    again = manager.submit(intent, decision, actor="test")
    assert again.order_id == order.order_id
    count = manager.conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    assert count == 1


@pytest.mark.parametrize(
    "change,match",
    [
        ({"approved": False}, "not an approval"),
        ({"reasons": ("market_closed",)}, "not an approval"),
        ({"valid_until": NOW}, "expired"),
        ({"intent_id": "other"}, "does not belong"),
        ({"intent_digest": "0" * 64}, "changed since approval"),
        ({"mode": "replay"}, "mode must match"),
    ],
)
def test_submit_refuses_an_invalid_approval(oms, change, match):
    manager, _ = oms
    intent = make_intent()
    decision = make_decision(intent, **change)
    with pytest.raises(OmsError, match=match):
        manager.submit(intent, decision, actor="test")


def test_submit_refuses_replay_mode_and_ineligible_instruments(oms):
    manager, _ = oms
    replay = make_intent(mode="replay")
    with pytest.raises(OmsError, match="paper, live or sim"):
        manager.submit(replay, make_decision(replay, mode="replay"), actor="test")

    ineligible = make_intent(instrument=make_intent().instrument.model_copy(update={"liquid": False}))
    with pytest.raises(OmsError, match="not eligible"):
        manager.submit(ineligible, make_decision(ineligible), actor="test")


def test_fill_is_applied_with_fill_row_and_event(oms):
    manager, broker = oms
    intent = make_intent()
    order = manager.submit(intent, make_decision(intent), actor="test")
    broker.fill(order.broker_order_id, fee="1", slippage="0.5")

    applied = manager.apply(broker.get(order.broker_order_id), actor="test")
    assert applied.status == "filled"
    assert applied.filled_quantity == Decimal("2")
    assert applied.average_price == Decimal("100")
    fills = manager.conn.execute(
        "SELECT quantity, price, fee, slippage FROM fills WHERE order_id = %s",
        (order.order_id,),
    ).fetchall()
    assert fills == [(Decimal("2"), Decimal("100"), Decimal("1"), Decimal("0.5"))]
    assert event_types(manager.conn, order.order_id) == [
        "proposed",
        "acknowledged",
        "filled",
    ]


def test_cancel_and_terminal_transition_guard(oms):
    manager, broker = oms
    intent = make_intent()
    order = manager.submit(intent, make_decision(intent), actor="test")
    cancelled = manager.cancel(order.order_id, actor="test")
    assert cancelled.status == "cancelled"
    with pytest.raises(InvalidTransition):
        manager.cancel(order.order_id, actor="test")


def test_kill_switch_blocks_submission_until_released(oms):
    manager, _ = oms
    intent = make_intent()
    decision = make_decision(intent)
    manager.engage_kill_switch(reason="incident", actor="owner")
    with pytest.raises(KillSwitchEngaged):
        manager.submit(intent, decision, actor="test")
    assert manager.conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0

    manager.release_kill_switch(reason="resolved", actor="owner")
    assert manager.submit(intent, decision, actor="test").status == "acknowledged"


def test_executor_origin_requires_a_matching_mode(oms):
    manager, broker = oms
    sandbox = OrderManager(manager.conn, broker, FixedClock(NOW), origin="sandbox")
    paper_intent = make_intent()
    with pytest.raises(OmsError, match="sim mode"):
        sandbox.submit(paper_intent, make_decision(paper_intent), actor="test")

    sim_intent = make_intent(mode="sim")
    with pytest.raises(OmsError, match="sandbox executor"):
        manager.submit(sim_intent, make_decision(sim_intent), actor="test")


def test_submission_reevaluates_risk_when_policy_is_supplied(oms):
    manager, _ = oms
    intent = make_intent()
    portfolio = PortfolioSnapshot(
        snapshot_id="s1",
        as_of=NOW,
        cash="1000",
        positions=(),
        day_start_equity="1000",
        peak_equity="1000",
    )
    decision = make_decision(intent, portfolio_digest=digest(portfolio))
    policy = sandbox_policy("AAPL").model_copy(
        update={"max_order_notional": Decimal("1"), "mode": "paper"}
    )
    with pytest.raises(OmsError, match="re-evaluation denied"):
        manager.submit(
            intent,
            decision,
            actor="test",
            portfolio=portfolio,
            policy=policy,
        )


def insert_order(manager, order_id, symbol, side):
    manager.conn.execute(
        """INSERT INTO orders
           (order_id, client_order_id, intent_id, risk_decision_id, instrument_id,
            symbol, side, quantity, order_type, time_in_force, status,
            filled_quantity, created_at, updated_at, sleeve, horizon, origin)
           VALUES (%s, %s, %s, 'd', %s, %s, %s, 1, 'market', 'day', 'filled',
                   1, %s, %s, 'unknown', 'position', 'live')""",
        (
            order_id,
            "c-" + order_id,
            "i-" + order_id,
            symbol,
            symbol,
            side,
            NOW,
            NOW,
        ),
    )


def test_pdt_blocks_a_fourth_day_trade_below_the_threshold(oms):
    manager, _ = oms
    for symbol in ("A", "B", "C"):
        insert_order(manager, f"{symbol}-buy", symbol, "buy")
        insert_order(manager, f"{symbol}-sell", symbol, "sell")
    insert_order(manager, "DAY4-buy", "DAY4", "buy")
    manager.conn.commit()

    instrument = Instrument(
        instrument_id="DAY4",
        symbol="DAY4",
        asset_class="equity",
        sector="technology",
    )
    intent = make_intent(side="sell", instrument=instrument, quantity="1")
    with pytest.raises(OmsError, match="PDT"):
        manager.submit(
            intent,
            make_decision(intent),
            actor="test",
            equity=Decimal("10000"),
        )


def test_stale_portfolio_digest_is_refused(oms):
    manager, _ = oms
    intent = make_intent()
    decision = make_decision(intent)
    portfolio = PortfolioSnapshot(
        snapshot_id="s1",
        as_of=NOW,
        cash="1000",
        positions=(),
        day_start_equity="1000",
        peak_equity="1000",
    )
    with pytest.raises(OmsError, match="portfolio changed"):
        manager.submit(intent, decision, actor="test", portfolio=portfolio)


def test_kill_switch_cancels_open_orders(oms):
    manager, _ = oms
    intent = make_intent()
    order = manager.submit(intent, make_decision(intent), actor="test")
    assert manager.engage_kill_switch(reason="incident", actor="owner") == 1
    assert manager.get(order.order_id).status == "cancelled"


def test_short_intent_submits_through_the_broker(oms):
    manager, _ = oms
    intent = make_intent(side="short")
    order = manager.submit(intent, make_decision(intent), actor="test")
    assert order.side == "short"
    assert order.status == "acknowledged"


def test_broker_failure_marks_the_order_unknown(oms):
    manager, _ = oms

    class FailingBroker:
        def submit(self, request):
            raise TimeoutError("no response")

        def cancel(self, broker_order_id):
            raise AssertionError

        def get(self, broker_order_id):
            raise AssertionError

        def open_orders(self):
            return []

    manager.broker = FailingBroker()
    intent = make_intent()
    decision = make_decision(intent)
    with pytest.raises(BrokerSubmissionError):
        manager.submit(intent, decision, actor="test")
    order = manager.by_client_order_id(client_order_id(intent, decision))
    assert order is not None and order.status == "unknown"
