from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from trdr.clock import FixedClock
from trdr.handlers import make_altdata_handlers
from trdr.jobs import Job
from trdr.sources._common import payload_hash


UTC = timezone.utc
NOW = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)

FORM4 = """<?xml version="1.0"?>
<ownershipDocument>
  <issuer><issuerTradingSymbol>AAPL</issuerTradingSymbol></issuer>
  <reportingOwner><reportingOwnerId><rptOwnerName>DOE JANE</rptOwnerName></reportingOwnerId></reportingOwner>
  <nonDerivativeTable><nonDerivativeTransaction>
    <securityTitle><value>Common Stock</value></securityTitle>
    <transactionDate><value>2024-05-01</value></transactionDate>
    <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
    <transactionAmounts>
      <transactionShares><value>1000</value></transactionShares>
      <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
    </transactionAmounts>
  </nonDerivativeTransaction></nonDerivativeTable>
</ownershipDocument>
"""


class FakeStore:
    def __init__(self):
        self.observations = []

    def add_snapshot(self, provider, source_id, source_url, payload, retrieved_at):
        return SimpleNamespace(
            id=1, provider=provider, payload_hash=payload_hash(payload)
        )

    def add_observation(self, instrument_id, observation, snapshot_id, ingested_at):
        self.observations.append(observation)
        return len(self.observations)


class FakeForm4Source:
    def fetch(self, url):
        return FORM4


class FakeSubmissionsSource:
    def fetch(self, cik):
        return {
            "cik": 320193,
            "filings": {
                "recent": {
                    "accessionNumber": ["a1"],
                    "form": ["4"],
                    "filingDate": ["2024-05-02"],
                    "primaryDocument": ["form4.xml"],
                }
            },
        }


class FakeCongressSource:
    base_url = "https://api.example.test"

    def fetch(self, *, chamber="house", limit=100):
        return {
            "disclosures": [
                {
                    "id": "d1",
                    "member": "Jane Doe",
                    "ticker": "AAPL",
                    "transaction_date": "2025-12-01",
                    "disclosure_date": "2026-01-05",
                }
            ]
        }


class FakeApifyClient:
    def run_actor(self, actor_id, input_data, *, wait_seconds=120, limit=1000):
        return {
            "run_id": "run1",
            "status": "SUCCEEDED",
            "dataset_id": "ds1",
            "items": [{"id": "p1", "timestamp": "2026-01-05T15:00:00Z"}],
        }


class FakeCompaniesClient:
    def run_actor(self, actor_id, input_data, *, wait_seconds=120, limit=1000):
        return {
            "run_id": "run1",
            "status": "SUCCEEDED",
            "dataset_id": "ds1",
            "items": [{"company_name": "Helion", "website": "https://helionenergy.com"}],
        }


class FakeKnowledge:
    def __init__(self):
        self.calls = []

    def add_note(self, **values):
        self.calls.append(values)
        return values["note_id"]


def make_job(**payload):
    return Job(
        id=1,
        run_id="r" * 32,
        job_type="ingest-form4",
        input_hash="0" * 64,
        payload=payload,
        status="running",
        priority=0,
        attempts=1,
        max_attempts=3,
        worker_id="worker-1",
        lease_expires_at=None,
        run_after=NOW,
        created_at=NOW,
        started_at=NOW,
        finished_at=None,
        result=None,
        error=None,
        idempotency_key=None,
    )


def test_form4_handler_normalizes_and_stores_insider_shares():
    store = FakeStore()
    handlers = make_altdata_handlers(
        store=store, clock=FixedClock(NOW), form4_source=FakeForm4Source()
    )
    job = make_job(
        url="https://www.sec.gov/Archives/edgar/data/320193/form4.xml",
        instrument_id="AAPL",
        filed_date="2024-05-02",
    )
    assert handlers["ingest-form4"](job) == {"inserted": 1}
    assert store.observations[0].metric == "insider:shares"
    assert store.observations[0].value == 1000


def test_form4_discovery_handler_ingests_new_filings():
    store = FakeStore()
    handlers = make_altdata_handlers(
        store=store,
        clock=FixedClock(NOW),
        form4_source=FakeForm4Source(),
        submissions_source=FakeSubmissionsSource(),
    )
    assert handlers["ingest-form4-discovery"](
        make_job(cik=320193, instrument_id="AAPL")
    ) == {"inserted": 1}
    assert store.observations[0].metric == "insider:shares"


def test_congress_handler_uses_disclosure_availability():
    store = FakeStore()
    handlers = make_altdata_handlers(
        store=store, clock=FixedClock(NOW), congress_source=FakeCongressSource()
    )
    assert handlers["ingest-congress"](make_job(instrument_id="MACRO:CONGRESS")) == {
        "inserted": 1
    }
    assert store.observations[0].metadata["ticker"] == "AAPL"


def test_apify_handler_stores_mentions():
    store = FakeStore()
    handlers = make_altdata_handlers(
        store=store, clock=FixedClock(NOW), apify_client=FakeApifyClient()
    )
    job = make_job(
        actor_id="owner/actor",
        platform="twitter",
        query="AAPL",
        instrument_id="AAPL",
        input={"query": "AAPL"},
    )
    assert handlers["ingest-apify-mentions"](job) == {"inserted": 1}
    assert store.observations[0].metric == "apify:twitter:mentions"


def test_apify_companies_handler_writes_knowledge_notes():
    knowledge = FakeKnowledge()
    handlers = make_altdata_handlers(
        store=FakeStore(),
        clock=FixedClock(NOW),
        apify_client=FakeCompaniesClient(),
        knowledge=knowledge,
    )
    assert handlers["ingest-apify-companies"](make_job(actor_id="owner/crunchbase")) == {
        "notes": 1
    }
    assert knowledge.calls[0]["topic"] == "crunchbase: Helion"
    assert knowledge.calls[0]["evidence_ids"] == ("apify:run1:ds1:0",)


def test_altdata_handlers_reject_incomplete_payloads():
    handlers = make_altdata_handlers(
        store=FakeStore(), clock=FixedClock(NOW), form4_source=FakeForm4Source()
    )
    with pytest.raises(ValueError, match="missing url"):
        handlers["ingest-form4"](make_job(instrument_id="AAPL"))
