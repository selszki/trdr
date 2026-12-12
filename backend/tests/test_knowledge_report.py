import os
from datetime import datetime, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.knowledge_report import knowledge_report
from trdr.migrations import apply_migrations


UTC = timezone.utc
NOW = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


@pytest.fixture
def conn():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as connection:
        apply_migrations(connection)
        connection.execute("DELETE FROM experiment_results")
        connection.execute("DELETE FROM experiments")
        connection.execute("DELETE FROM hypotheses")
        connection.execute("DELETE FROM knowledge_notes")
        connection.execute("DELETE FROM signal_calibration")
        connection.execute(
            "INSERT INTO hypotheses VALUES ('h1', 'Momentum', 'open', %s), ('h2', 'Value', 'supported', %s)",
            (NOW, NOW),
        )
        connection.execute(
            "INSERT INTO experiments (experiment_id, hypothesis_id, status, created_at) VALUES ('e1', 'h1', 'succeeded', %s)",
            (NOW,),
        )
        connection.execute(
            """INSERT INTO knowledge_notes
               (note_id, topic, body, label, payload_hash, available_at, created_at)
               VALUES ('n1', 'AAPL', 'Body', 'fact', %s, %s, %s)""",
            ("a" * 64, NOW, NOW),
        )
        connection.execute(
            """INSERT INTO signal_calibration
               (signal_id, model_id, prompt_version, horizon, sample_size,
                brier_score, hit_rate, updated_at)
               VALUES ('momentum', '', '', 'swing', 10, 0.2, 0.6, %s)""",
            (NOW,),
        )
        connection.commit()
        yield connection


def test_report_aggregates_the_knowledge_base(conn):
    report = knowledge_report(conn)
    assert report.hypotheses == {"open": 1, "supported": 1}
    assert report.experiments == {"succeeded": 1}
    assert report.notes == 1
    assert report.calibration_rows == 1
    assert report.best_brier == Decimal("0.2")
    assert report.latest_note_at == NOW
