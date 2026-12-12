"""Aggregate knowledge-base status for reports and the operations view."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from psycopg import Connection


@dataclass(frozen=True)
class KnowledgeReport:
    hypotheses: dict[str, int]
    experiments: dict[str, int]
    notes: int
    calibration_rows: int
    best_brier: Decimal | None
    latest_note_at: datetime | None


def knowledge_report(conn: Connection) -> KnowledgeReport:
    hypotheses = _counts(conn, "hypotheses")
    experiments = _counts(conn, "experiments")
    notes = conn.execute("SELECT COUNT(*) FROM knowledge_notes").fetchone()[0]
    calibration_rows = conn.execute(
        "SELECT COUNT(*) FROM signal_calibration"
    ).fetchone()[0]
    best_brier = conn.execute(
        "SELECT MIN(brier_score) FROM signal_calibration"
    ).fetchone()[0]
    latest_note_at = conn.execute(
        "SELECT MAX(available_at) FROM knowledge_notes"
    ).fetchone()[0]
    return KnowledgeReport(
        hypotheses=hypotheses,
        experiments=experiments,
        notes=notes,
        calibration_rows=calibration_rows,
        best_brier=best_brier,
        latest_note_at=latest_note_at,
    )


def _counts(conn: Connection, table: str) -> dict[str, int]:
    if table not in ("hypotheses", "experiments"):
        raise ValueError("unknown table")
    rows = conn.execute(
        f"SELECT status, COUNT(*) FROM {table} GROUP BY status ORDER BY status"
    ).fetchall()
    return {row[0]: row[1] for row in rows}
