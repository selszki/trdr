"""PostgreSQL-backed job queue with leases, retries and idempotency keys.

One table, no external broker: a worker claims a job with
``FOR UPDATE SKIP LOCKED`` so several workers can run safely. A job is leased
for a bounded window; the holder must heartbeat or finish before the lease
expires, otherwise it is reaped and retried. Timing comes from an injected
:class:`~trdr.clock.Clock`, never from ``datetime.now()`` or SQL ``now()``, so a
scheduler tick can be replayed deterministically. Every mutation is written to
``audit_log`` with an actor.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Sequence

from psycopg import Connection
from psycopg.types.json import Jsonb

from trdr.clock import Clock, SystemClock


PENDING = "pending"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
CANCELLED = "cancelled"

_COLUMN_NAMES = (
    "id",
    "run_id",
    "job_type",
    "input_hash",
    "payload",
    "status",
    "priority",
    "attempts",
    "max_attempts",
    "worker_id",
    "lease_expires_at",
    "run_after",
    "created_at",
    "started_at",
    "finished_at",
    "result",
    "error",
    "idempotency_key",
)
_COLUMNS = ", ".join(_COLUMN_NAMES)
_RETURNING = ", ".join(f"jobs.{name}" for name in _COLUMN_NAMES)


class LeaseLostError(RuntimeError):
    """Raised when a worker tries to finish a job it no longer holds."""


@dataclass(frozen=True)
class Job:
    id: int
    run_id: str
    job_type: str
    input_hash: str
    payload: dict[str, Any]
    status: str
    priority: int
    attempts: int
    max_attempts: int
    worker_id: str | None
    lease_expires_at: datetime | None
    run_after: datetime
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    result: Any | None
    error: str | None
    idempotency_key: str | None


class JobQueue:
    """Durable queue operations over an open psycopg connection."""

    def __init__(self, conn: Connection, clock: Clock | None = None):
        self.conn = conn
        self.clock = clock or SystemClock()

    def enqueue(
        self,
        job_type: str,
        payload: dict[str, Any] | None = None,
        *,
        idempotency_key: str | None = None,
        run_after: datetime | None = None,
        priority: int = 0,
        max_attempts: int = 3,
        actor: str = "system",
    ) -> int:
        """Insert a pending job and return its id.

        A repeated idempotency key returns the original job. If that job already
        failed, it is reset to pending with a fresh run id so a period-keyed
        scheduler tick can be retried. The same key with a different payload is
        a programming error and raises.
        """

        if not job_type:
            raise ValueError("job_type must be non-empty")
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        now = self._now()
        if run_after is None:
            run_after = now
        _require_aware(run_after, "run_after")

        run_id = uuid.uuid4().hex
        input_hash = _input_hash(job_type, payload)
        row = self.conn.execute(
            """INSERT INTO jobs
               (run_id, job_type, input_hash, payload, idempotency_key, run_after,
                priority, max_attempts)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT DO NOTHING
               RETURNING id""",
            (
                run_id,
                job_type,
                input_hash,
                _jsonb(payload or {}),
                idempotency_key,
                run_after,
                priority,
                max_attempts,
            ),
        ).fetchone()
        if row is not None:
            self._audit(actor, "job.enqueued", str(row[0]), {"job_type": job_type})
            return row[0]

        if idempotency_key is None:
            raise RuntimeError("enqueue did not insert a job")
        existing = self.conn.execute(
            """SELECT id, status, input_hash FROM jobs
               WHERE idempotency_key = %s
               FOR UPDATE""",
            (idempotency_key,),
        ).fetchone()
        if existing is None:
            raise RuntimeError("idempotent enqueue lost its row")
        job_id, status, existing_hash = existing
        if existing_hash != input_hash:
            raise ValueError("idempotency key reused with a different payload")
        if status == FAILED:
            self.conn.execute(
                """UPDATE jobs SET
                       run_id = %s,
                       status = %s,
                       attempts = 0,
                       run_after = %s,
                       finished_at = NULL,
                       lease_expires_at = NULL,
                       worker_id = NULL,
                       result = NULL,
                       error = NULL
                   WHERE id = %s""",
                (uuid.uuid4().hex, PENDING, now, job_id),
            )
            self._audit(actor, "job.requeued", str(job_id), {"job_type": job_type})
        return job_id

    def claim(
        self,
        worker_id: str,
        *,
        lease_seconds: int = 60,
        job_types: Sequence[str] | None = None,
    ) -> Job | None:
        """Atomically lease the next due job, or return None when idle."""

        if not worker_id:
            raise ValueError("worker_id must be non-empty")
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        now = self._now()

        type_filter = ""
        params: list[Any] = [now]
        if job_types:
            type_filter = "AND job_type = ANY(%s)"
            params.append(list(job_types))
        params.extend([worker_id, now + timedelta(seconds=lease_seconds), now])

        row = self.conn.execute(
            f"""WITH next_job AS (
                    SELECT id FROM jobs
                    WHERE status = '{PENDING}' AND run_after <= %s {type_filter}
                    ORDER BY priority DESC, run_after, id
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1
                )
                UPDATE jobs SET
                    status = '{RUNNING}',
                    worker_id = %s,
                    lease_expires_at = %s,
                    attempts = attempts + 1,
                    started_at = COALESCE(started_at, %s)
                FROM next_job
                WHERE jobs.id = next_job.id
                RETURNING {_RETURNING}""",
            params,
        ).fetchone()
        return _job(row) if row is not None else None

    def heartbeat(
        self, job_id: int, worker_id: str, *, lease_seconds: int = 60
    ) -> None:
        """Extend a running job's lease; raise if the lease was already lost."""

        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        now = self._now()
        row = self.conn.execute(
            """UPDATE jobs SET lease_expires_at = %s
               WHERE id = %s AND status = %s AND worker_id = %s
                 AND lease_expires_at > %s
               RETURNING id""",
            (now + timedelta(seconds=lease_seconds), job_id, RUNNING, worker_id, now),
        ).fetchone()
        if row is None:
            raise LeaseLostError(job_id)

    def complete(
        self, job_id: int, worker_id: str, result: Any | None = None
    ) -> None:
        """Mark a leased job succeeded; raise if the lease was lost."""

        now = self._now()
        row = self.conn.execute(
            """UPDATE jobs SET
                   status = %s,
                   finished_at = %s,
                   lease_expires_at = NULL,
                   result = %s,
                   error = NULL
               WHERE id = %s AND status = %s AND worker_id = %s
                 AND lease_expires_at > %s
               RETURNING id""",
            (SUCCEEDED, now, _jsonb(result) if result is not None else None,
             job_id, RUNNING, worker_id, now),
        ).fetchone()
        if row is None:
            raise LeaseLostError(job_id)
        self._audit(worker_id, "job.succeeded", str(job_id))

    def fail(
        self,
        job_id: int,
        worker_id: str,
        error: str,
        *,
        retry_delay_seconds: int | None = None,
    ) -> str:
        """Record a failure; requeue with backoff until max_attempts, then fail.

        Returns the resulting status (``pending`` or ``failed``) and raises
        :class:`LeaseLostError` if the worker no longer holds the job.
        """

        if retry_delay_seconds is not None and retry_delay_seconds < 0:
            raise ValueError("retry_delay_seconds must not be negative")
        now = self._now()
        row = self.conn.execute(
            """SELECT attempts, max_attempts FROM jobs
               WHERE id = %s AND status = %s AND worker_id = %s
                 AND lease_expires_at > %s
               FOR UPDATE""",
            (job_id, RUNNING, worker_id, now),
        ).fetchone()
        if row is None:
            raise LeaseLostError(job_id)
        attempts, max_attempts = row
        if attempts < max_attempts:
            delay = (
                retry_delay_seconds
                if retry_delay_seconds is not None
                else min(300, 2**attempts)
            )
            self.conn.execute(
                """UPDATE jobs SET
                       status = %s,
                       run_after = %s,
                       lease_expires_at = NULL,
                       error = %s
                   WHERE id = %s""",
                (PENDING, now + timedelta(seconds=delay), error, job_id),
            )
            self._audit(worker_id, "job.retried", str(job_id), {"error": error})
            return PENDING
        self.conn.execute(
            """UPDATE jobs SET
                   status = %s,
                   finished_at = %s,
                   lease_expires_at = NULL,
                   error = %s
               WHERE id = %s""",
            (FAILED, now, error, job_id),
        )
        self._audit(worker_id, "job.failed", str(job_id), {"error": error})
        return FAILED

    def reap_expired(self) -> int:
        """Return expired leases to the queue (or fail them) and report the count."""

        now = self._now()
        rows = self.conn.execute(
            f"""UPDATE jobs SET
                    status = CASE WHEN attempts < max_attempts THEN '{PENDING}' ELSE '{FAILED}' END,
                    run_after = CASE WHEN attempts < max_attempts THEN %s ELSE run_after END,
                    finished_at = CASE WHEN attempts < max_attempts THEN NULL ELSE %s END,
                    lease_expires_at = NULL,
                    worker_id = NULL
                WHERE status = '{RUNNING}'
                  AND lease_expires_at IS NOT NULL
                  AND lease_expires_at < %s
                RETURNING id, status""",
            (now, now, now),
        ).fetchall()
        for job_id, status in rows:
            self._audit("system:reaper", "job.reaped", str(job_id), {"status": status})
        return len(rows)

    def get(self, job_id: int) -> Job:
        row = self.conn.execute(
            f"SELECT {_COLUMNS} FROM jobs WHERE id = %s", (job_id,)
        ).fetchone()
        if row is None:
            raise KeyError(job_id)
        return _job(row)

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
            (actor, action, subject, _jsonb(detail or {}), self._now()),
        )


def _jsonb(value: Any) -> Jsonb:
    return Jsonb(
        value,
        dumps=lambda v: json.dumps(v, sort_keys=True, separators=(",", ":"), default=str),
    )


def _input_hash(job_type: str, payload: dict[str, Any] | None) -> str:
    canonical = json.dumps(
        {"job_type": job_type, "payload": payload or {}},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _require_aware(value: datetime, name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime")
    if value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _job(row: Sequence[Any]) -> Job:
    payload = row[4]
    if isinstance(payload, str):
        payload = json.loads(payload)
    return Job(
        id=row[0],
        run_id=row[1],
        job_type=row[2],
        input_hash=row[3],
        payload=payload or {},
        status=row[5],
        priority=row[6],
        attempts=row[7],
        max_attempts=row[8],
        worker_id=row[9],
        lease_expires_at=row[10],
        run_after=row[11],
        created_at=row[12],
        started_at=row[13],
        finished_at=row[14],
        result=row[15],
        error=row[16],
        idempotency_key=row[17],
    )
