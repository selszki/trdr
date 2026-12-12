from datetime import datetime, timezone

import pytest

from trdr.sources.apify import (
    ApifyClient,
    ApifyError,
    company_profiles,
    ingest_apify_companies,
    normalize_apify_mentions,
)


UTC = timezone.utc


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, headers=None, params=None, json=None, timeout=None):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": headers or {},
                "params": dict(params or {}),
                "json": json,
            }
        )
        return self.responses.pop(0)


def client(*responses):
    fake = FakeClient(responses)
    return ApifyClient("token", client=fake), fake


def test_run_actor_posts_input_and_reads_the_dataset():
    apify, fake = client(
        FakeResponse(200, {"data": {"id": "run1", "status": "SUCCEEDED", "defaultDatasetId": "ds1"}}),
        FakeResponse(200, [{"id": "item1", "timestamp": "2026-01-05T15:00:00Z", "url": "https://x.test/1"}]),
    )
    result = apify.run_actor("owner/actor", {"query": "AAPL"}, wait_seconds=10, limit=50)
    assert result["run_id"] == "run1"
    assert result["items"][0]["id"] == "item1"
    assert fake.calls[0]["method"] == "POST"
    assert fake.calls[0]["url"].endswith("/acts/owner~actor/runs")
    assert fake.calls[0]["headers"]["Authorization"] == "Bearer token"
    assert fake.calls[0]["params"]["waitForFinish"] == 10
    assert fake.calls[0]["json"] == {"query": "AAPL"}
    assert fake.calls[1]["method"] == "GET"
    assert fake.calls[1]["url"].endswith("/datasets/ds1/items")
    assert fake.calls[1]["params"]["limit"] == 50


def test_apify_errors_are_redacted():
    apify, _ = client(FakeResponse(401, {"error": "unauthorized"}))
    with pytest.raises(ApifyError) as error:
        apify.run_actor("owner/actor", {})
    assert "status 401" in str(error.value)
    assert "token" not in str(error.value)


def test_items_become_mention_observations():
    payload, rows = normalize_apify_mentions(
        [
            {"id": "p1", "timestamp": "2026-01-05T15:00:00Z", "author": "u1", "text": "AAPL call"},
            {"id": "p2", "created_at": 1767628800, "url": "https://x.test/2"},
        ],
        platform="twitter",
        query="AAPL",
        instrument_id="AAPL",
    )
    assert len(rows) == 2
    assert rows[0]["metric"] == "apify:twitter:mentions"
    assert rows[0]["available_at"] == datetime(2026, 1, 5, 15, tzinfo=UTC)
    assert rows[0]["metadata"]["text"] == "AAPL call"
    assert rows[1]["available_at"] == datetime(2026, 1, 5, 16, tzinfo=UTC)
    assert rows[0]["payload_hash"] == rows[1]["payload_hash"]


def test_company_profiles_extract_crunchbase_like_fields():
    profiles = company_profiles(
        [
            {
                "company_name": "Helion",
                "website": "https://helionenergy.com",
                "short_description": "Fusion power",
                "total_funding": "$500M",
                "employee_count": "300",
                "headquarters": "Everett, WA",
            }
        ]
    )
    assert profiles[0]["name"] == "Helion"
    assert profiles[0]["domain"] == "https://helionenergy.com"
    assert profiles[0]["funding"] == "$500M"
    with pytest.raises(ValueError, match="name"):
        company_profiles([{"website": "https://x.test"}])


def test_actor_and_limit_inputs_are_validated():
    apify, _ = client()
    with pytest.raises(ValueError, match="actor_id"):
        apify.run_actor("bad", {})
    with pytest.raises(ValueError, match="limit"):
        apify.run_actor("owner/actor", {}, limit=0)


class FakeCompanyClient:
    def run_actor(self, actor_id, input_data, *, wait_seconds=120, limit=1000):
        return {
            "run_id": "run1",
            "status": "SUCCEEDED",
            "dataset_id": "ds1",
            "items": [
                {
                    "company_name": "Helion",
                    "website": "https://helionenergy.com",
                    "total_funding": "$500M",
                }
            ],
        }


class FakeKnowledge:
    def __init__(self):
        self.calls = []

    def add_note(self, **values):
        self.calls.append(values)
        return values["note_id"]


def test_company_actor_writes_hashed_notes_with_provenance():
    knowledge = FakeKnowledge()
    count = ingest_apify_companies(
        knowledge,
        FakeCompanyClient(),
        "owner/crunchbase",
        {},
        available_at=datetime(2026, 1, 5, tzinfo=UTC),
        topic_prefix="crunchbase",
    )
    assert count == 1
    call = knowledge.calls[0]
    assert call["topic"] == "crunchbase: Helion"
    assert '"run_id":"run1"' in call["body"]
    assert call["evidence_ids"] == ("apify:run1:ds1:0",)
    assert call["note_id"].startswith("note-")

    again = FakeKnowledge()
    ingest_apify_companies(
        again,
        FakeCompanyClient(),
        "owner/crunchbase",
        {},
        available_at=datetime(2026, 1, 5, tzinfo=UTC),
    )
    assert again.calls[0]["note_id"] == call["note_id"]
