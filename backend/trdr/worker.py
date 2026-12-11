"""Drain the durable job queue by dispatching handlers per job type."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping

from trdr.jobs import Job, JobQueue, LeaseLostError


Handler = Callable[[Job], object]


class Worker:
    """Claims one job at a time and completes or fails it.

    The lease is committed before the handler runs, so a crashed or failing
    handler cannot roll back the claim and lose the job. Handler work and the
    completion are committed together; a lost lease rolls the work back and the
    job is retried by the reaper.
    """

    def __init__(
        self,
        queue: JobQueue,
        handlers: Mapping[str, Handler],
        *,
        worker_id: str,
        lease_seconds: int = 60,
        poll_seconds: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not worker_id:
            raise ValueError("worker_id must be non-empty")
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        if poll_seconds < 0:
            raise ValueError("poll_seconds must not be negative")
        self.queue = queue
        self.handlers = dict(handlers)
        self.worker_id = worker_id
        self.lease_seconds = lease_seconds
        self.poll_seconds = poll_seconds
        self._sleep = sleep

    def run_once(self) -> bool:
        """Process at most one job; return False when nothing was due."""

        job = self.queue.claim(self.worker_id, lease_seconds=self.lease_seconds)
        if job is None:
            return False
        self.queue.conn.commit()

        handler = self.handlers.get(job.job_type)
        if handler is None:
            self._fail(job, f"no handler for job type {job.job_type}")
            return True

        try:
            result = handler(job)
        except Exception as exc:
            self.queue.conn.rollback()
            self._fail(job, f"{type(exc).__name__}: {exc}")
            return True

        try:
            self.queue.complete(job.id, self.worker_id, result)
            self.queue.conn.commit()
        except LeaseLostError:
            self.queue.conn.rollback()
        return True

    def run_forever(
        self, *, max_jobs: int | None = None, stop_when_idle: bool = False
    ) -> int:
        if max_jobs is not None and max_jobs < 0:
            raise ValueError("max_jobs must not be negative")
        processed = 0
        while max_jobs is None or processed < max_jobs:
            if self.run_once():
                processed += 1
                continue
            if stop_when_idle:
                break
            self._sleep(self.poll_seconds)
        return processed

    def _fail(self, job: Job, error: str) -> None:
        try:
            self.queue.fail(job.id, self.worker_id, error)
            self.queue.conn.commit()
        except LeaseLostError:
            self.queue.conn.rollback()
