import json
import logging
import os

import pytest
from fastapi.testclient import TestClient

from trdr.api import create_app
from trdr.observability import JsonFormatter, new_request_id
from trdr.sources.rate_limit import RateLimiter


def test_healthz_reports_a_reachable_database():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn
    client = TestClient(create_app(dsn))
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_healthz_reports_unconfigured_database_without_failing_liveness(monkeypatch):
    monkeypatch.delenv("TRDR_DATABASE_DSN", raising=False)
    client = TestClient(create_app())
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "degraded", "database": "unconfigured"}


def test_healthz_returns_503_when_the_database_is_unreachable():
    client = TestClient(create_app("postgresql://nobody@127.0.0.1:1/missing"))
    response = client.get("/healthz")
    assert response.status_code == 503


def test_requests_carry_a_correlation_id():
    client = TestClient(create_app())
    response = client.get("/api/v1/watchlist")
    assert response.status_code == 200
    assert len(response.headers["X-Request-ID"]) == 32

    supplied = client.get("/api/v1/watchlist", headers={"X-Request-ID": "abc123"})
    assert supplied.headers["X-Request-ID"] == "abc123"


def test_json_formatter_emits_one_structured_line():
    record = logging.LogRecord(
        "trdr.test", logging.INFO, __file__, 1, "hello %s", ("world",), None
    )
    record.request_id = "req-1"
    record.duration_ms = 12.5
    payload = json.loads(JsonFormatter().format(record))
    assert payload["level"] == "INFO"
    assert payload["logger"] == "trdr.test"
    assert payload["message"] == "hello world"
    assert payload["request_id"] == "req-1"
    assert payload["duration_ms"] == 12.5
    assert "ts" in payload


def test_new_request_id_is_hex():
    value = new_request_id()
    assert len(value) == 32
    int(value, 16)


def test_rate_limiter_spaces_calls_and_returns_the_wait():
    now = [0.0]
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds

    limiter = RateLimiter(2.0, clock=lambda: now[0], sleep=sleep)
    assert limiter.acquire() == 0.0
    assert limiter.acquire() == 0.5
    now[0] += 1.0
    assert limiter.acquire() == 0.0
    assert slept == [0.5]


def test_rate_limiter_rejects_a_non_positive_rate():
    with pytest.raises(ValueError, match="positive"):
        RateLimiter(0)
