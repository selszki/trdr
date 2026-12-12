import os
from datetime import datetime, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

from trdr.api import create_app
from trdr.embedding import HashingEmbedder
from trdr.migrations import apply_migrations


UTC = timezone.utc
NOW = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


@pytest.fixture
def ops_dsn():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        conn.execute("DELETE FROM jobs")
        conn.execute("DELETE FROM fills")
        conn.execute("DELETE FROM order_events")
        conn.execute("DELETE FROM orders")
        conn.execute("DELETE FROM incidents")
        conn.execute("DELETE FROM knowledge_notes")
        conn.execute("DELETE FROM experiment_results")
        conn.execute("DELETE FROM experiments")
        conn.execute("DELETE FROM hypotheses")
        conn.execute("DELETE FROM signal_calibration")
        conn.execute(
            """INSERT INTO orders
               (order_id, client_order_id, intent_id, risk_decision_id, instrument_id,
                symbol, side, quantity, order_type, time_in_force, status,
                filled_quantity, created_at, updated_at)
               VALUES ('o1', 'c1', 'i1', 'd1', 'AAPL', 'AAPL', 'buy', 2,
                       'market', 'day', 'acknowledged', 0, %s, %s)""",
            (NOW, NOW),
        )
        conn.execute(
            """INSERT INTO incidents (incident_id, kind, severity, detail, created_at)
               VALUES ('inc-1', 'reconciliation_drift', 'critical', '{"drift": []}', %s)""",
            (NOW,),
        )
        conn.execute(
            """INSERT INTO fills
               (fill_id, order_id, instrument_id, side, quantity, price, fee,
                slippage, filled_at)
               VALUES ('f1', 'o1', 'AAPL', 'buy', 2, 100, 0.5, 0.25, %s)""",
            (NOW,),
        )
        vector = "[" + ",".join(
            repr(value) for value in HashingEmbedder().embed("AAPL demand")
        ) + "]"
        conn.execute(
            """INSERT INTO knowledge_notes
               (note_id, instrument_id, topic, body, label, evidence_ids,
                payload_hash, embedding, available_at, created_at)
               VALUES ('n1', 'AAPL', 'AAPL demand', 'Body', 'fact',
                       ARRAY['e1']::text[], %s, %s::vector, %s, %s)""",
            ("a" * 64, vector, NOW, NOW),
        )
        conn.commit()
    return dsn


def test_orders_endpoint_exposes_exact_state(ops_dsn):
    client = TestClient(create_app(ops_dsn))
    response = client.get("/api/v1/orders")
    assert response.status_code == 200
    order = response.json()["orders"][0]
    assert order["order_id"] == "o1"
    assert order["quantity"] == "2"
    assert order["filled_quantity"] == "0"
    assert order["average_price"] is None
    assert order["status"] == "acknowledged"


def test_incidents_endpoint_exposes_drift(ops_dsn):
    client = TestClient(create_app(ops_dsn))
    response = client.get("/api/v1/incidents")
    assert response.status_code == 200
    incident = response.json()["incidents"][0]
    assert incident["incident_id"] == "inc-1"
    assert incident["severity"] == "critical"
    assert incident["detail"] == {"drift": []}


def test_status_endpoint_summarizes_operational_state(ops_dsn):
    client = TestClient(create_app(ops_dsn))
    response = client.get("/api/v1/status")
    assert response.status_code == 200
    assert response.json() == {
        "kill_switch": False,
        "open_orders": 1,
        "open_incidents": 1,
        "fills": 1,
    }


def test_costs_endpoint_aggregates_exact_values(ops_dsn):
    client = TestClient(create_app(ops_dsn))
    response = client.get(
        "/api/v1/costs",
        params={"since": "2026-01-05T14:00:00Z", "until": "2026-01-05T16:00:00Z"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["fill_count"] == 1
    assert body["notional"] == "200"
    assert body["fees"] == "0.5"
    assert body["slippage"] == "0.25"
    assert body["by_instrument"] == {"AAPL": "200"}


def test_costs_rejects_an_inverted_window(ops_dsn):
    client = TestClient(create_app(ops_dsn))
    response = client.get(
        "/api/v1/costs",
        params={"since": "2026-01-05T16:00:00Z", "until": "2026-01-05T14:00:00Z"},
    )
    assert response.status_code == 422


def test_attribution_endpoint_groups_by_sleeve_and_horizon(ops_dsn):
    client = TestClient(create_app(ops_dsn))
    response = client.get(
        "/api/v1/attribution",
        params={"since": "2026-01-05T14:00:00Z", "until": "2026-01-05T16:00:00Z"},
    )
    assert response.status_code == 200
    row = response.json()["rows"][0]
    assert row["sleeve"] == "unknown"
    assert row["horizon"] == "position"
    assert row["fill_count"] == 1
    assert row["notional"] == "200"


def test_knowledge_notes_endpoint_exposes_hashed_provenance(ops_dsn):
    client = TestClient(create_app(ops_dsn))
    response = client.get(
        "/api/v1/knowledge/notes", params={"instrument_id": "AAPL"}
    )
    assert response.status_code == 200
    note = response.json()["notes"][0]
    assert note["topic"] == "AAPL demand"
    assert note["evidence_ids"] == ["e1"]
    assert len(note["payload_hash"]) == 64


def test_kill_switch_requires_the_owner_token(ops_dsn, monkeypatch):
    monkeypatch.setenv("TRDR_OWNER_TOKEN", "secret")
    client = TestClient(create_app(ops_dsn))

    denied = client.post(
        "/api/v1/kill-switch",
        json={"action": "engage", "reason": "incident"},
        headers={"X-TRDR-Owner-Token": "wrong"},
    )
    assert denied.status_code == 401

    accepted = client.post(
        "/api/v1/kill-switch",
        json={"action": "engage", "reason": "incident"},
        headers={"X-TRDR-Owner-Token": "secret"},
    )
    assert accepted.status_code == 200
    assert accepted.json()["action"] == "engage"

    with psycopg.connect(ops_dsn) as conn:
        job = conn.execute(
            "SELECT job_type, payload FROM jobs ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert job[0] == "kill-switch"
    assert job[1] == {"action": "engage", "reason": "incident"}


def test_kill_switch_validates_the_request(ops_dsn, monkeypatch):
    monkeypatch.setenv("TRDR_OWNER_TOKEN", "secret")
    client = TestClient(create_app(ops_dsn))
    response = client.post(
        "/api/v1/kill-switch",
        json={"action": "engage"},
        headers={"X-TRDR-Owner-Token": "secret"},
    )
    assert response.status_code == 422


def test_kill_switch_fails_closed_without_a_configured_token(ops_dsn, monkeypatch):
    monkeypatch.delenv("TRDR_OWNER_TOKEN", raising=False)
    client = TestClient(create_app(ops_dsn))
    response = client.post(
        "/api/v1/kill-switch",
        json={"action": "engage", "reason": "incident"},
        headers={"X-TRDR-Owner-Token": "anything"},
    )
    assert response.status_code == 503


def test_knowledge_search_uses_the_offline_embedder(ops_dsn):
    client = TestClient(create_app(ops_dsn))
    response = client.get(
        "/api/v1/knowledge/search", params={"q": "AAPL demand"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["query"] == "AAPL demand"
    assert body["notes"][0]["note_id"] == "n1"
    assert body["notes"][0]["similarity"] > 0.9


def test_knowledge_search_validates_input(ops_dsn):
    client = TestClient(create_app(ops_dsn))
    assert (
        client.get("/api/v1/knowledge/search", params={"q": ""}).status_code
        == 422
    )
    assert (
        client.get(
            "/api/v1/knowledge/search", params={"q": "x", "limit": 0}
        ).status_code
        == 422
    )


def test_knowledge_report_endpoint_summarizes_the_base(ops_dsn):
    client = TestClient(create_app(ops_dsn))
    response = client.get("/api/v1/knowledge/report")
    assert response.status_code == 200
    body = response.json()
    assert body["notes"] == 1
    assert body["hypotheses"] == {}
    assert body["experiments"] == {}
    assert body["best_brier"] is None


def test_limits_are_validated(ops_dsn):
    client = TestClient(create_app(ops_dsn))
    assert client.get("/api/v1/orders", params={"limit": 0}).status_code == 422
    assert client.get("/api/v1/incidents", params={"limit": 1001}).status_code == 422


def test_operational_routes_require_a_database(monkeypatch):
    monkeypatch.delenv("TRDR_DATABASE_DSN", raising=False)
    client = TestClient(create_app())
    assert client.get("/api/v1/orders").status_code == 503
    assert client.get("/api/v1/incidents").status_code == 503
    assert client.get("/api/v1/status").status_code == 503
    assert client.get("/api/v1/costs").status_code == 503
    assert client.get("/api/v1/attribution").status_code == 503
    assert client.get("/api/v1/knowledge/notes").status_code == 503
    assert client.get("/api/v1/knowledge/report").status_code == 503
    assert client.get("/api/v1/knowledge/search", params={"q": "x"}).status_code == 503
