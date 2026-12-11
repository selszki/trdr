import os
from datetime import datetime, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.migrations import apply_migrations
from trdr.sources._common import payload_hash
from trdr.sources.openbb import OpenBBAdapter, openbb_available
from trdr.store import ObservationStore


UTC = timezone.utc
RETRIEVED = datetime(2025, 1, 2, tzinfo=UTC)
INGESTED = datetime(2025, 1, 2, tzinfo=UTC)


def adapter():
    return OpenBBAdapter(
        provider="fmp", source_url="https://financialmodelingprep.com/"
    )


def test_openbb_availability_is_a_boolean():
    assert isinstance(openbb_available(), bool)


def test_rows_normalize_with_provider_lineage_and_conservative_availability():
    payload, rows = adapter().normalize(
        [{"date": "2024-12-31", "value": "100.5"}],
        instrument_id="AAPL",
        metric="close",
        unit="USD",
    )
    assert payload["provider"] == "fmp"
    row = rows[0]
    assert row["value"] == "100.5"
    assert row["provider"] == "fmp"
    assert row["available_at"] == datetime(2025, 1, 1, tzinfo=UTC)
    assert row["payload_hash"] == payload_hash(payload)
    assert row["source_id"].startswith("openbb:fmp:AAPL:close:")


def test_openbb_rows_reject_bad_values_and_dates():
    with pytest.raises(ValueError, match="date and value"):
        adapter().normalize(
            [{"date": "2024-12-31"}], instrument_id="AAPL", metric="close", unit="USD"
        )
    with pytest.raises(ValueError, match="ISO date"):
        adapter().normalize(
            [{"date": "31/12/2024", "value": "1"}],
            instrument_id="AAPL",
            metric="close",
            unit="USD",
        )
    with pytest.raises(ValueError, match="finite"):
        adapter().normalize(
            [{"date": "2024-12-31", "value": "NaN"}],
            instrument_id="AAPL",
            metric="close",
            unit="USD",
        )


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


def test_ingest_stores_openbb_observations(store):
    processed = adapter().ingest(
        store,
        [{"date": "2024-12-31", "value": "100.5"}],
        instrument_id="AAPL",
        metric="close",
        unit="USD",
        retrieved_at=RETRIEVED,
        ingested_at=INGESTED,
    )
    assert processed == 1
    rows = store.as_of("AAPL", datetime(2025, 1, 2, tzinfo=UTC))
    assert len(rows) == 1
    assert rows[0].value == Decimal("100.5")
    assert rows[0].provider == "fmp"
