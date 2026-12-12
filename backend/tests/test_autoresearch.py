import os
from datetime import datetime, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.autoresearch import AutoResearch, ExperimentOutcome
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


def outcome(**overrides):
    values = dict(
        metrics={"sharpe": Decimal("1.2"), "brier_score": Decimal("0.2")},
        sample_size=100,
        verdict="promising",
        promoted=True,
    )
    values.update(overrides)
    return ExperimentOutcome(**values)


def test_a_supported_experiment_records_results_and_calibration(knowledge):
    research = AutoResearch(knowledge, lambda statement: outcome(), min_sample_size=30)
    result = research.run("Momentum persists after earnings")
    assert result.promoted is True
    assert result.status == "succeeded"

    experiment = knowledge.get_experiment(result.experiment_id)
    assert experiment["status"] == "succeeded"
    assert experiment["finished_at"] is not None
    results = knowledge.conn.execute(
        "SELECT metric, value, sample_size FROM experiment_results ORDER BY metric"
    ).fetchall()
    assert results == [
        ("brier_score", Decimal("0.2"), 100),
        ("sharpe", Decimal("1.2"), 100),
    ]
    calibration = knowledge.calibration("Momentum persists after earnings", "experiment")
    assert calibration is not None
    assert calibration["sample_size"] == 100


def test_insufficient_samples_are_not_promoted(knowledge):
    research = AutoResearch(knowledge, lambda statement: outcome(sample_size=10))
    result = research.run("Thin hypothesis")
    assert result.promoted is False


def test_a_failing_runner_marks_the_experiment_failed(knowledge):
    def runner(statement):
        raise RuntimeError("backtest crashed")

    research = AutoResearch(knowledge, runner)
    with pytest.raises(RuntimeError, match="backtest crashed"):
        research.run("Crashing hypothesis")
    experiment = knowledge.conn.execute(
        "SELECT status FROM experiments"
    ).fetchone()
    assert experiment == ("failed",)


def test_autoresearch_validates_its_threshold():
    with pytest.raises(ValueError, match="min_sample_size"):
        AutoResearch(None, lambda statement: outcome(), min_sample_size=0)
