"""Alert delivery with per-key dedupe."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from trdr.clock import Clock, SystemClock


SEVERITIES = ("info", "warning", "critical")


@dataclass(frozen=True)
class Alert:
    kind: str
    severity: str
    message: str
    created_at: datetime


class AlertSink(Protocol):
    def send(self, alert: Alert) -> None: ...


class RecordingSink:
    """In-memory sink for tests."""

    def __init__(self) -> None:
        self.alerts: list[Alert] = []

    def send(self, alert: Alert) -> None:
        self.alerts.append(alert)


class LogSink:
    def __init__(self, logger: logging.Logger | None = None):
        self.logger = logger or logging.getLogger("trdr.alerts")

    def send(self, alert: Alert) -> None:
        self.logger.warning("%s %s: %s", alert.severity, alert.kind, alert.message)


class Alerter:
    def __init__(self, sink: AlertSink, clock: Clock | None = None):
        self.sink = sink
        self.clock = clock or SystemClock()
        self._seen: set[str] = set()

    def send(
        self,
        kind: str,
        severity: str,
        message: str,
        *,
        dedupe_key: str | None = None,
    ) -> bool:
        """Send once per dedupe key (default: kind/severity/message)."""

        if not kind or not message:
            raise ValueError("kind and message are required")
        if severity not in SEVERITIES:
            raise ValueError("severity must be info, warning or critical")
        key = dedupe_key or f"{kind}:{severity}:{message}"
        if key in self._seen:
            return False
        self._seen.add(key)
        self.sink.send(
            Alert(
                kind=kind,
                severity=severity,
                message=message,
                created_at=self.clock.now(),
            )
        )
        return True
