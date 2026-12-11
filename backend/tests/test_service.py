import json
import os
from datetime import datetime, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.broker.paper import PaperBroker
from trdr.clock import FixedClock
from trdr.config import LIVE_BASE_URL, PAPER_BASE_URL, RuntimeConfig
from trdr.migrations import apply_migrations
from trdr.reconcile import ReconciliationReport
from trdr.sandbox import sandbox_policy
from trdr.service import build_runtime, serve


UTC = timezone.utc
NOW = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


@pytest.fixture
def dsn():
    value = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in value, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(value) as conn:
        apply_migrations(conn)
        conn.execute("DELETE FROM jobs")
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
    return value


def config(dsn, stage="paper"):
    return RuntimeConfig(
        stage=stage,
        database_dsn=dsn,
        alpaca_key_id="key",
        alpaca_secret_key="secret",
        alpaca_base_url=PAPER_BASE_URL if stage == "paper" else LIVE_BASE_URL,
    )


def test_tick_schedules_and_processes_reconciliation_and_is_idempotent(dsn):
    runtime = build_runtime(
        config(dsn),
        clock=FixedClock(NOW),
        broker=PaperBroker(lambda symbol: Decimal("100")),
        sleep=lambda seconds: None,
    )
    try:
        first = runtime.tick()
        assert first["scheduled"] == {"schedules": 1, "reaped": 0}
        assert first["processed"] == 1
        jobs = runtime.conn.execute(
            "SELECT job_type, status FROM jobs"
        ).fetchall()
        assert jobs == [("reconcile", "succeeded")]

        second = runtime.tick()
        assert second["processed"] == 0
        assert runtime.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
    finally:
        runtime.close()


def test_serve_runs_a_bounded_number_of_cycles(dsn):
    runtime = build_runtime(
        config(dsn),
        clock=FixedClock(NOW),
        broker=PaperBroker(lambda symbol: Decimal("100")),
        sleep=lambda seconds: None,
    )
    try:
        assert serve(runtime, max_cycles=2, interval=0, sleep=lambda seconds: None) == 2
    finally:
        runtime.close()


class FakeReconciler:
    def __init__(self, drift):
        self.drift = drift

    def reconcile(self, *, actor):
        return ReconciliationReport(
            checked=0,
            updated=0,
            drift=tuple(self.drift),
            incident_id=None,
            paused=bool(self.drift),
        )


def test_policy_file_registers_the_decision_handler(dsn, tmp_path, monkeypatch):
    policy = sandbox_policy("AAPL").model_copy(update={"mode": "paper"})
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(policy.model_dump(mode="json")))
    monkeypatch.setenv("TRDR_POLICY_FILE", str(path))

    runtime = build_runtime(
        config(dsn),
        clock=FixedClock(NOW),
        broker=PaperBroker(lambda symbol: Decimal("100")),
        sleep=lambda seconds: None,
    )
    try:
        assert "proposal-decide" in runtime.worker.handlers
    finally:
        runtime.close()


def test_runtime_holds_and_releases_the_executor_lease(dsn):
    runtime = build_runtime(
        config(dsn),
        clock=FixedClock(NOW),
        broker=PaperBroker(lambda symbol: Decimal("100")),
        sleep=lambda seconds: None,
    )
    try:
        assert runtime.lease.holder.startswith("paper-")
    finally:
        runtime.close()

    second = build_runtime(
        config(dsn),
        clock=FixedClock(NOW),
        broker=PaperBroker(lambda symbol: Decimal("100")),
        sleep=lambda seconds: None,
    )
    second.close()


def test_startup_reconciles_cleanly(dsn):
    runtime = build_runtime(
        config(dsn),
        clock=FixedClock(NOW),
        broker=PaperBroker(lambda symbol: Decimal("100")),
        sleep=lambda seconds: None,
    )
    try:
        assert runtime.startup().drift == ()
    finally:
        runtime.close()


def test_startup_fails_closed_on_unexplained_drift(dsn):
    runtime = build_runtime(
        config(dsn),
        clock=FixedClock(NOW),
        broker=PaperBroker(lambda symbol: Decimal("100")),
        sleep=lambda seconds: None,
    )
    runtime.reconciler = FakeReconciler(("ghost-1",))
    try:
        with pytest.raises(RuntimeError, match="discrepancies"):
            runtime.startup()
    finally:
        runtime.close()


def test_live_requires_an_explicit_enablement(dsn, monkeypatch):
    monkeypatch.delenv("TRDR_ENABLE_LIVE", raising=False)
    with pytest.raises(RuntimeError, match="TRDR_ENABLE_LIVE"):
        build_runtime(config(dsn, stage="live"))
