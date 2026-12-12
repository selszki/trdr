"""Monotonic rate limiter for provider fair-access rules."""

from __future__ import annotations

import time
from typing import Callable


class RateLimiter:
    """Spaces calls at least ``1 / max_per_second`` apart."""

    def __init__(
        self,
        max_per_second: float,
        *,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
    ):
        if max_per_second <= 0:
            raise ValueError("max_per_second must be positive")
        self._interval = 1.0 / max_per_second
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._last: float | None = None

    @property
    def interval(self) -> float:
        return self._interval

    def acquire(self) -> float:
        """Block as needed; return the seconds spent sleeping."""

        now = self._clock()
        if self._last is None:
            self._last = now
            return 0.0
        wait = self._interval - (now - self._last)
        if wait > 0:
            self._sleep(wait)
            self._last = now + wait
            return wait
        self._last = now
        return 0.0
