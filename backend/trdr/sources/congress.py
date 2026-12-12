"""Congressional disclosure normalizer.

Disclosures lag the transaction by weeks; ``available_at`` is therefore the
disclosure date, not the transaction date, and the metadata records the gap.
"""

from __future__ import annotations

import csv
import io
import os
from datetime import date
from typing import Any, Mapping

from trdr.sources._common import (
    JsonTransport,
    get_json,
    next_utc_midnight,
    payload_hash,
)


_REQUIRED = ("member", "ticker", "transaction_date", "disclosure_date")


def normalize_congress_disclosures(
    payload: Any, *, chamber: str = "house"
) -> list[dict[str, Any]]:
    if chamber not in ("house", "senate"):
        raise ValueError("chamber must be house or senate")
    if isinstance(payload, dict):
        records = payload.get("disclosures")
        snapshot_payload = payload
    else:
        records = payload
        snapshot_payload = {"disclosures": payload}
    if not isinstance(records, list):
        raise ValueError("congress payload must contain a disclosures array")
    snapshot_hash = payload_hash(snapshot_payload)

    rows: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("disclosure must be an object")
        for field in _REQUIRED:
            if record.get(field) in (None, ""):
                raise ValueError(f"disclosure missing {field}")
        try:
            transaction_date = date.fromisoformat(str(record["transaction_date"]))
            disclosure_date = date.fromisoformat(str(record["disclosure_date"]))
        except ValueError:
            raise ValueError("disclosure dates must be ISO dates") from None
        if disclosure_date < transaction_date:
            raise ValueError("disclosure cannot precede the transaction")
        ticker = str(record["ticker"]).upper()
        metadata = {
            "chamber": chamber,
            "member": str(record["member"]),
            "ticker": ticker,
            "transaction_date": transaction_date.isoformat(),
            "disclosure_date": disclosure_date.isoformat(),
            "lag_days": str((disclosure_date - transaction_date).days),
        }
        for key in ("amount_low", "amount_high", "asset_description"):
            if record.get(key) is not None:
                metadata[key] = str(record[key])
        source_url = str(record.get("source_url") or (
            "https://disclosures-clerk.house.gov/"
            if chamber == "house"
            else "https://efdsearch.senate.gov/"
        ))
        identifier = str(record.get("id") or f"{record['member']}:{ticker}:{transaction_date}")
        rows.append(
            {
                "metric": "congress:disclosure",
                "value": "1",
                "unit": "count",
                "period_end": transaction_date,
                "published_at": None,
                "available_at": next_utc_midnight(disclosure_date.isoformat()),
                "source_url": source_url,
                "label": "fact",
                "provider": "congress",
                "source_id": f"congress:{chamber}:{identifier}:{snapshot_hash[:16]}",
                "payload_hash": snapshot_hash,
                "metadata": metadata,
            }
        )
    return rows


class CongressDisclosureSource:
    """Licensed disclosure API client; it never scrapes the House/Senate sites."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        transport: JsonTransport = get_json,
        timeout: float = 15.0,
        api_key_header: str = "X-API-Key",
    ):
        if not base_url.startswith("https://"):
            raise ValueError("base_url must use https")
        if not api_key or not api_key.strip():
            raise ValueError("api_key is required")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.transport = transport
        self.timeout = timeout
        self.api_key_header = api_key_header or "X-API-Key"

    @classmethod
    def from_env(
        cls, env: Mapping[str, str] | None = None
    ) -> "CongressDisclosureSource | None":
        values = os.environ if env is None else env
        base = (values.get("TRDR_CONGRESS_BASE_URL") or "").strip()
        key = (values.get("TRDR_CONGRESS_API_KEY") or "").strip()
        if not base or not key:
            return None
        return cls(
            base_url=base,
            api_key=key,
            api_key_header=(
                values.get("TRDR_CONGRESS_API_KEY_HEADER") or "X-API-Key"
            ).strip(),
        )

    def fetch(self, *, chamber: str = "house", limit: int = 100) -> Any:
        if chamber not in ("house", "senate"):
            raise ValueError("chamber must be house or senate")
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        url = f"{self.base_url}/disclosures?chamber={chamber}&limit={limit}"
        try:
            return self.transport(
                url,
                {self.api_key_header: self._api_key, "Accept": "application/json"},
                self.timeout,
            )
        except Exception:
            raise RuntimeError("Congress disclosure fetch failed") from None


def normalize_congress_csv(
    text: str, *, chamber: str = "house"
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Parse a House/Senate PTR export without scraping the disclosure sites."""

    if not text.strip():
        raise ValueError("CSV is empty")
    reader = csv.DictReader(io.StringIO(text))
    records = [dict(row) for row in reader]
    if not records:
        raise ValueError("CSV has no disclosure rows")
    payload = {"disclosures": records}
    return payload, normalize_congress_disclosures(payload, chamber=chamber)


def ingest_congress(
    store: Any,
    source: CongressDisclosureSource,
    *,
    instrument_id: str,
    chamber: str,
    retrieved_at: Any,
    ingested_at: Any,
) -> int:
    from trdr.ingest.observations import ingest_normalized_rows

    payload = source.fetch(chamber=chamber)
    snapshot_payload = (
        payload if isinstance(payload, dict) else {"disclosures": payload}
    )
    rows = normalize_congress_disclosures(snapshot_payload, chamber=chamber)
    return ingest_normalized_rows(
        store,
        provider="congress",
        source_id=f"congress:{chamber}",
        source_url=f"{source.base_url}/disclosures",
        payload=snapshot_payload,
        rows=rows,
        instrument_id=instrument_id,
        retrieved_at=retrieved_at,
        ingested_at=ingested_at,
    )


def ingest_congress_csv(
    store: Any,
    text: str,
    *,
    instrument_id: str,
    chamber: str,
    retrieved_at: Any,
    ingested_at: Any,
    source_url: str = "https://disclosures-clerk.house.gov/",
) -> int:
    from trdr.ingest.observations import ingest_normalized_rows

    payload, rows = normalize_congress_csv(text, chamber=chamber)
    return ingest_normalized_rows(
        store,
        provider="congress",
        source_id=f"congress:{chamber}:csv",
        source_url=source_url,
        payload=payload,
        rows=rows,
        instrument_id=instrument_id,
        retrieved_at=retrieved_at,
        ingested_at=ingested_at,
    )
