from datetime import datetime, timezone

import pytest

from trdr.sources._common import payload_hash
from trdr.sources.congress import (
    CongressDisclosureSource,
    normalize_congress_csv,
    normalize_congress_disclosures,
)


UTC = timezone.utc

CSV = (
    "id,member,ticker,transaction_date,disclosure_date,amount_low,amount_high\n"
    "d1,Jane Doe,aapl,2025-12-01,2026-01-05,1001,15000\n"
)


def test_csv_export_normalizes_with_disclosure_availability():
    payload, rows = normalize_congress_csv(CSV, chamber="house")
    assert len(rows) == 1
    row = rows[0]
    assert row["available_at"] == datetime(2026, 1, 6, tzinfo=UTC)
    assert row["metadata"]["ticker"] == "AAPL"
    assert row["metadata"]["lag_days"] == "35"
    assert row["payload_hash"] == payload_hash(payload)
    assert normalize_congress_disclosures(payload)[0]["source_id"] == row["source_id"]


def test_csv_validation_fails_closed():
    with pytest.raises(ValueError, match="empty"):
        normalize_congress_csv("  ")
    with pytest.raises(ValueError, match="missing ticker"):
        normalize_congress_csv(
            "member,transaction_date,disclosure_date\nA,2025-01-01,2025-02-01\n"
        )


def test_licensed_source_uses_a_key_header_and_redacts_errors():
    requests = []

    def transport(url, headers, timeout):
        requests.append((url, headers))
        return {"disclosures": []}

    source = CongressDisclosureSource(
        base_url="https://api.example.test", api_key="secret", transport=transport
    )
    assert source.fetch(chamber="senate", limit=25) == {"disclosures": []}
    assert requests[0][0] == "https://api.example.test/disclosures?chamber=senate&limit=25"
    assert requests[0][1]["X-API-Key"] == "secret"

    def failing(url, headers, timeout):
        raise RuntimeError(url)

    source = CongressDisclosureSource(
        base_url="https://api.example.test", api_key="secret", transport=failing
    )
    with pytest.raises(RuntimeError, match="Congress disclosure fetch failed"):
        source.fetch()


def test_source_from_env_is_optional_and_validated():
    assert CongressDisclosureSource.from_env({}) is None
    source = CongressDisclosureSource.from_env(
        {
            "TRDR_CONGRESS_BASE_URL": "https://api.example.test",
            "TRDR_CONGRESS_API_KEY": "secret",
        }
    )
    assert source is not None and source.base_url == "https://api.example.test"
    with pytest.raises(ValueError, match="https"):
        CongressDisclosureSource(base_url="http://api.example.test", api_key="secret")
