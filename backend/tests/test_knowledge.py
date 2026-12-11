import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.clock import FixedClock
from trdr.knowledge import KnowledgeStore
from trdr.migrations import apply_migrations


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


def test_hypothesis_and_experiment_lifecycle(knowledge):
    hypothesis = knowledge.add_hypothesis("Momentum persists after earnings")
    assert knowledge.get_hypothesis(hypothesis)["status"] == "open"

    experiment = knowledge.add_experiment(
        hypothesis,
        code_hash="a" * 64,
        data_slice={"start": "2020-01-01"},
        cost_cents=25,
    )
    stored = knowledge.get_experiment(experiment)
    assert stored["status"] == "proposed"
    assert stored["data_slice"] == {"start": "2020-01-01"}

    knowledge.set_experiment_status(experiment, "succeeded")
    finished = knowledge.get_experiment(experiment)
    assert finished["status"] == "succeeded"
    assert finished["finished_at"] is not None

    knowledge.record_result(
        experiment, "sharpe", Decimal("1.2"), sample_size=120, verdict="promising"
    )
    row = knowledge.conn.execute(
        "SELECT metric, value, sample_size FROM experiment_results"
    ).fetchone()
    assert row == ("sharpe", Decimal("1.2"), 120)


def test_notes_are_hashed_and_point_in_time(knowledge):
    note_id = knowledge.add_note(
        topic="AAPL demand",
        body="Channel checks suggest demand is stable.",
        label="estimate",
        instrument_id="AAPL",
        evidence_ids=("e1", "e2"),
        available_at=NOW,
    )
    visible = knowledge.notes(instrument_id="AAPL", as_of=NOW)
    assert [note["note_id"] for note in visible] == [note_id]
    assert len(visible[0]["payload_hash"]) == 64
    assert visible[0]["evidence_ids"] == ["e1", "e2"]
    assert knowledge.notes(as_of=NOW - timedelta(seconds=1)) == []


def test_calibration_upserts_one_row_per_signal(knowledge):
    knowledge.record_calibration("s1", "swing", sample_size=10, brier_score="0.20")
    knowledge.record_calibration("s1", "swing", sample_size=20, brier_score="0.18")
    stored = knowledge.calibration("s1", "swing")
    assert stored is not None
    assert stored["sample_size"] == 20
    assert stored["brier_score"] == Decimal("0.18")
    count = knowledge.conn.execute(
        "SELECT COUNT(*) FROM signal_calibration"
    ).fetchone()[0]
    assert count == 1


def test_repeating_a_deterministic_note_id_is_idempotent(knowledge):
    values = dict(
        topic="AAPL",
        body="Stable note",
        label="fact",
        available_at=NOW,
        note_id="note-fixed",
    )
    first = knowledge.add_note(**values)
    second = knowledge.add_note(**values)
    assert first == second
    assert len(knowledge.notes()) == 1


def test_knowledge_inputs_are_validated(knowledge):
    with pytest.raises(ValueError, match="statement"):
        knowledge.add_hypothesis("")
    with pytest.raises(KeyError):
        knowledge.add_experiment("missing")
    with pytest.raises(ValueError, match="label"):
        knowledge.add_note(
            topic="t", body="b", label="rumour", available_at=NOW
        )
    with pytest.raises(ValueError, match="timezone-aware"):
        knowledge.add_note(
            topic="t", body="b", label="fact", available_at=datetime(2026, 1, 5)
        )
