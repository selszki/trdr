import os
from datetime import date, datetime, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.contracts import Observation
from trdr.migrations import apply_migrations
from trdr.store import ObservationStore
from trdr.sources.sec import normalize_companyfacts


UTC = timezone.utc


@pytest.fixture
def store():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        conn.execute("DELETE FROM observations")
        conn.execute("DELETE FROM source_snapshots")
        conn.commit()
        yield ObservationStore(conn)


def make_observation(value, available_at, source_id, payload_hash):
    return Observation(
        metric="Revenue",
        value=Decimal(value),
        unit="USD",
        period_end=date(2024, 9, 30),
        published_at=None,
        available_at=available_at,
        source_url="https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json",
        label="fact",
        provider="SEC",
        source_id=source_id,
        payload_hash=payload_hash,
        metadata={"filed_date": available_at.date().isoformat()},
    )


def test_as_of_returns_version_known_then_and_excludes_later_revision(store):
    first = store.add_snapshot("SEC", "filing-1", "https://data.sec.gov/example", {"value": 100}, datetime(2024, 11, 2, tzinfo=UTC))
    revised = store.add_snapshot("SEC", "filing-2", "https://data.sec.gov/example", {"value": 120}, datetime(2024, 12, 2, tzinfo=UTC))
    store.add_observation("SEC:0000000001", make_observation("100", datetime(2024, 11, 2, tzinfo=UTC), "filing-1", first.payload_hash), first.id, datetime(2024, 11, 2, tzinfo=UTC))
    store.add_observation("SEC:0000000001", make_observation("120", datetime(2024, 12, 2, tzinfo=UTC), "filing-2", revised.payload_hash), revised.id, datetime(2024, 12, 2, tzinfo=UTC))

    old = store.as_of("SEC:0000000001", datetime(2024, 11, 15, tzinfo=UTC))
    new = store.as_of("SEC:0000000001", datetime(2024, 12, 15, tzinfo=UTC))
    assert [x.value for x in old] == [Decimal("100")]
    assert [x.value for x in new] == [Decimal("120")]


def test_as_of_excludes_source_ingested_after_requested_time(store):
    snap = store.add_snapshot("SEC", "late", "https://data.sec.gov/example", {"value": 100}, datetime(2025, 1, 1, tzinfo=UTC))
    store.add_observation("SEC:0000000001", make_observation("100", datetime(2024, 11, 2, tzinfo=UTC), "late", snap.payload_hash), snap.id, datetime(2025, 1, 1, tzinfo=UTC))
    assert store.as_of("SEC:0000000001", datetime(2024, 12, 1, tzinfo=UTC)) == []
    assert [x.value for x in store.as_of("SEC:0000000001", datetime(2025, 1, 2, tzinfo=UTC))] == [Decimal("100")]


def test_snapshot_keeps_raw_payload_and_deduplicates_identical_ingest(store):
    one = store.add_snapshot("SEC", "same", "https://data.sec.gov/example", {"value": 100}, datetime(2025, 1, 1, tzinfo=UTC))
    two = store.add_snapshot("SEC", "same", "https://data.sec.gov/example", {"value": 100}, datetime(2025, 1, 2, tzinfo=UTC))
    assert one.id == two.id
    assert store.get_snapshot(one.id).payload == {"value": 100}


def test_one_provider_snapshot_supports_multiple_record_level_observations(store):
    payload = {
        "cik": 1,
        "facts": {"us-gaap": {"Revenues": {"units": {"USD": [
            {"end": "2024-03-31", "filed": "2024-05-01", "accn": "one", "val": 100},
            {"end": "2024-06-30", "filed": "2024-08-01", "accn": "two", "val": 120},
        ]}}}},
    }
    snapshot = store.add_snapshot(
        "sec", "sec:0000000001", "https://data.sec.gov/example", payload,
        datetime(2024, 8, 2, tzinfo=UTC),
    )
    rows = normalize_companyfacts(payload, taxonomy="us-gaap", tag="Revenues", unit="USD")
    for row in rows:
        store.add_observation(
            "SEC:0000000001", Observation.model_validate(row), snapshot.id,
            datetime(2024, 8, 2, tzinfo=UTC),
        )
    assert len(store.as_of("SEC:0000000001", datetime(2024, 8, 3, tzinfo=UTC))) == 2
    assert store.get_snapshot(snapshot.id).payload == payload


def test_observation_cannot_be_ingested_before_snapshot_is_retrieved(store):
    snapshot = store.add_snapshot(
        "SEC", "filing", "https://data.sec.gov/example", {"value": 100},
        datetime(2025, 1, 2, tzinfo=UTC),
    )
    observation = make_observation(
        "100", datetime(2025, 1, 1, tzinfo=UTC), "filing", snapshot.payload_hash,
    )
    with pytest.raises(ValueError, match="retrieved"):
        store.add_observation(
            "SEC:0000000001", observation, snapshot.id,
            datetime(2025, 1, 1, tzinfo=UTC),
        )


def test_observation_schema_version_is_persisted(store):
    snapshot = store.add_snapshot(
        "SEC", "filing", "https://data.sec.gov/example", {"value": 100},
        datetime(2025, 1, 1, tzinfo=UTC),
    )
    observation_id = store.add_observation(
        "SEC:0000000001",
        make_observation("100", datetime(2025, 1, 1, tzinfo=UTC), "filing", snapshot.payload_hash),
        snapshot.id,
        datetime(2025, 1, 1, tzinfo=UTC),
    )
    row = store.conn.execute(
        "SELECT schema_version FROM observations WHERE id = %s", (observation_id,)
    ).fetchone()
    assert row == (1,)
