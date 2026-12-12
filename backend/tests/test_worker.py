import os
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from trdr.clock import FixedClock
from trdr.jobs import FAILED, PENDING, RUNNING, SUCCEEDED, JobQueue
from trdr.migrations import apply_migrations
from trdr.worker import Worker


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


def test_handler_result_completes_the_job(queue):
    job_id = queue.enqueue("noop")
    seen = []
    worker = Worker(
        queue,
        {"noop": lambda job: seen.append(job.id) or {"ok": True}},
        worker_id="worker-1",
    )
    assert worker.run_once() is True
    job = queue.get(job_id)
    assert job.status == SUCCEEDED
    assert job.result == {"ok": True}
    assert seen == [job_id]


def test_handler_failure_requeues_with_backoff_then_fails(queue):
    job_id = queue.enqueue("boom", max_attempts=2)

    def boom(job):
        raise RuntimeError("nope")

    worker = Worker(queue, {"boom": boom}, worker_id="worker-1")
    assert worker.run_once() is True
    job = queue.get(job_id)
    assert job.status == PENDING
    assert job.attempts == 1
    assert "RuntimeError: nope" in job.error

    queue.clock.advance(timedelta(seconds=3))
    assert worker.run_once() is True
    assert queue.get(job_id).status == FAILED


def test_unknown_job_type_fails_closed(queue):
    job_id = queue.enqueue("mystery", max_attempts=1)
    worker = Worker(queue, {}, worker_id="worker-1")
    assert worker.run_once() is True
    job = queue.get(job_id)
    assert job.status == FAILED
    assert "no handler" in job.error


def test_run_forever_stops_when_idle_without_sleeping(queue):
    sleeps = []
    worker = Worker(
        queue,
        {"noop": lambda job: None},
        worker_id="worker-1",
        poll_seconds=0.5,
        sleep=sleeps.append,
    )
    assert worker.run_forever(max_jobs=1, stop_when_idle=True) == 0
    assert sleeps == []

    queue.enqueue("noop")
    assert worker.run_forever(max_jobs=1, stop_when_idle=True) == 1
    assert sleeps == []


def test_lease_expiry_during_a_handler_rolls_back_completion(queue):
    job_id = queue.enqueue("slow")

    def slow(job):
        queue.clock.advance(timedelta(seconds=61))
        return {"ok": True}

    worker = Worker(queue, {"slow": slow}, worker_id="worker-1", lease_seconds=60)
    assert worker.run_once() is True
    assert queue.get(job_id).status == RUNNING
    assert queue.reap_expired() == 1
    assert queue.get(job_id).status == PENDING
