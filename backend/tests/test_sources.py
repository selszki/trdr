"""Contract tests for point-in-time public-data adapters (synthetic fixtures)."""

from datetime import datetime, timezone
import hashlib
import json

import pytest

from trdr.sources.fred import FredSource, normalize_fred_observations
from trdr.sources.sec import SecCompanyFactsSource, normalize_companyfacts
from trdr.contracts import Observation


def _store_snapshot_hash(payload):
    """ObservationStore.add_snapshot's canonical whole-response hash."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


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
                            "fy": 2024,
                            "fp": "Q1",
                            "form": "10-Q",
                            "filed": "2024-05-01",
                        },
                        {
                            "start": "2024-01-01",
                            "end": "2024-03-31",
                            "val": 110,
                            "accn": "0000123456-24-000002",
                            "fy": 2024,
                            "fp": "Q1",
                            "form": "10-Q/A",
                            "filed": "2024-06-01",
                        },
                    ]
                },
            }
        }
    },
}


def test_sec_preserves_each_filing_version_and_conservative_availability():
    rows = normalize_companyfacts(SEC_PAYLOAD, taxonomy="us-gaap", tag="Revenues", unit="USD")
    assert len(rows) == 2
    assert [r["value"] for r in rows] == ["100", "110"]
    assert [r["available_at"] for r in rows] == [
        datetime(2024, 5, 2, tzinfo=timezone.utc),
        datetime(2024, 6, 2, tzinfo=timezone.utc),
    ]
    assert all(r["published_at"] is None for r in rows)  # SEC gives a date, not an exact time.
    assert rows[0]["period_end"].isoformat() == "2024-03-31"
    assert rows[0]["metadata"]["filed_date"] == "2024-05-01"
    assert rows[1]["metadata"]["accession"] == "0000123456-24-000002"
    assert rows[0]["provider"] == "sec"
    assert rows[0]["label"] == "fact"
    assert rows[0]["source_id"] != rows[1]["source_id"]
    assert {r["payload_hash"] for r in rows} == {_store_snapshot_hash(SEC_PAYLOAD)}
    assert "api_key" not in rows[0]["source_url"]
    assert Observation.model_validate(rows[0]).metric == "us-gaap:Revenues"


def test_sec_missing_filing_date_fails_closed():
    broken = dict(SEC_PAYLOAD)
    broken["facts"] = {
        "us-gaap": {"Revenues": {"label": "Revenues", "units": {"USD": [{"end": "2024-03-31", "val": 5}]}}}
    }
    with pytest.raises(ValueError, match="filed"):
        normalize_companyfacts(broken, taxonomy="us-gaap", tag="Revenues", unit="USD")


def test_sec_rejects_nonfinite_values():
    broken = dict(SEC_PAYLOAD)
    broken["facts"] = {
        "us-gaap": {"Revenues": {"units": {"USD": [{
            "end": "2024-03-31", "val": "NaN", "accn": "0000123456-24-000001", "filed": "2024-05-01"
        }]}}}
    }
    with pytest.raises(ValueError, match="non-finite"):
        normalize_companyfacts(broken, taxonomy="us-gaap", tag="Revenues", unit="USD")


def test_sec_fetch_uses_declarative_user_agent_and_zero_padded_cik():
    requests = []

    def transport(url, headers, timeout):
        requests.append((url, headers, timeout))
        return SEC_PAYLOAD

    source = SecCompanyFactsSource(user_agent="trdr research test contact@example.org", transport=transport)
    assert source.fetch(123456) == SEC_PAYLOAD
    assert requests[0][0].endswith("CIK0000123456.json")
    assert requests[0][1]["User-Agent"] == "trdr research test contact@example.org"
    with pytest.raises(ValueError, match="user_agent"):
        SecCompanyFactsSource(user_agent="", transport=transport)


FRED_PAYLOAD = {
    "units": "lin",
    "observations": [
        {
            "realtime_start": "2024-04-10",
            "realtime_end": "2024-05-09",
            "date": "2024-03-01",
            "value": "3.1",
        },
        {
            "realtime_start": "2024-05-10",
            "realtime_end": "9999-12-31",
            "date": "2024-03-01",
            "value": "3.2",
        },
        {"realtime_start": "2024-04-10", "realtime_end": "9999-12-31", "date": "2024-02-01", "value": "."},
    ],
}


def test_fred_retains_vintage_versions_and_skips_missing_values():
    rows = normalize_fred_observations(FRED_PAYLOAD, series_id="CPIAUCSL", unit="index")
    assert len(rows) == 2
    assert [r["value"] for r in rows] == ["3.1", "3.2"]
    assert [r["available_at"] for r in rows] == [
        datetime(2024, 4, 11, tzinfo=timezone.utc),
        datetime(2024, 5, 11, tzinfo=timezone.utc),
    ]
    assert rows[0]["published_at"] is None
    assert rows[0]["metadata"]["observation_date"] == "2024-03-01"
    assert rows[1]["metadata"]["realtime_end"] == "9999-12-31"
    assert rows[0]["source_id"] != rows[1]["source_id"]
    assert {r["payload_hash"] for r in rows} == {_store_snapshot_hash(FRED_PAYLOAD)}
    assert rows[0]["provider"] == "fred"
    assert Observation.model_validate(rows[0]).metric == "CPIAUCSL"


def test_source_payload_hash_uses_store_unicode_canonicalization():
    payload = dict(SEC_PAYLOAD)
    payload["entityName"] = "Exämple Co"
    rows = normalize_companyfacts(payload, taxonomy="us-gaap", tag="Revenues", unit="USD")
    assert {r["payload_hash"] for r in rows} == {_store_snapshot_hash(payload)}


def test_fred_without_vintage_fails_closed():
    with pytest.raises(ValueError, match="realtime_start"):
        normalize_fred_observations({"observations": [{"date": "2024-01-01", "value": "1"}]}, "X")


def test_fred_fetch_explicitly_requests_all_vintages_without_leaking_key():
    requests = []

    def transport(url, headers, timeout):
        requests.append((url, headers, timeout))
        return FRED_PAYLOAD

    source = FredSource(api_key="example-secret", transport=transport)
    assert source.fetch("CPIAUCSL") == FRED_PAYLOAD
    assert "realtime_start=1776-07-04" in requests[0][0]
    assert "realtime_end=9999-12-31" in requests[0][0]
    assert "file_type=json" in requests[0][0]
    assert "output_type=1" in requests[0][0]
    with pytest.raises(ValueError, match="api_key"):
        FredSource(api_key="", transport=transport)


def test_fred_rejects_partial_vintage_page_and_redacts_transport_errors():
    def partial_transport(url, headers, timeout):
        return {"count": 2, "observations": [FRED_PAYLOAD["observations"][0]]}

    source = FredSource(api_key="example-secret", transport=partial_transport)
    with pytest.raises(ValueError, match="partial"):
        source.fetch("CPIAUCSL")

    def failing_transport(url, headers, timeout):
        raise RuntimeError(url)

    source = FredSource(api_key="example-secret", transport=failing_transport)
    with pytest.raises(RuntimeError, match="FRED observations fetch failed") as error:
        source.fetch("CPIAUCSL")
    assert "example-secret" not in str(error.value)
