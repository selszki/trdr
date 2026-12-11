"""Idempotent scheduler tick: enqueue due work and reap expired leases."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from trdr.clock import Clock, SystemClock
from trdr.jobs import JobQueue


@dataclass(frozen=True)
class Schedule:
    job_type: str
    interval_seconds: int
    payload: dict[str, Any] = field(default_factory=dict)
    priority: int = 0

    def __post_init__(self) -> None:
        if not self.job_type:
            raise ValueError("job_type must be non-empty")
        if self.interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")


class Scheduler:
    """One tick enqueues at most one job per schedule per interval.

    The idempotency key includes the interval bucket, so re-running a tick is
    safe and a failed run is retried by the queue's failed-job requeue.
    """

    def __init__(
        self,
        queue: JobQueue,
        schedules: list[Schedule],
        clock: Clock | None = None,
    ):
        self.queue = queue
        self.schedules = tuple(schedules)
        # Share the queue's clock by default so scheduling and claiming agree.
        self.clock = clock or getattr(queue, "clock", None) or SystemClock()

    def tick(self) -> dict[str, int]:
        now = self._now()
        for schedule in self.schedules:
            bucket = int(now.timestamp()) // schedule.interval_seconds
            self.queue.enqueue(
                schedule.job_type,
                dict(schedule.payload),
                idempotency_key=f"schedule:{schedule.job_type}:{schedule.interval_seconds}:{bucket}",
                priority=schedule.priority,
                actor="scheduler",
            )
        reaped = self.queue.reap_expired()
        self.queue.conn.commit()
        return {"schedules": len(self.schedules), "reaped": reaped}

    def _now(self) -> datetime:
        now = self.clock.now()
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise ValueError("clock.now() must be timezone-aware")
        return now
