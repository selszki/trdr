"""Congressional disclosure normalizer.

Disclosures lag the transaction by weeks; ``available_at`` is therefore the
disclosure date, not the transaction date, and the metadata records the gap.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from trdr.sources._common import next_utc_midnight, payload_hash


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
