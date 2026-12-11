from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from trdr.clock import FixedClock
from trdr.handlers import make_market_data_handlers, make_operations_handlers
from trdr.jobs import Job
from trdr.marketdata import AlpacaDataClient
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
