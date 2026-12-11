import os
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from trdr.clock import FixedClock
from trdr.jobs import PENDING, RUNNING, JobQueue
from trdr.migrations import apply_migrations
from trdr.scheduler import Schedule, Scheduler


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


def job_count(queue):
    return queue.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]


def test_tick_enqueues_one_job_per_interval_bucket(queue):
    scheduler = Scheduler(
        queue,
        [Schedule("ingest-bars", 3600, {"symbol": "AAPL"})],
    )
    assert scheduler.tick() == {"schedules": 1, "reaped": 0}
    assert scheduler.tick() == {"schedules": 1, "reaped": 0}
    assert job_count(queue) == 1

    queue.clock.advance(timedelta(seconds=3600))
    assert scheduler.tick() == {"schedules": 1, "reaped": 0}
    assert job_count(queue) == 2


def test_tick_reaps_expired_leases(queue):
    job_id = queue.enqueue("slow")
    assert queue.claim("worker-1", lease_seconds=60) is not None
    queue.clock.advance(timedelta(seconds=61))
    scheduler = Scheduler(queue, [])
    assert scheduler.tick() == {"schedules": 0, "reaped": 1}
    assert queue.get(job_id).status == PENDING


def test_schedules_are_validated():
    with pytest.raises(ValueError, match="job_type"):
        Schedule("", 60)
    with pytest.raises(ValueError, match="interval_seconds"):
        Schedule("x", 0)
