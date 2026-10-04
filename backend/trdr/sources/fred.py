"""FRED/ALFRED observation source with explicit vintage retrieval."""

from datetime import date
from decimal import Decimal, InvalidOperation
import re
from typing import Any
from urllib.parse import urlencode

from trdr.sources._common import JsonTransport, get_json, next_utc_midnight, payload_hash


_SERIES_ID = re.compile(r"[A-Za-z0-9_.-]+\Z")


def _validate_series_id(series_id: str) -> str:
    if not series_id or not _SERIES_ID.fullmatch(series_id):
        raise ValueError("series_id must contain only letters, numbers, _, . or -")
    return series_id


def normalize_fred_observations(
    payload: dict[str, Any], series_id: str, *, unit: str = "unspecified"
) -> list[dict[str, Any]]:
    """Normalize all returned vintages, skipping FRED's `.` missing values.

    The API's realtime_start is a date, not a release timestamp. Published_at
    stays unknown; availability is the next UTC midnight. Query all real-time
    dates to obtain revision history rather than treating today's values as old.
    """
    series_id = _validate_series_id(series_id)
    records = payload["observations"]
    if not isinstance(records, list):
        raise ValueError("FRED observations must be an array")
    snapshot_hash = payload_hash(payload)
    normalized: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("FRED observation must be an object")
        for field in ("realtime_start", "realtime_end", "date", "value"):
            if field not in record:
                raise ValueError(f"FRED observation missing {field}")
        if record["value"] == ".":
            continue
        try:
            value = Decimal(str(record["value"]))
        except InvalidOperation as exc:
            raise ValueError("FRED observation has a non-numeric value") from exc
        if not value.is_finite():
            raise ValueError("FRED observation has a non-finite value")
        observed_date = date.fromisoformat(record["date"])
        start = record["realtime_start"]
        # Do not parse 9999-12-31 as a datetime; it is a valid open-ended date.
        date.fromisoformat(record["realtime_end"])
        record_hash = payload_hash(record)
        source_id = f"fred:{series_id}:{record['date']}:{start}:{record_hash[:16]}"
        normalized.append(
            {
                "metric": series_id,
                "value": str(value),
                "unit": unit,
                "period_end": observed_date,
                "published_at": None,
                "available_at": next_utc_midnight(start),
                "source_url": f"https://fred.stlouisfed.org/series/{series_id}",
                "label": "fact",
                "provider": "fred",
                "source_id": source_id,
                "payload_hash": snapshot_hash,
                "metadata": {
                    "series_id": series_id,
                    "observation_date": record["date"],
                    "realtime_start": start,
                    "realtime_end": record["realtime_end"],
                    "units_transformation": str(payload["units"]) if payload.get("units") is not None else "unknown",
                },
            }
        )
    return normalized


class FredSource:
    """FRED v1 source; API key is never placed in normalized observations."""

    def __init__(self, *, api_key: str, transport: JsonTransport = get_json, timeout: float = 15.0) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("api_key is required")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self._api_key = api_key
        self.transport = transport
        self.timeout = timeout

    def fetch(self, series_id: str) -> dict[str, Any]:
        series_id = _validate_series_id(series_id)
        query = urlencode(
            {
                "series_id": series_id,
                "api_key": self._api_key,
                "file_type": "json",
                "realtime_start": "1776-07-04",
                "realtime_end": "9999-12-31",
                "output_type": "1",
            }
        )
        url = f"https://api.stlouisfed.org/fred/series/observations?{query}"
        try:
            payload = self.transport(url, {"Accept": "application/json"}, self.timeout)
        except Exception:
            # Network exceptions may contain the API key-bearing URL.
            raise RuntimeError("FRED observations fetch failed") from None
        if payload.get("count") is not None and int(payload["count"]) > len(payload.get("observations", [])):
            raise ValueError("FRED returned a partial observations page")
        return payload

    def observations(self, series_id: str, *, unit: str = "unspecified") -> list[dict[str, Any]]:
        return normalize_fred_observations(self.fetch(series_id), series_id, unit=unit)
