import os
from datetime import datetime, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

from trdr.api import create_app
from trdr.migrations import apply_migrations


UTC = timezone.utc
NOW = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


@pytest.fixture
def ops_dsn():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        conn.execute("DELETE FROM fills")
        conn.execute("DELETE FROM order_events")
        conn.execute("DELETE FROM orders")
        conn.execute("DELETE FROM incidents")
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


def test_limits_are_validated(ops_dsn):
    client = TestClient(create_app(ops_dsn))
    assert client.get("/api/v1/orders", params={"limit": 0}).status_code == 422
    assert client.get("/api/v1/incidents", params={"limit": 1001}).status_code == 422


def test_operational_routes_require_a_database(monkeypatch):
    monkeypatch.delenv("TRDR_DATABASE_DSN", raising=False)
    client = TestClient(create_app())
    assert client.get("/api/v1/orders").status_code == 503
    assert client.get("/api/v1/incidents").status_code == 503
