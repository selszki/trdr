"""SEC EDGAR Company Facts source.

Shape: facts[taxonomy][tag].units[unit][] with end, val, accn, form,
filed and sometimes start, fy, fp, frame. See the SEC EDGAR API docs.
"""

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from trdr.sources._common import JsonTransport, get_json, next_utc_midnight, payload_hash
from trdr.sources.rate_limit import RateLimiter


def companyfacts_url(cik: int | str) -> str:
    try:
        cik_number = int(cik)
    except (TypeError, ValueError) as exc:
        raise ValueError("cik must be a positive integer") from exc
    if cik_number < 1 or cik_number > 9_999_999_999:
        raise ValueError("cik must be a positive ten-digit-or-shorter integer")
    return f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik_number:010d}.json"


def normalize_companyfacts(
    payload: dict[str, Any], *, taxonomy: str, tag: str, unit: str
) -> list[dict[str, Any]]:
    """Normalize one concept/unit, preserving every filing and amendment.

    The filed date gives no release time, so published_at remains unknown.
    `available_at` is conservatively the next UTC midnight. The caller must
    separately track ingestion time and not infer that a historical download
    proves historical possession of the data.
    """
    cik = int(payload["cik"])
    url = companyfacts_url(cik)
    concept = payload["facts"][taxonomy][tag]
    records = concept["units"][unit]
    if not isinstance(records, list):
        raise ValueError("SEC concept units must contain an array")
    snapshot_hash = payload_hash(payload)

    normalized: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("SEC fact must be an object")
        for field in ("filed", "end", "accn", "val"):
            if field not in record:
                raise ValueError(f"SEC fact missing {field}")
        filed_date = record["filed"]
        period_end = date.fromisoformat(record["end"])
        try:
            value = Decimal(str(record["val"]))
        except InvalidOperation as exc:
            raise ValueError("SEC fact has a non-numeric val") from exc
        if not value.is_finite():
            raise ValueError("SEC fact has a non-finite val")
        record_hash = payload_hash(record)
        # Different filings, periods, or changed values remain distinct.
        source_id = f"sec:{cik:010d}:{taxonomy}:{tag}:{unit}:{record['accn']}:{record_hash[:16]}"
        raw_metadata = {
            "cik": f"{cik:010d}",
            "entity_name": payload.get("entityName"),
            "taxonomy": taxonomy,
            "tag": tag,
            "concept_label": concept.get("label"),
            "accession": record["accn"],
            "filed_date": filed_date,
            "form": record.get("form"),
            "period_start": record.get("start"),
            "fiscal_year": record.get("fy"),
            "fiscal_period": record.get("fp"),
            "frame": record.get("frame"),
        }
        metadata = {key: str(value) for key, value in raw_metadata.items() if value is not None}
        normalized.append(
            {
                "metric": f"{taxonomy}:{tag}",
                "value": str(value),
                "unit": unit,
                "period_end": period_end,
                "published_at": None,
                "available_at": next_utc_midnight(filed_date),
                "source_url": url,
                "label": "fact",
                "provider": "sec",
                "source_id": source_id,
                "payload_hash": snapshot_hash,
                "metadata": metadata,
            }
        )
    return normalized


class SecCompanyFactsSource:
    """Optional HTTP source; callers choose rate limiting and retry policy."""

    def __init__(
        self,
        *,
        user_agent: str,
        transport: JsonTransport = get_json,
        timeout: float = 15.0,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        if not user_agent or not user_agent.strip():
            raise ValueError("user_agent must identify the application and contact")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.user_agent = user_agent
        self.transport = transport
        self.timeout = timeout
        # SEC fair access is <= 10 requests/second; leave headroom.
        self.rate_limiter = rate_limiter or RateLimiter(9.0)

    def fetch(self, cik: int | str) -> dict[str, Any]:
        url = companyfacts_url(cik)
        self.rate_limiter.acquire()
        try:
            return self.transport(url, {"User-Agent": self.user_agent, "Accept": "application/json"}, self.timeout)
        except Exception:
            # Do not accidentally log full provider URLs or response bodies.
            raise RuntimeError("SEC Company Facts fetch failed") from None

    def observations(self, cik: int | str, *, taxonomy: str, tag: str, unit: str) -> list[dict[str, Any]]:
        return normalize_companyfacts(self.fetch(cik), taxonomy=taxonomy, tag=tag, unit=unit)
