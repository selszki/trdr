"""SEC submissions (filing index) source and normalizer."""

from __future__ import annotations

from datetime import date
from typing import Any

from trdr.sources._common import (
    JsonTransport,
    get_json,
    next_utc_midnight,
    payload_hash,
)
from trdr.sources.rate_limit import RateLimiter


def submissions_url(cik: int | str) -> str:
    try:
        number = int(cik)
    except (TypeError, ValueError):
        raise ValueError("cik must be a positive integer") from None
    if number < 1 or number > 9_999_999_999:
        raise ValueError("cik must be a positive ten-digit-or-shorter integer")
    return f"https://data.sec.gov/submissions/CIK{number:010d}.json"


def normalize_submissions(
    payload: dict[str, Any], *, cik: int | str, forms: tuple[str, ...] | None = None
) -> list[dict[str, Any]]:
    number = int(cik)
    try:
        recent = payload["filings"]["recent"]
    except (KeyError, TypeError):
        raise ValueError("submissions payload missing filings.recent") from None
    arrays = {
        key: recent.get(key)
        for key in ("accessionNumber", "form", "filingDate", "primaryDocument")
    }
    for key, value in arrays.items():
        if not isinstance(value, list):
            raise ValueError(f"submissions recent.{key} must be an array")
    lengths = {len(value) for value in arrays.values()}
    if len(lengths) != 1:
        raise ValueError("submissions arrays must have equal length")
    snapshot_hash = payload_hash(payload)
    wanted = None if forms is None else {form.upper() for form in forms}

    rows: list[dict[str, Any]] = []
    for index in range(lengths.pop()):
        form = str(arrays["form"][index]).upper()
        if wanted is not None and form not in wanted:
            continue
        accession = str(arrays["accessionNumber"][index])
        try:
            filed = date.fromisoformat(str(arrays["filingDate"][index]))
        except ValueError:
            raise ValueError("submissions filingDate must be an ISO date") from None
        document = str(arrays["primaryDocument"][index])
        accession_compact = accession.replace("-", "")
        url = (
            f"https://www.sec.gov/Archives/edgar/data/{number}/"
            f"{accession_compact}/{document}"
        )
        rows.append(
            {
                "metric": "sec:filing",
                "value": "1",
                "unit": "count",
                "period_end": filed,
                "published_at": None,
                "available_at": next_utc_midnight(filed.isoformat()),
                "source_url": url,
                "label": "fact",
                "provider": "sec",
                "source_id": f"sec:submissions:{number:010d}:{accession}",
                "payload_hash": snapshot_hash,
                "metadata": {
                    "cik": f"{number:010d}",
                    "form": form,
                    "accession": accession,
                    "primary_document": document,
                    "filing_date": filed.isoformat(),
                },
            }
        )
    return rows


class SecSubmissionsSource:
    def __init__(
        self,
        *,
        user_agent: str,
        transport: JsonTransport = get_json,
        timeout: float = 15.0,
        rate_limiter: RateLimiter | None = None,
    ):
        if not user_agent or not user_agent.strip():
            raise ValueError("user_agent must identify the application and contact")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.user_agent = user_agent
        self.transport = transport
        self.timeout = timeout
        self.rate_limiter = rate_limiter or RateLimiter(9.0)

    def fetch(self, cik: int | str) -> dict[str, Any]:
        url = submissions_url(cik)
        self.rate_limiter.acquire()
        try:
            return self.transport(
                url,
                {"User-Agent": self.user_agent, "Accept": "application/json"},
                self.timeout,
            )
        except Exception:
            raise RuntimeError("SEC submissions fetch failed") from None
