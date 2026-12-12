from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from trdr.clock import FixedClock
from trdr.decisions import Instrument, PortfolioSnapshot
from trdr.handlers import (
    make_control_handlers,
    make_decision_handlers,
    make_market_data_handlers,
    make_operations_handlers,
)
from trdr.jobs import Job
from trdr.marketdata import AlpacaDataClient
from trdr.pipeline import DecisionOutcome
from trdr.reconcile import ReconciliationReport


UTC = timezone.utc
START = datetime(2026, 1, 5, 14, 30, tzinfo=UTC)


class FakeResponse:
    def __init__(self, payload):
        self.status_code = 200
        self._payload = payload

    def json(self):
        return self._payload


class FakeClient:
    def __init__(self, payload):
        self.payload = payload

    def get(self, url, headers=None, params=None, timeout=None):
        return FakeResponse(self.payload)


class FakeStore:
    def __init__(self):
        self.calls = []

    def add_bars(self, bars, ingested_at):
        self.calls.append((list(bars), ingested_at))
        return len(bars)


def make_job(**payload):
    return Job(
        id=1,
        run_id="r" * 32,
        job_type="ingest-bars",
        input_hash="0" * 64,
        payload=payload,
        status="running",
        priority=0,
        attempts=1,
        max_attempts=3,
        worker_id="worker-1",
        lease_expires_at=None,
        run_after=START,
        created_at=START,
        started_at=START,
        finished_at=None,
        result=None,
        error=None,
        idempotency_key=None,
    )


def bar_payload():
    return {
        "bars": {
            "AAPL": [
                {
                    "t": "2026-01-05T14:30:00Z",
                    "o": "100.00",
                    "h": "101.00",
                    "l": "99.50",
                    "c": "100.50",
                    "v": "1200",
                }
            ]
        }
    }


def test_ingest_bars_handler_returns_inserted_count():
    store = FakeStore()
    handlers = make_market_data_handlers(
        AlpacaDataClient("key", "secret", client=FakeClient(bar_payload())),
        store,
        FixedClock(START),
    )
    job = make_job(
        instrument_id="AAPL",
        symbol="AAPL",
        timeframe="1Min",
        feed="iex",
        start="2026-01-05T14:30:00Z",
        end="2026-01-05T21:00:00Z",
    )
    assert handlers["ingest-bars"](job) == {"inserted": 1}
    bars, ingested_at = store.calls[0]
    assert bars[0].close == Decimal("100.50")
    assert ingested_at == START


def test_ingest_bars_handler_rejects_a_missing_field():
    handlers = make_market_data_handlers(
        AlpacaDataClient("key", "secret", client=FakeClient(bar_payload())),
        FakeStore(),
        FixedClock(START),
    )
    job = make_job(instrument_id="AAPL", symbol="AAPL", timeframe="1Min", feed="iex")
    with pytest.raises(ValueError, match="missing"):
        handlers["ingest-bars"](job)


def test_ingest_bars_handler_rejects_naive_or_invalid_times():
    handlers = make_market_data_handlers(
        AlpacaDataClient("key", "secret", client=FakeClient(bar_payload())),
        FakeStore(),
        FixedClock(START),
    )
    naive = make_job(
        instrument_id="AAPL", symbol="AAPL", timeframe="1Min", feed="iex",
        start="2026-01-05T14:30:00", end="2026-01-05T21:00:00Z",
    )
    with pytest.raises(ValueError, match="timezone"):
        handlers["ingest-bars"](naive)
    broken = make_job(
        instrument_id="AAPL", symbol="AAPL", timeframe="1Min", feed="iex",
        start="not-a-time", end="2026-01-05T21:00:00Z",
    )
    with pytest.raises(ValueError, match="ISO 8601"):
        handlers["ingest-bars"](broken)


class FakeReconciler:
    def __init__(self):
        self.actor = None

    def reconcile(self, *, actor):
        self.actor = actor
        return ReconciliationReport(
            checked=1, updated=0, drift=(), incident_id=None, paused=False
        )


def test_reconcile_handler_returns_the_report():
    reconciler = FakeReconciler()
    handlers = make_operations_handlers(reconciler)
    job = replace(make_job(), job_type="reconcile")
    assert handlers["reconcile"](job) == {
        "checked": 1,
        "updated": 0,
        "drift": [],
        "paused": False,
        "incident_id": None,
    }
    assert reconciler.actor == f"worker:{job.run_id}"


class FakeControlOms:
    def __init__(self):
        self.calls = []

    def engage_kill_switch(self, *, reason, actor):
        self.calls.append(("engage", reason, actor))
        return 2

    def release_kill_switch(self, *, reason, actor):
        self.calls.append(("release", reason, actor))


def test_kill_switch_handler_engages_and_releases():
    oms = FakeControlOms()
    handlers = make_control_handlers(oms)
    job = replace(
        make_job(action="engage", reason="incident"), job_type="kill-switch"
    )
    assert handlers["kill-switch"](job) == {"engaged": True, "cancelled": 2}

    release = replace(
        job, payload={"action": "release", "reason": "resolved"}
    )
    assert handlers["kill-switch"](release) == {"engaged": False, "cancelled": 0}
    assert [call[0] for call in oms.calls] == ["engage", "release"]

    with pytest.raises(ValueError, match="engage or release"):
        handlers["kill-switch"](
            replace(job, payload={"action": "unknown", "reason": "x"})
        )


class FakePipeline:
    def __init__(self):
        self.calls = []

    def decide(self, proposal, plan, portfolio, *, actor):
        self.calls.append((proposal, plan, portfolio, actor))
        return DecisionOutcome(
            proposal_id=proposal.proposal_id,
            verified=True,
            approved=True,
            reasons=(),
            intent_id="i1",
            order_id="o1",
            order_status="acknowledged",
        )


def test_proposal_decide_handler_parses_and_dispatches():
    pipeline = FakePipeline()
    handlers = make_decision_handlers(pipeline)
    instrument = Instrument(
        instrument_id="AAPL",
        symbol="AAPL",
        asset_class="equity",
        sector="technology",
        active=True,
        liquid=True,
    )
    portfolio = PortfolioSnapshot(
        snapshot_id="s1",
        as_of=START,
        cash="100000",
        positions=(),
        day_start_equity="100000",
        peak_equity="100000",
    )
    proposal = {
        "proposal_id": "p1",
        "instrument_id": "AAPL",
        "thesis": "Revenue growth and expanding margins support a long thesis.",
        "opposing_case": "Demand could slow and margins could compress next year.",
        "invalidation": "Exit if revenue growth falls below five percent.",
        "alternatives": ["hold cash"],
        "claims": [{"text": "Revenue is 100", "evidence_id": "src1", "value": "100"}],
        "statistical_support": True,
        "confidence": "0.8",
    }
    plan = {
        "as_of": START.isoformat(),
        "market_data_at": (START - timedelta(minutes=15)).isoformat(),
        "reference_price": "100",
        "equity": "100000",
        "daily_volume": "1000000",
        "spread_bps": "5",
        "risk_fraction": "0.01",
        "stop_distance_fraction": "0.05",
        "max_position_fraction": "0.5",
    }
    job = replace(
        make_job(
            proposal=proposal,
            instrument=instrument.model_dump(mode="json"),
            plan=plan,
            portfolio=portfolio.model_dump(mode="json"),
        ),
        job_type="proposal-decide",
    )
    assert handlers["proposal-decide"](job) == {
        "proposal_id": "p1",
        "verified": True,
        "approved": True,
        "reasons": [],
        "intent_id": "i1",
        "order_id": "o1",
        "order_status": "acknowledged",
    }
    assert pipeline.calls[0][0].proposal_id == "p1"
    assert pipeline.calls[0][1].reference_price == Decimal("100")
    assert pipeline.calls[0][3] == f"worker:{job.run_id}"
