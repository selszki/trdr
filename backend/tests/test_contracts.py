from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from trdr.contracts import Observation


def observation_data(**overrides):
    data = {
        "metric": "Revenues",
        "value": "100.25",
        "unit": "USD",
        "period_end": date(2024, 9, 30),
        "published_at": datetime(2024, 11, 1, tzinfo=timezone.utc),
        "available_at": datetime(2024, 11, 2, tzinfo=timezone.utc),
        "source_url": "https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json",
        "label": "fact",
        "provider": "SEC",
        "source_id": "accession-1",
        "payload_hash": "a" * 64,
        "metadata": {"filed_date": "2024-11-01"},
    }
    data.update(overrides)
    return data


def test_observation_keeps_decimal_and_provenance():
    item = Observation.model_validate(observation_data())
    assert item.value == Decimal("100.25")
    assert item.metadata["filed_date"] == "2024-11-01"
    assert item.model_dump(mode="json")["value"] == "100.25"


def test_observation_rejects_early_availability():
    with pytest.raises(ValidationError):
        Observation.model_validate(
            observation_data(available_at=datetime(2024, 10, 31, tzinfo=timezone.utc))
        )


def test_observation_rejects_naive_timestamps():
    with pytest.raises(ValidationError):
        Observation.model_validate(observation_data(published_at=datetime(2024, 11, 1)))


def test_observation_rejects_unrecognized_fields():
    with pytest.raises(ValidationError):
        Observation.model_validate(observation_data(unreviewed_claim="buy"))


def test_observation_allows_unknown_publication_time_with_conservative_availability():
    item = Observation.model_validate(observation_data(published_at=None))
    assert item.published_at is None
    assert item.available_at == datetime(2024, 11, 2, tzinfo=timezone.utc)


def test_observation_schema_version_is_explicit_and_rejects_unknown_versions():
    item = Observation.model_validate(observation_data())
    assert item.model_dump(mode="json")["schema_version"] == 1
    with pytest.raises(ValidationError):
        Observation.model_validate(observation_data(schema_version=2))
