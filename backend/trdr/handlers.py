"""Concrete job handlers that wire the queue to the adapters."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from trdr.clock import Clock
from trdr.jobs import Job
from trdr.marketdata import AlpacaDataClient, BarStore, ingest_bars


def make_market_data_handlers(
    client: AlpacaDataClient, store: BarStore, clock: Clock
) -> dict[str, Any]:
    """Handlers for market-data job types."""

    def ingest_bars_handler(job: Job) -> dict[str, int]:
        payload = job.payload
        for name in ("instrument_id", "symbol", "timeframe", "feed", "start", "end"):
            if name not in payload:
                raise ValueError(f"ingest-bars payload missing {name}")
        inserted = ingest_bars(
            client,
            store,
            instrument_id=str(payload["instrument_id"]),
            symbol=str(payload["symbol"]),
            timeframe=str(payload["timeframe"]),
            feed=str(payload["feed"]),
            start=_parse_time(payload["start"], "start"),
            end=_parse_time(payload["end"], "end"),
            ingested_at=clock.now(),
        )
        return {"inserted": inserted}

    return {"ingest-bars": ingest_bars_handler}


def make_operations_handlers(reconciler: Any) -> dict[str, Any]:
    """Handlers for periodic operational jobs."""

    def reconcile_handler(job: Job) -> dict[str, Any]:
        report = reconciler.reconcile(actor=f"worker:{job.run_id}")
        return {
            "checked": report.checked,
            "updated": report.updated,
            "drift": list(report.drift),
            "paused": report.paused,
            "incident_id": report.incident_id,
        }

    return {"reconcile": reconcile_handler}


def _parse_time(value: Any, name: str) -> datetime:
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise ValueError(f"payload {name} must be timezone-aware")
        return value
    if not isinstance(value, str):
        raise ValueError(f"payload {name} must be an ISO 8601 string")
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        raise ValueError(f"payload {name} is not ISO 8601") from None
    if parsed.utcoffset() is None:
        raise ValueError(f"payload {name} must include a timezone")
    return parsed
