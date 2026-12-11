"""Shared source helpers with no network effects during import or parsing."""

from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
from typing import Any, Callable
from urllib.request import Request, urlopen


JsonTransport = Callable[[str, dict[str, str], float], dict[str, Any]]
TextTransport = Callable[[str, dict[str, str], float], str]


def next_utc_midnight(date_string: str) -> datetime:
    """Date-only source metadata does not establish an intra-day release time."""
    source_date = date.fromisoformat(date_string)
    return datetime.combine(source_date + timedelta(days=1), time.min, tzinfo=timezone.utc)


def payload_hash(payload: dict[str, Any]) -> str:
    """Match ObservationStore's canonical hash for the entire fetched response."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def get_json(url: str, headers: dict[str, str], timeout: float) -> dict[str, Any]:
    request = Request(url, headers=headers)
    with urlopen(request, timeout=timeout) as response:  # noqa: S310 - callers fix HTTPS hosts.
        payload = json.load(response)
    if not isinstance(payload, dict):
        raise ValueError("Source returned a non-object JSON payload")
    return payload


def get_text(url: str, headers: dict[str, str], timeout: float) -> str:
    request = Request(url, headers=headers)
    with urlopen(request, timeout=timeout) as response:  # noqa: S310 - callers fix HTTPS hosts.
        return response.read().decode("utf-8", errors="replace")
