import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.clock import FixedClock
from trdr.knowledge import KnowledgeStore
from trdr.migrations import apply_migrations
from trdr.research import ResearchPipeline
from trdr.verify import Claim, EvidenceRecord, Proposal, VerificationMesh


UTC = timezone.utc
NOW = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


@pytest.fixture
def knowledge():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        conn.execute("DELETE FROM experiment_results")
        conn.execute("DELETE FROM experiments")
        conn.execute("DELETE FROM hypotheses")
        conn.execute("DELETE FROM knowledge_notes")
        conn.execute("DELETE FROM signal_calibration")
        conn.execute("DELETE FROM audit_log")
        conn.commit()
        yield KnowledgeStore(conn, FixedClock(NOW))


def proposal(**overrides):
    values = dict(
        proposal_id="p1",
        instrument_id="AAPL",
        thesis="Revenue growth and expanding margins support a long thesis.",
        opposing_case="Demand could slow and margins could compress next year.",
        invalidation="Exit if revenue growth falls below five percent.",
        alternatives=("hold cash",),
        claims=(Claim("Revenue is 100", "e1", Decimal("100"), Decimal("0.5")),),
        statistical_support=True,
        confidence=Decimal("0.8"),
    )
    values.update(overrides)
    return Proposal(**values)


class FakeSource:
    def __init__(self, value):
        self.value = value

    def propose(self, *, instrument_id):
        if isinstance(self.value, Exception):
            raise self.value
        return self.value


def mesh():
    return VerificationMesh(
        evidence=lambda evidence_id: EvidenceRecord(
            evidence_id=evidence_id,
            value=Decimal("100"),
            available_at=NOW - timedelta(hours=1),
            source_url="https://example.test/source",
        ),
        entity=lambda instrument_id: instrument_id == "AAPL",
        decision_at=NOW,
    )


def test_an_approved_proposal_enters_the_knowledge_base(knowledge):
    pipeline = ResearchPipeline(FakeSource(proposal()), mesh(), knowledge)
    outcome = pipeline.run(instrument_id="AAPL", available_at=NOW)
    assert outcome.approved is True
    assert outcome.note_id is not None
    notes = knowledge.notes(instrument_id="AAPL", as_of=NOW)
    assert [note["note_id"] for note in notes] == [outcome.note_id]
    assert notes[0]["label"] == "hypothesis"


def test_a_rejected_proposal_never_becomes_a_note(knowledge):
    pipeline = ResearchPipeline(
        FakeSource(proposal(statistical_support=False)), mesh(), knowledge
    )
    outcome = pipeline.run(instrument_id="AAPL", available_at=NOW)
    assert outcome.approved is False
    assert outcome.note_id is None
    assert knowledge.notes() == []


def test_a_failing_source_propagates(knowledge):
    pipeline = ResearchPipeline(FakeSource(RuntimeError("model down")), mesh(), knowledge)
    with pytest.raises(RuntimeError, match="model down"):
        pipeline.run(instrument_id="AAPL", available_at=NOW)
