"""OpenBB adapter boundary.

OpenBB is an interface to providers, not a dataset. A caller pins the SDK and
provider, calls it, and passes the resulting rows here. This module normalizes
them into observations with explicit provider lineage and conservative
availability. The SDK is optional and is never imported at module load.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from trdr.sources._common import next_utc_midnight, payload_hash


def openbb_available() -> bool:
    try:
        import openbb  # noqa: F401
    except Exception:
        return False
    return True


class OpenBBAdapter:
    def __init__(self, *, provider: str, source_url: str):
        if not provider.strip() or not source_url.strip():
            raise ValueError("provider and source_url are required")
        self.provider = provider
        self.source_url = source_url

    def normalize(
        self,
        rows: Iterable[Mapping[str, Any]],
        *,
        instrument_id: str,
        metric: str,
        unit: str,
        published_at: datetime | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Return the exact source payload and its observations.

        The payload's canonical hash is reused on every observation, so the
        store's snapshot binding verifies provider lineage.
        """

        if not instrument_id or not metric or not unit:
            raise ValueError("instrument_id, metric and unit are required")
        if published_at is not None:
            _require_aware(published_at, "published_at")
        materialized = [dict(row) for row in rows]
        payload = {
            "provider": self.provider,
            "metric": metric,
            "unit": unit,
            "rows": materialized,
        }
        snapshot_hash = payload_hash(payload)

        normalized: list[dict[str, Any]] = []
        for row in materialized:
            if "date" not in row or "value" not in row:
                raise ValueError("OpenBB row requires date and value")
            try:
                period_end = date.fromisoformat(str(row["date"]))
            except ValueError:
                raise ValueError("OpenBB row date must be an ISO date") from None
            value = _decimal(row["value"], "value")
            record_hash = payload_hash(row)
            if row.get("available_at") is not None:
                available_at = row["available_at"]
                _require_aware(available_at, "available_at")
            else:
                available_at = next_utc_midnight(period_end.isoformat())
            normalized.append(
                {
                    "metric": metric,
                    "value": str(value),
                    "unit": unit,
                    "period_end": period_end,
                    "published_at": published_at,
                    "available_at": available_at,
                    "source_url": self.source_url,
                    "label": "fact",
                    "provider": self.provider,
                    "source_id": (
                        f"openbb:{self.provider}:{instrument_id}:{metric}:"
                        f"{period_end}:{record_hash[:16]}"
                    ),
                    "payload_hash": snapshot_hash,
                    "metadata": {
                        "provider": self.provider,
                        "instrument_id": instrument_id,
                        "metric": metric,
                        "row_hash": record_hash,
                    },
                }
            )
        return payload, normalized

    def ingest(
        self,
        store: Any,
        rows: Iterable[Mapping[str, Any]],
        *,
        instrument_id: str,
        metric: str,
        unit: str,
        retrieved_at: datetime,
        ingested_at: datetime,
        published_at: datetime | None = None,
    ) -> int:
        from trdr.ingest.observations import ingest_normalized_rows

        payload, observations = self.normalize(
            rows,
            instrument_id=instrument_id,
            metric=metric,
            unit=unit,
            published_at=published_at,
        )
        return ingest_normalized_rows(
            store,
            provider=self.provider,
            source_id=f"openbb:{self.provider}:{metric}",
            source_url=self.source_url,
            payload=payload,
            rows=observations,
            instrument_id=instrument_id,
            retrieved_at=retrieved_at,
            ingested_at=ingested_at,
        )


def _decimal(value: Any, name: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"OpenBB {name} must be numeric")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"OpenBB {name} must be numeric") from None
    if not result.is_finite():
        raise ValueError(f"OpenBB {name} must be finite")
    return result


def _require_aware(value: Any, name: str) -> None:
    if not isinstance(value, datetime):
        raise ValueError(f"{name} must be a datetime")
    if value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
