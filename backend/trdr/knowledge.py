"""Durable knowledge base: hypotheses, experiments, notes and calibration."""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Sequence

from psycopg import Connection

from trdr.clock import Clock, SystemClock


LABELS = ("fact", "estimate", "hypothesis")
EXPERIMENT_STATUSES = ("proposed", "running", "succeeded", "failed", "rejected")


class KnowledgeStore:
    def __init__(self, conn: Connection, clock: Clock | None = None):
        self.conn = conn
        self.clock = clock or SystemClock()

    def add_hypothesis(
        self, statement: str, *, hypothesis_id: str | None = None, actor: str = "system"
    ) -> str:
        if not statement.strip():
            raise ValueError("statement must be non-empty")
        identifier = hypothesis_id or "hyp-" + uuid.uuid4().hex[:24]
        self.conn.execute(
            """INSERT INTO hypotheses (hypothesis_id, statement, status, created_at)
               VALUES (%s, %s, 'open', %s)""",
            (identifier, statement, self._now()),
        )
        self._audit(actor, "knowledge.hypothesis_added", identifier)
        return identifier

    def add_experiment(
        self,
        hypothesis_id: str,
        *,
        experiment_id: str | None = None,
        code_hash: str | None = None,
        parameter_hash: str | None = None,
        prompt_hash: str | None = None,
        data_slice: dict[str, Any] | None = None,
        cost_cents: int = 0,
        actor: str = "system",
    ) -> str:
        self.get_hypothesis(hypothesis_id)
        if cost_cents < 0:
            raise ValueError("cost_cents must not be negative")
        identifier = experiment_id or "exp-" + uuid.uuid4().hex[:24]
        self.conn.execute(
            """INSERT INTO experiments
               (experiment_id, hypothesis_id, status, code_hash, parameter_hash,
                prompt_hash, data_slice, cost_cents, created_at)
               VALUES (%s, %s, 'proposed', %s, %s, %s, %s, %s, %s)""",
            (
                identifier,
                hypothesis_id,
                code_hash,
                parameter_hash,
                prompt_hash,
                json.dumps(data_slice or {}, sort_keys=True, separators=(",", ":")),
                cost_cents,
                self._now(),
            ),
        )
        self._audit(actor, "knowledge.experiment_added", identifier)
        return identifier

    def set_experiment_status(
        self, experiment_id: str, status: str, *, actor: str = "system"
    ) -> None:
        if status not in EXPERIMENT_STATUSES:
            raise ValueError("unknown experiment status")
        row = self.conn.execute(
            "SELECT experiment_id FROM experiments WHERE experiment_id = %s",
            (experiment_id,),
        ).fetchone()
        if row is None:
            raise KeyError(experiment_id)
        finished = self._now() if status in ("succeeded", "failed", "rejected") else None
        self.conn.execute(
            """UPDATE experiments SET status = %s, finished_at = %s
               WHERE experiment_id = %s""",
            (status, finished, experiment_id),
        )
        self._audit(actor, f"knowledge.experiment_{status}", experiment_id)

    def record_result(
        self,
        experiment_id: str,
        metric: str,
        value: Any,
        *,
        sample_size: int | None = None,
        verdict: str | None = None,
        actor: str = "system",
    ) -> None:
        if not metric.strip():
            raise ValueError("metric must be non-empty")
        if sample_size is not None and sample_size < 0:
            raise ValueError("sample_size must not be negative")
        self._require_experiment(experiment_id)
        self.conn.execute(
            """INSERT INTO experiment_results
               (experiment_id, metric, value, sample_size, verdict, created_at)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (
                experiment_id,
                metric,
                _decimal(value, "value"),
                sample_size,
                verdict,
                self._now(),
            ),
        )
        self._audit(actor, "knowledge.result_recorded", experiment_id, {"metric": metric})

    def add_note(
        self,
        *,
        topic: str,
        body: str,
        label: str,
        available_at: datetime,
        instrument_id: str | None = None,
        evidence_ids: Sequence[str] = (),
        model_id: str | None = None,
        prompt_version: str | None = None,
        embedding: Sequence[float] | None = None,
        note_id: str | None = None,
        actor: str = "system",
    ) -> str:
        if not topic.strip() or not body.strip():
            raise ValueError("topic and body must be non-empty")
        if label not in LABELS:
            raise ValueError("label must be fact, estimate or hypothesis")
        _require_aware(available_at, "available_at")
        identifier = note_id or "note-" + uuid.uuid4().hex[:24]
        payload_hash = _note_hash(
            topic, body, label, instrument_id, tuple(evidence_ids), model_id, prompt_version
        )
        vector = None if embedding is None else _vector_literal(embedding)
        self.conn.execute(
            """INSERT INTO knowledge_notes
               (note_id, instrument_id, topic, body, label, evidence_ids, model_id,
                prompt_version, embedding, payload_hash, available_at, created_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::vector, %s, %s, %s)
               ON CONFLICT (note_id) DO NOTHING""",
            (
                identifier,
                instrument_id,
                topic,
                body,
                label,
                list(evidence_ids),
                model_id,
                prompt_version,
                vector,
                payload_hash,
                available_at,
                self._now(),
            ),
        )
        self._audit(actor, "knowledge.note_added", identifier)
        return identifier

    def record_calibration(
        self,
        signal_id: str,
        horizon: str,
        *,
        sample_size: int,
        brier_score: Any | None = None,
        hit_rate: Any | None = None,
        model_id: str | None = None,
        prompt_version: str | None = None,
        actor: str = "system",
    ) -> None:
        if not signal_id.strip() or not horizon.strip():
            raise ValueError("signal_id and horizon are required")
        if sample_size < 0:
            raise ValueError("sample_size must not be negative")
        self.conn.execute(
            """INSERT INTO signal_calibration
               (signal_id, model_id, prompt_version, horizon, sample_size,
                brier_score, hit_rate, updated_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (signal_id, model_id, prompt_version, horizon)
               DO UPDATE SET sample_size = EXCLUDED.sample_size,
                             brier_score = EXCLUDED.brier_score,
                             hit_rate = EXCLUDED.hit_rate,
                             updated_at = EXCLUDED.updated_at""",
            (
                signal_id,
                model_id or "",
                prompt_version or "",
                horizon,
                sample_size,
                None if brier_score is None else _decimal(brier_score, "brier_score"),
                None if hit_rate is None else _decimal(hit_rate, "hit_rate"),
                self._now(),
            ),
        )
        self._audit(actor, "knowledge.calibration_recorded", f"{signal_id}:{horizon}")

    def get_hypothesis(self, hypothesis_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT hypothesis_id, statement, status, created_at FROM hypotheses WHERE hypothesis_id = %s",
            (hypothesis_id,),
        ).fetchone()
        if row is None:
            raise KeyError(hypothesis_id)
        return {
            "hypothesis_id": row[0],
            "statement": row[1],
            "status": row[2],
            "created_at": row[3],
        }

    def get_experiment(self, experiment_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            """SELECT experiment_id, hypothesis_id, status, code_hash, parameter_hash,
                      prompt_hash, data_slice, cost_cents, created_at, finished_at
               FROM experiments WHERE experiment_id = %s""",
            (experiment_id,),
        ).fetchone()
        if row is None:
            raise KeyError(experiment_id)
        return {
            "experiment_id": row[0],
            "hypothesis_id": row[1],
            "status": row[2],
            "code_hash": row[3],
            "parameter_hash": row[4],
            "prompt_hash": row[5],
            "data_slice": row[6],
            "cost_cents": row[7],
            "created_at": row[8],
            "finished_at": row[9],
        }

    def notes(
        self, *, instrument_id: str | None = None, as_of: datetime | None = None
    ) -> list[dict[str, Any]]:
        if as_of is not None:
            _require_aware(as_of, "as_of")
        conditions = ["superseded_by IS NULL"]
        params: list[Any] = []
        if instrument_id is not None:
            conditions.append("instrument_id = %s")
            params.append(instrument_id)
        if as_of is not None:
            conditions.append("available_at <= %s")
            params.append(as_of)
        where = " AND ".join(conditions)
        rows = self.conn.execute(
            f"""SELECT note_id, instrument_id, topic, body, label, evidence_ids,
                       model_id, prompt_version, payload_hash, superseded_by,
                       available_at, created_at
                FROM knowledge_notes
                WHERE {where}
                ORDER BY available_at""",
            params,
        ).fetchall()
        return [
            {
                "note_id": row[0],
                "instrument_id": row[1],
                "topic": row[2],
                "body": row[3],
                "label": row[4],
                "evidence_ids": row[5],
                "model_id": row[6],
                "prompt_version": row[7],
                "payload_hash": row[8],
                "superseded_by": row[9],
                "available_at": row[10],
                "created_at": row[11],
            }
            for row in rows
        ]

    def search_notes(
        self, embedding: Sequence[float], *, limit: int = 10
    ) -> list[dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be positive")
        literal = _vector_literal(embedding)
        rows = self.conn.execute(
            """SELECT note_id, instrument_id, topic, body, label, evidence_ids,
                      model_id, prompt_version, payload_hash, available_at,
                      1 - (embedding <=> %s::vector) AS similarity
               FROM knowledge_notes
               WHERE embedding IS NOT NULL
               ORDER BY embedding <=> %s::vector
               LIMIT %s""",
            (literal, literal, limit),
        ).fetchall()
        return [
            {
                "note_id": row[0],
                "instrument_id": row[1],
                "topic": row[2],
                "body": row[3],
                "label": row[4],
                "evidence_ids": row[5],
                "model_id": row[6],
                "prompt_version": row[7],
                "payload_hash": row[8],
                "available_at": row[9],
                "similarity": row[10],
            }
            for row in rows
        ]

    def search_notes_text(
        self, query: str, *, limit: int = 10
    ) -> list[dict[str, Any]]:
        if not query.strip():
            raise ValueError("query must be non-empty")
        if limit < 1:
            raise ValueError("limit must be positive")
        pattern = f"%{query}%"
        rows = self.conn.execute(
            """SELECT note_id, instrument_id, topic, body, label, evidence_ids,
                      model_id, prompt_version, payload_hash, superseded_by,
                      available_at, created_at
               FROM knowledge_notes
               WHERE (topic ILIKE %s OR body ILIKE %s)
                 AND superseded_by IS NULL
               ORDER BY available_at DESC
               LIMIT %s""",
            (pattern, pattern, limit),
        ).fetchall()
        return [
            {
                "note_id": row[0],
                "instrument_id": row[1],
                "topic": row[2],
                "body": row[3],
                "label": row[4],
                "evidence_ids": row[5],
                "model_id": row[6],
                "prompt_version": row[7],
                "payload_hash": row[8],
                "superseded_by": row[9],
                "available_at": row[10],
                "created_at": row[11],
            }
            for row in rows
        ]

    def calibration(
        self,
        signal_id: str,
        horizon: str,
        *,
        model_id: str | None = None,
        prompt_version: str | None = None,
    ) -> dict[str, Any] | None:
        row = self.conn.execute(
            """SELECT sample_size, brier_score, hit_rate, updated_at
               FROM signal_calibration
               WHERE signal_id = %s AND horizon = %s AND model_id = %s
                 AND prompt_version = %s""",
            (signal_id, horizon, model_id or "", prompt_version or ""),
        ).fetchone()
        if row is None:
            return None
        return {
            "sample_size": row[0],
            "brier_score": row[1],
            "hit_rate": row[2],
            "updated_at": row[3],
        }

    def _require_experiment(self, experiment_id: str) -> None:
        row = self.conn.execute(
            "SELECT experiment_id FROM experiments WHERE experiment_id = %s",
            (experiment_id,),
        ).fetchone()
        if row is None:
            raise KeyError(experiment_id)

    def _now(self) -> datetime:
        now = self.clock.now()
        _require_aware(now, "clock.now()")
        return now

    def _audit(
        self,
        actor: str,
        action: str,
        subject: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        self.conn.execute(
            """INSERT INTO audit_log (actor, action, subject, detail, created_at)
               VALUES (%s, %s, %s, %s, %s)""",
            (
                actor,
                action,
                subject,
                json.dumps(detail or {}, sort_keys=True, separators=(",", ":"), default=str),
                self._now(),
            ),
        )


def _vector_literal(values: Sequence[float]) -> str:
    materialized = list(values)
    if not materialized:
        raise ValueError("embedding must not be empty")
    parts: list[str] = []
    for value in materialized:
        if isinstance(value, bool):
            raise ValueError("embedding values must be numeric")
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError("embedding values must be numeric") from None
        if not math.isfinite(number):
            raise ValueError("embedding values must be finite")
        parts.append(repr(number))
    return "[" + ",".join(parts) + "]"


def _note_hash(
    topic: str,
    body: str,
    label: str,
    instrument_id: str | None,
    evidence_ids: tuple[str, ...],
    model_id: str | None,
    prompt_version: str | None,
) -> str:
    canonical = json.dumps(
        {
            "topic": topic,
            "body": body,
            "label": label,
            "instrument_id": instrument_id,
            "evidence_ids": list(evidence_ids),
            "model_id": model_id,
            "prompt_version": prompt_version,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _decimal(value: Any, name: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an exact decimal")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{name} must be an exact decimal") from None
    if not result.is_finite():
        raise ValueError(f"{name} must be finite")
    return result


def _require_aware(value: datetime, name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime")
    if value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
