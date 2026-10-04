import os
from datetime import date, datetime, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

from trdr.api import create_app
from trdr.contracts import Observation
from trdr.migrations import apply_migrations
from trdr.store import ObservationStore


UTC = timezone.utc


@pytest.fixture
def dsn_with_demo():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        conn.execute("DELETE FROM observations")
        conn.execute("DELETE FROM source_snapshots")
        store = ObservationStore(conn)
        company_payload = {"value": 1000000, "kind": "synthetic"}
        macro_payload = {"value": 5.0, "kind": "synthetic"}
        sample_time = datetime(2025, 1, 2, tzinfo=UTC)
        for instrument_id, metric, value, unit, payload, source_id in [
            ("DEMO:COMPANY", "Revenue", "1000000", "USD", company_payload, "demo-company"),
            ("DEMO:MACRO", "Policy Rate", "5.0", "PCT", macro_payload, "demo-macro"),
        ]:
            snap = store.add_snapshot("DEMO", source_id, f"/api/v1/sources/{source_id}", payload, sample_time)
            store.add_observation(
                instrument_id,
                Observation(
                    metric=metric, value=value, unit=unit, period_end=date(2024, 12, 31),
                    published_at=None, available_at=sample_time,
                    source_url=f"/api/v1/sources/{snap.id}", label="fact", provider="DEMO",
                    source_id=source_id, payload_hash=snap.payload_hash,
                    metadata={"synthetic": "true"},
                ),
                snap.id,
                sample_time,
            )
        conn.commit()
    return dsn


def test_overview_shows_only_observations_known_by_selected_time(dsn_with_demo):
    client = TestClient(create_app(dsn_with_demo))
    before = client.get("/api/v1/overview", params={"as_of": "2025-01-01T00:00:00Z"})
    after = client.get("/api/v1/overview", params={"as_of": "2025-01-03T00:00:00Z"})
    assert before.status_code == 200
    assert before.json()["company"]["observations"] == []
    assert after.status_code == 200
    body = after.json()
    assert body["demo"] is True
    assert body["company"]["observations"][0]["value"] == "1000000"
    assert body["macro"]["observations"][0]["value"] == "5.0"
    assert body["company"]["observations"][0]["source_url"].startswith("/api/v1/sources/")


def test_source_endpoint_reconstructs_underlying_payload(dsn_with_demo):
    client = TestClient(create_app(dsn_with_demo))
    overview = client.get("/api/v1/overview", params={"as_of": "2025-01-03T00:00:00Z"}).json()
    url = overview["company"]["observations"][0]["source_url"]
    source = client.get(url)
    assert source.status_code == 200
    assert source.json()["payload"] == {"value": 1000000, "kind": "synthetic"}
    assert source.json()["provider"] == "DEMO"


def test_overview_rejects_naive_as_of(dsn_with_demo):
    client = TestClient(create_app(dsn_with_demo))
    response = client.get("/api/v1/overview", params={"as_of": "2025-01-03T00:00:00"})
    assert response.status_code == 422
