import os
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from trdr.clock import FixedClock
from trdr.lease import ExecutorLease, LeaseError
from trdr.migrations import apply_migrations


UTC = timezone.utc
NOW = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


@pytest.fixture
def conn():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as connection:
        apply_migrations(connection)
        connection.execute(
            """UPDATE executor_lease
               SET holder = NULL, expires_at = NULL, updated_at = now()
               WHERE id = 1"""
        )
        connection.commit()
        yield connection


def test_only_one_executor_holds_the_lease(conn):
    clock = FixedClock(NOW)
    first = ExecutorLease(conn, holder="first", ttl_seconds=60, clock=clock)
    first.acquire()

    second = ExecutorLease(conn, holder="second", ttl_seconds=60, clock=clock)
    with pytest.raises(LeaseError, match="held by another"):
        second.acquire()

    clock.advance(timedelta(seconds=61))
    second.acquire()
    with pytest.raises(LeaseError, match="lost"):
        first.renew()

    second.release()
    third = ExecutorLease(conn, holder="third", ttl_seconds=60, clock=clock)
    third.acquire()
    third.release()


def test_same_holder_can_reacquire(conn):
    clock = FixedClock(NOW)
    first = ExecutorLease(conn, holder="owner", ttl_seconds=60, clock=clock)
    first.acquire()
    first.acquire()
    first.renew()
    first.release()


def test_lease_inputs_are_validated(conn):
    with pytest.raises(ValueError, match="holder"):
        ExecutorLease(conn, holder="")
    with pytest.raises(ValueError, match="ttl_seconds"):
        ExecutorLease(conn, holder="x", ttl_seconds=0)
