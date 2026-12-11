import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.broker.paper import PaperBroker
from trdr.clock import FixedClock
from trdr.costs import cost_report
from trdr.decisions import (
    Evidence,
    Instrument,
    PortfolioSnapshot,
    RiskPolicy,
)
from trdr.migrations import apply_migrations
from trdr.oms import OrderManager
from trdr.planner import EntryPlan, plan_entry
from trdr.reconcile import Reconciler
from trdr.risk import evaluate_risk
from trdr.verify import Claim, EvidenceRecord, Proposal, VerificationMesh


UTC = timezone.utc
NOW = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


@pytest.fixture
def conn():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as connection:
        apply_migrations(connection)
        connection.execute("DELETE FROM fills")
        connection.execute("DELETE FROM order_events")
        connection.execute("DELETE FROM orders")
        connection.execute("DELETE FROM incidents")
        connection.execute("DELETE FROM audit_log")
        connection.execute(
            """UPDATE kill_switch_state
               SET engaged = FALSE, reason = NULL, actor = NULL, updated_at = now()
               WHERE id = 1"""
        )
        connection.commit()
        yield connection


def proposal():
    return Proposal(
        proposal_id="p1",
        instrument_id="AAPL",
        thesis="Revenue growth and expanding margins support a long thesis.",
        opposing_case="Demand could slow and margins could compress next year.",
        invalidation="Exit if revenue growth falls below five percent.",
        alternatives=("hold cash",),
        claims=(Claim("Revenue is 100", "e1", Decimal("100"), Decimal("0.5")),),
        statistical_support=True,
        confidence=Decimal("0.8"),
    )


def report():
    mesh = VerificationMesh(
        evidence=lambda evidence_id: EvidenceRecord(
            evidence_id=evidence_id,
            value=Decimal("100"),
            available_at=NOW - timedelta(hours=1),
            source_url="https://example.test/source",
        ),
        entity=lambda instrument_id: instrument_id == "AAPL",
        decision_at=NOW,
    )
    return mesh.verify(proposal())


def instrument():
    return Instrument(
        instrument_id="AAPL",
        symbol="AAPL",
        asset_class="equity",
        sector="technology",
        active=True,
        liquid=True,
    )


def policy():
    return RiskPolicy(
        policy_id="paper-policy",
        version=1,
        fixture=False,
        mode="paper",
        allowed_instrument_ids=("AAPL",),
        max_order_notional="50000",
        max_position_fraction="0.5",
        max_asset_fraction="0.8",
        max_sector_fraction="0.8",
        max_total_exposure_fraction="0.9",
        max_spread_bps="20",
        min_daily_volume="100000",
        market_open_utc_minute=0,
        market_close_utc_minute=1440,
        market_weekdays=(0, 1, 2, 3, 4, 5, 6),
        max_daily_loss_fraction="0.1",
        max_drawdown_fraction="0.2",
        min_cash_fraction="0.1",
        max_orders_per_day=5,
        max_data_age_seconds=3600,
        max_portfolio_age_seconds=120,
        approval_ttl_seconds=60,
    )


def test_verified_proposal_flows_through_sizing_risk_oms_and_reconciliation(conn):
    verdict = report()
    assert verdict.approved, verdict.reasons

    intent = plan_entry(
        proposal(),
        verdict,
        EntryPlan(
            instrument=instrument(),
            as_of=NOW,
            market_data_at=NOW - timedelta(minutes=15),
            reference_price=Decimal("100"),
            equity=Decimal("100000"),
            daily_volume=Decimal("1000000"),
            spread_bps=Decimal("5"),
            risk_fraction=Decimal("0.01"),
            stop_distance_fraction=Decimal("0.1"),
            max_position_fraction=Decimal("0.5"),
            mode="paper",
            horizon="swing",
        ),
    )
    assert intent.quantity == Decimal("100")
    assert intent.mode == "paper"

    portfolio = PortfolioSnapshot(
        snapshot_id="s1",
        as_of=NOW,
        cash="100000",
        positions=(),
        day_start_equity="100000",
        peak_equity="100000",
    )
    evidence = Evidence(
        evidence_id="e1",
        source_url="https://example.test/source",
        source_hash="a" * 64,
        label="fact",
        claim="Revenue is 100",
        published_at=NOW - timedelta(hours=2),
        available_at=NOW - timedelta(hours=1),
        ingested_at=NOW - timedelta(hours=1),
    )
    decision = evaluate_risk(intent, portfolio, policy(), NOW, evidence=(evidence,))
    assert decision.approved, decision.reasons
    assert decision.mode == "paper"

    broker = PaperBroker(lambda symbol: Decimal("100"))
    manager = OrderManager(conn, broker, FixedClock(NOW))
    order = manager.submit(intent, decision, actor="e2e")
    assert order.status == "acknowledged"

    broker.fill(order.broker_order_id)
    reconciled = Reconciler(manager, broker).reconcile()
    assert reconciled.updated == 1
    assert reconciled.drift == ()
    assert manager.get(order.order_id).status == "filled"

    report_costs = cost_report(
        conn, since=NOW - timedelta(hours=1), until=NOW + timedelta(hours=1)
    )
    assert report_costs.fill_count == 1
    assert report_costs.notional == Decimal("10000")
    assert report_costs.by_instrument == {"AAPL": Decimal("10000")}
