"""Single-executor database lease per account.

Two processes sharing an account must not both submit orders. The lease row is
acquired for a bounded window and renewed on each runtime tick.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from psycopg import Connection

from trdr.clock import Clock, SystemClock


class LeaseError(RuntimeError):
    """The account executor lease is held elsewhere or was lost."""


class ExecutorLease:
    def __init__(
        self,
        conn: Connection,
        *,
        holder: str,
        ttl_seconds: int = 60,
        clock: Clock | None = None,
    ):
        if not holder:
            raise ValueError("holder is required")
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.conn = conn
        self.holder = holder
        self.ttl_seconds = ttl_seconds
        self.clock = clock or SystemClock()

    def acquire(self) -> None:
        now = self._now()
        expires = now + timedelta(seconds=self.ttl_seconds)
        row = self.conn.execute(
            """UPDATE executor_lease
               SET holder = %s, expires_at = %s, updated_at = %s
               WHERE id = 1
                 AND (holder IS NULL OR holder = %s OR expires_at IS NULL
                      OR expires_at <= %s)
               RETURNING holder""",
            (self.holder, expires, now, self.holder, now),
        ).fetchone()
        self.conn.commit()
        if row is None:
            raise LeaseError("account executor lease is held by another process")

    def renew(self) -> None:
        now = self._now()
        expires = now + timedelta(seconds=self.ttl_seconds)
        row = self.conn.execute(
            """UPDATE executor_lease
               SET expires_at = %s, updated_at = %s
               WHERE id = 1 AND holder = %s
               RETURNING id""",
            (expires, now, self.holder),
        ).fetchone()
        self.conn.commit()
        if row is None:
            raise LeaseError("account executor lease was lost")

    def release(self) -> None:
        self.conn.execute(
            """UPDATE executor_lease
               SET holder = NULL, expires_at = NULL, updated_at = %s
               WHERE id = 1 AND holder = %s""",
            (self._now(), self.holder),
        )
        self.conn.commit()

    def _now(self) -> datetime:
        now = self.clock.now()
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise ValueError("clock.now() must be timezone-aware")
        return now
