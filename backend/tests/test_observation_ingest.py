import os
from datetime import datetime, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.ingest.observations import ingest_fred, ingest_normalized_rows, ingest_sec
from trdr.migrations import apply_migrations
from trdr.sources.fred import FredSource, normalize_fred_observations
from trdr.sources.sec import SecCompanyFactsSource
from trdr.store import ObservationStore


UTC = timezone.utc
RETRIEVED = datetime(2024, 4, 11, tzinfo=UTC)
INGESTED = datetime(2024, 4, 12, tzinfo=UTC)

FRED_PAYLOAD = {
    "units": "lin",
    "observations": [
        {"realtime_start": "2024-04-10", "realtime_end": "2024-05-09", "date": "2024-03-01", "value": "3.1"},
        {"realtime_start": "2024-05-10", "realtime_end": "9999-12-31", "date": "2024-03-01", "value": "3.2"},
    ],
}

SEC_PAYLOAD = {
    "cik": 123456,
    "entityName": "Example Co",
    "facts": {
        "us-gaap": {
            "Revenues": {
                "label": "Revenues",
                "units": {
                    "USD": [
                        {
                            "start": "2024-01-01",
                            "end": "2024-03-31",
                            "val": 100,
                            "accn": "0000123456-24-000001",
                            "form": "10-Q",
                            "filed": "2024-05-01",
                        }
                    ]
                },
            }
        }
    },
}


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


def fred_source(payload=FRED_PAYLOAD):
    return FredSource(api_key="example-secret", transport=lambda url, headers, timeout: payload)


def sec_source(payload=SEC_PAYLOAD):
    return SecCompanyFactsSource(
        user_agent="trdr research test contact@example.org",
        transport=lambda url, headers, timeout: payload,
    )


def test_fred_payload_becomes_point_in_time_observations(store):
    processed = ingest_fred(
        store,
        fred_source(),
        "CPIAUCSL",
        "MACRO:CPI",
        unit="index",
        retrieved_at=RETRIEVED,
        ingested_at=INGESTED,
    )
    assert processed == 2
    early = store.as_of("MACRO:CPI", datetime(2024, 4, 20, tzinfo=UTC))
    late = store.as_of("MACRO:CPI", datetime(2025, 1, 1, tzinfo=UTC))
    assert [row.value for row in early] == [Decimal("3.1")]
    assert [row.value for row in late] == [Decimal("3.2")]
    assert late[0].provider == "fred"


def test_reingesting_identical_payload_is_idempotent(store):
    for _ in range(2):
        ingest_fred(
            store,
            fred_source(),
            "CPIAUCSL",
            "MACRO:CPI",
            unit="index",
            retrieved_at=RETRIEVED,
            ingested_at=INGESTED,
        )
    rows = store.conn.execute("SELECT COUNT(*) FROM observations").fetchone()
    assert rows[0] == 2
    snapshots = store.conn.execute("SELECT COUNT(*) FROM source_snapshots").fetchone()
    assert snapshots[0] == 1


def test_sec_payload_becomes_a_cited_observation(store):
    processed = ingest_sec(
        store,
        sec_source(),
        123456,
        "SEC:0000123456",
        taxonomy="us-gaap",
        tag="Revenues",
        unit="USD",
        retrieved_at=RETRIEVED,
        ingested_at=INGESTED,
    )
    assert processed == 1
    rows = store.as_of("SEC:0000123456", datetime(2024, 6, 3, tzinfo=UTC))
    assert len(rows) == 1
    assert rows[0].metric == "us-gaap:Revenues"
    assert rows[0].metadata["accession"] == "0000123456-24-000001"
    assert rows[0].source_url.startswith("https://data.sec.gov/")


def test_mismatched_provenance_is_rejected_before_storage(store):
    rows = normalize_fred_observations(FRED_PAYLOAD, "CPIAUCSL")
    rows[0] = dict(rows[0], payload_hash="0" * 64)
    with pytest.raises(ValueError, match="provenance"):
        ingest_normalized_rows(
            store,
            provider="fred",
            source_id="fred:CPIAUCSL",
            source_url="https://fred.stlouisfed.org/series/CPIAUCSL",
            payload=FRED_PAYLOAD,
            rows=rows,
            instrument_id="MACRO:CPI",
            retrieved_at=RETRIEVED,
            ingested_at=INGESTED,
        )
