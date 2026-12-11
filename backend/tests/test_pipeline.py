import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.broker.paper import PaperBroker
from trdr.clock import FixedClock
from trdr.contracts import Observation
from trdr.decisions import Instrument, PortfolioSnapshot
from trdr.instruments import InstrumentRegistry
from trdr.migrations import apply_migrations
from trdr.oms import OrderManager
from trdr.pipeline import DecisionPipeline
from trdr.planner import EntryPlan
from trdr.sandbox import sandbox_policy
from trdr.store import ObservationStore
from trdr.verify import Claim, Proposal


UTC = timezone.utc
RETRIEVED = datetime(2026, 1, 5, 13, 0, tzinfo=UTC)
AVAILABLE = datetime(2026, 1, 5, 14, 0, tzinfo=UTC)
AS_OF = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


def instrument():
    return Instrument(
        instrument_id="AAPL",
        symbol="AAPL",
        asset_class="equity",
        sector="technology",
        active=True,
        liquid=True,
    )


@pytest.fixture
def env():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        conn.execute("DELETE FROM observations")
        conn.execute("DELETE FROM source_snapshots")
        conn.execute("DELETE FROM positions")
        conn.execute("DELETE FROM portfolio_snapshots")
        conn.execute("DELETE FROM risk_decisions")
        conn.execute("DELETE FROM trade_intents")
        conn.execute("DELETE FROM fills")
        conn.execute("DELETE FROM order_events")
        conn.execute("DELETE FROM orders")
        conn.execute("DELETE FROM incidents")
        conn.execute("DELETE FROM instrument_aliases")
        conn.execute("DELETE FROM instruments")
        conn.execute("DELETE FROM audit_log")
        conn.execute(
            """INSERT INTO instruments
               (instrument_id, symbol, asset_class, sector, active, liquid)
               VALUES ('AAPL', 'AAPL', 'equity', 'technology', TRUE, TRUE)"""
        )
        store = ObservationStore(conn)
        snapshot = store.add_snapshot(
            "SEC", "src1", "https://example.test/src", {"value": 100}, RETRIEVED
        )
        store.add_observation(
            "AAPL",
            Observation(
                metric="Revenue",
                value="100",
                unit="USD",
                period_end=date(2024, 12, 31),
                published_at=None,
                available_at=AVAILABLE,
                source_url="https://example.test/src",
                label="fact",
                provider="SEC",
                source_id="src1",
                payload_hash=snapshot.payload_hash,
                metadata={},
            ),
            snapshot.id,
            AVAILABLE,
        )
        conn.commit()
        broker = PaperBroker(lambda symbol: Decimal("100"))
        orders = OrderManager(conn, broker, FixedClock(AS_OF), origin="live")
        policy = sandbox_policy("AAPL").model_copy(
            update={"mode": "paper", "policy_id": "paper-test"}
        )
        yield {
            "conn": conn,
            "store": store,
            "registry": InstrumentRegistry(conn, FixedClock(AS_OF)),
            "orders": orders,
            "broker": broker,
            "policy": policy,
        }


def proposal(**overrides):
    values = dict(
        proposal_id="p1",
        instrument_id="AAPL",
        thesis="Revenue growth and expanding margins support a long thesis.",
        opposing_case="Demand could slow and margins could compress next year.",
        invalidation="Exit if revenue growth falls below five percent.",
        alternatives=("hold cash",),
        claims=(Claim("Revenue is 100", "src1", Decimal("100"), Decimal("0")),),
        statistical_support=True,
        confidence=Decimal("0.8"),
    )
    values.update(overrides)
    return Proposal(**values)


def plan():
    return EntryPlan(
        instrument=instrument(),
        as_of=AS_OF,
        market_data_at=AS_OF - timedelta(minutes=15),
        reference_price=Decimal("100"),
        equity=Decimal("100000"),
        daily_volume=Decimal("1000000"),
        spread_bps=Decimal("5"),
        risk_fraction=Decimal("0.01"),
        stop_distance_fraction=Decimal("0.05"),
        max_position_fraction=Decimal("0.5"),
        mode="paper",
        horizon="swing",
    )


def portfolio():
    return PortfolioSnapshot(
        snapshot_id="s1",
        as_of=AS_OF,
        cash="100000",
        positions=(),
        day_start_equity="100000",
        peak_equity="100000",
    )


def pipeline(env):
    return DecisionPipeline(
        env["store"],
        env["registry"],
        env["orders"],
        env["policy"],
        FixedClock(AS_OF),
    )


def test_pipeline_grounds_verifies_sizes_risks_and_submits(env):
    outcome = pipeline(env).decide(proposal(), plan(), portfolio(), actor="test")
    assert outcome.verified is True
    assert outcome.approved is True
    assert outcome.order_id is not None
    assert outcome.order_status == "acknowledged"

    orders = env["orders"].all_orders()
    assert len(orders) == 1
    assert orders[0].status == "acknowledged"

    counts = {
        table: env["conn"].execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("trade_intents", "risk_decisions", "portfolio_snapshots")
    }
    assert counts == {
        "trade_intents": 1,
        "risk_decisions": 1,
        "portfolio_snapshots": 1,
    }
    decision_row = env["conn"].execute(
        "SELECT approved, mode FROM risk_decisions"
    ).fetchone()
    assert decision_row == (True, "paper")


def test_pipeline_rejects_an_ungrounded_proposal(env):
    outcome = pipeline(env).decide(
        proposal(statistical_support=False), plan(), portfolio(), actor="test"
    )
    assert outcome.verified is False
    assert outcome.approved is False
    assert env["orders"].all_orders() == []
    assert (
        env["conn"].execute("SELECT COUNT(*) FROM trade_intents").fetchone()[0]
        == 0
    )


def test_pipeline_rejects_missing_evidence(env):
    outcome = pipeline(env).decide(
        proposal(claims=(Claim("Revenue is 100", "missing", Decimal("100")),)),
        plan(),
        portfolio(),
        actor="test",
    )
    assert outcome.verified is False
    assert env["orders"].all_orders() == []
