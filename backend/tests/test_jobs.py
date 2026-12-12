import os
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from trdr.clock import FixedClock
from trdr.jobs import (
    FAILED,
    PENDING,
    RUNNING,
    SUCCEEDED,
    JobQueue,
    LeaseLostError,
)
from trdr.migrations import apply_migrations


UTC = timezone.utc
START = datetime(2026, 1, 5, 14, 0, tzinfo=UTC)


@pytest.fixture
def queue():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        conn.execute("DELETE FROM jobs")
        conn.execute("DELETE FROM audit_log")
        conn.commit()
        yield JobQueue(conn, FixedClock(START))


def test_claim_leases_a_pending_job_exactly_once(queue):
    job_id = queue.enqueue("ingest-prices", {"symbol": "AAPL"})
    claimed = queue.claim("worker-1", lease_seconds=60)
    assert claimed is not None
    assert claimed.id == job_id
    assert claimed.status == RUNNING
    assert claimed.worker_id == "worker-1"
    assert claimed.attempts == 1
    assert claimed.payload == {"symbol": "AAPL"}
    assert claimed.run_id and len(claimed.run_id) == 32
    assert len(claimed.input_hash) == 64
    assert claimed.lease_expires_at == START + timedelta(seconds=60)

    assert queue.claim("worker-2", lease_seconds=60) is None


def test_completed_job_is_not_claimable_and_is_audited(queue):
    job_id = queue.enqueue("ingest-macro")
    claimed = queue.claim("worker-1")
    assert claimed is not None
    queue.complete(job_id, "worker-1", {"rows": 12})
    job = queue.get(job_id)
    assert job.status == SUCCEEDED
    assert job.result == {"rows": 12}
    assert queue.claim("worker-2") is None
    actions = [
        row[0]
        for row in queue.conn.execute("SELECT action FROM audit_log ORDER BY id").fetchall()
    ]
    assert "job.enqueued" in actions
    assert "job.succeeded" in actions


def test_complete_with_a_lost_lease_raises(queue):
    job_id = queue.enqueue("ingest-macro")
    assert queue.claim("worker-1") is not None
    with pytest.raises(LeaseLostError):
        queue.complete(job_id, "worker-2")
    assert queue.get(job_id).status == RUNNING


def test_complete_after_lease_expiry_raises(queue):
    job_id = queue.enqueue("ingest-macro")
    assert queue.claim("worker-1", lease_seconds=60) is not None
    queue.clock.advance(timedelta(seconds=61))
    with pytest.raises(LeaseLostError):
        queue.complete(job_id, "worker-1")


def test_heartbeat_extends_the_lease(queue):
    job_id = queue.enqueue("ingest-filings")
    assert queue.claim("worker-1", lease_seconds=60) is not None
    queue.clock.advance(timedelta(seconds=50))
    queue.heartbeat(job_id, "worker-1", lease_seconds=60)
    queue.clock.advance(timedelta(seconds=50))
    queue.complete(job_id, "worker-1")
    assert queue.get(job_id).status == SUCCEEDED


def test_heartbeat_after_lease_expiry_raises(queue):
    job_id = queue.enqueue("ingest-filings")
    assert queue.claim("worker-1", lease_seconds=60) is not None
    queue.clock.advance(timedelta(seconds=61))
    with pytest.raises(LeaseLostError):
        queue.heartbeat(job_id, "worker-1")


def test_idempotency_key_returns_the_original_job(queue):
    first = queue.enqueue("reconcile", idempotency_key="reconcile:2026-01-05T14:00Z")
    second = queue.enqueue("reconcile", idempotency_key="reconcile:2026-01-05T14:00Z")
    assert first == second
    assert queue.claim("worker-1") is not None
    assert queue.claim("worker-2") is None


def test_idempotency_key_rejects_a_different_payload(queue):
    queue.enqueue("reconcile", {"scope": "macro"}, idempotency_key="tick")
    with pytest.raises(ValueError, match="different payload"):
        queue.enqueue("reconcile", {"scope": "crypto"}, idempotency_key="tick")


def test_failed_job_can_be_rerun_under_the_same_key(queue):
    key = "ingest-macro:2026-01-05T14:00Z"
    job_id = queue.enqueue("ingest-macro", idempotency_key=key, max_attempts=1)
    claimed = queue.claim("worker-1")
    assert claimed is not None
    original_run_id = claimed.run_id
    assert queue.fail(job_id, "worker-1", "boom", retry_delay_seconds=0) == FAILED

    again = queue.enqueue("ingest-macro", idempotency_key=key, max_attempts=1)
    job = queue.get(again)
    assert again == job_id
    assert job.status == PENDING
    assert job.attempts == 0
    assert job.run_id != original_run_id
    assert job.error is None


def test_priority_then_run_after_ordering(queue):
    late = queue.enqueue("a", run_after=START + timedelta(hours=1))
    now = queue.enqueue("b")
    high = queue.enqueue("c", priority=10)
    assert queue.claim("worker-1").id == high
    assert queue.claim("worker-2").id == now
    assert queue.claim("worker-3") is None
    queue.clock.advance(timedelta(hours=1))
    assert queue.claim("worker-4").id == late


def test_job_type_filter_skips_other_work(queue):
    queue.enqueue("ingest-macro")
    wanted = queue.enqueue("sandbox-tick")
    claimed = queue.claim("worker-1", job_types=["sandbox-tick"])
    assert claimed is not None and claimed.id == wanted


def test_failure_requeues_with_backoff_then_fails(queue):
    job_id = queue.enqueue("flaky", max_attempts=2)
    claimed = queue.claim("worker-1")
    assert claimed is not None and claimed.id == job_id
    assert queue.fail(job_id, "worker-1", "boom", retry_delay_seconds=0) == PENDING

    retried = queue.claim("worker-1")
    assert retried is not None and retried.attempts == 2
    assert queue.fail(job_id, "worker-1", "boom again", retry_delay_seconds=0) == FAILED
    assert queue.get(job_id).status == FAILED
    assert queue.claim("worker-1") is None


def test_expired_lease_is_reaped_back_to_pending(queue):
    job_id = queue.enqueue("reconcile")
    assert queue.claim("worker-1", lease_seconds=60) is not None
    queue.clock.advance(timedelta(seconds=61))
    assert queue.reap_expired() == 1
    job = queue.get(job_id)
    assert job.status == PENDING
    assert job.worker_id is None
    reclaimed = queue.claim("worker-2")
    assert reclaimed is not None
    assert reclaimed.id == job_id
    assert reclaimed.attempts == 2


def test_reaper_fails_a_job_that_exhausted_its_attempts(queue):
    job_id = queue.enqueue("reconcile", max_attempts=1)
    assert queue.claim("worker-1", lease_seconds=60) is not None
    queue.clock.advance(timedelta(seconds=61))
    assert queue.reap_expired() == 1
    assert queue.get(job_id).status == FAILED
    assert queue.reap_expired() == 0


def test_claim_rejects_invalid_arguments(queue):
    with pytest.raises(ValueError, match="lease_seconds"):
        queue.claim("worker-1", lease_seconds=0)
    with pytest.raises(ValueError, match="job_type"):
        queue.enqueue("")
    with pytest.raises(ValueError, match="max_attempts"):
        queue.enqueue("x", max_attempts=0)
