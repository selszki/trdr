"""SEC Form 4 (insider ownership) source and normalizer.

Form 4 is filed within two business days of the transaction. The XML has no
release timestamp, so availability is conservatively the next UTC midnight of
the supplied filing date. Shares are signed: acquired positive, disposed
negative.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from xml.etree import ElementTree

from trdr.sources._common import (
    TextTransport,
    get_text,
    next_utc_midnight,
    payload_hash,
)
from trdr.sources.edgar import normalize_submissions
from trdr.sources.rate_limit import RateLimiter


@dataclass(frozen=True)
class Form4Filing:
    accession: str
    url: str
    filed_date: date


class Form4Source:
    def __init__(
        self,
        *,
        user_agent: str,
        transport: TextTransport = get_text,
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

    def fetch(self, url: str) -> str:
        if not url.startswith("https://www.sec.gov/"):
            raise ValueError("Form 4 URL must be on https://www.sec.gov/")
        self.rate_limiter.acquire()
        try:
            return self.transport(
                url,
                {"User-Agent": self.user_agent, "Accept": "application/xml"},
                self.timeout,
            )
        except Exception:
            raise RuntimeError("Form 4 fetch failed") from None


def normalize_form4(
    xml_text: str,
    *,
    instrument_id: str,
    filed_date: date,
    source_url: str,
    accession: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return the source payload and signed insider-share observations."""

    if not instrument_id or not source_url:
        raise ValueError("instrument_id and source_url are required")
    if not xml_text.strip():
        raise ValueError("Form 4 XML is empty")
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError:
        raise ValueError("Form 4 is not valid XML") from None
    _strip_namespaces(root)

    symbol = _text(root.find("issuer/issuerTradingSymbol"))
    if not symbol:
        raise ValueError("Form 4 missing issuer trading symbol")
    owner = _text(root.find("reportingOwner/reportingOwnerId/rptOwnerName"))
    if not owner:
        raise ValueError("Form 4 missing reporting owner")
    relationship = root.find("reportingOwner/reportingOwnerRelationship")
    officer_title = _text(relationship.find("officerTitle")) if relationship is not None else None

    payload = {
        "xml": xml_text,
        "accession": accession,
        "issuer_symbol": symbol,
        "reporting_owner": owner,
    }
    snapshot_hash = payload_hash(payload)
    available_at = next_utc_midnight(filed_date.isoformat())

    rows: list[dict[str, Any]] = []
    for transaction in root.findall(".//nonDerivativeTransaction"):
        transaction_date_text = _text(transaction.find("transactionDate/value"))
        if not transaction_date_text:
            raise ValueError("Form 4 transaction missing date")
        try:
            transaction_date = date.fromisoformat(transaction_date_text)
        except ValueError:
            raise ValueError("Form 4 transaction date must be ISO") from None
        code = _text(transaction.find("transactionCoding/transactionCode"))
        if not code:
            raise ValueError("Form 4 transaction missing code")
        shares_text = _text(transaction.find("transactionAmounts/transactionShares/value"))
        if not shares_text:
            raise ValueError("Form 4 transaction missing shares")
        shares = _decimal(shares_text, "shares")
        price_text = _text(
            transaction.find("transactionAmounts/transactionPricePerShare/value")
        )
        price = None if price_text in (None, "") else _decimal(price_text, "price")
        acquired_disposed = _text(
            transaction.find("transactionAmounts/transactionAcquiredDisposedCode/value")
        )
        if acquired_disposed not in ("A", "D"):
            raise ValueError("Form 4 transaction needs an A/D code")
        signed_shares = shares if acquired_disposed == "A" else -shares
        security_title = _text(transaction.find("securityTitle/value")) or "unknown"
        shares_after = _text(
            transaction.find(
                "postTransactionAmounts/sharesOwnedFollowingTransaction/value"
            )
        )
        direct_or_indirect = _text(
            transaction.find("ownershipNature/directOrIndirectOwnership/value")
        )
        identifier = accession or f"{owner}:{transaction_date}:{code}:{shares}"
        rows.append(
            {
                "metric": "insider:shares",
                "value": str(signed_shares),
                "unit": "shares",
                "period_end": transaction_date,
                "published_at": None,
                "available_at": available_at,
                "source_url": source_url,
                "label": "fact",
                "provider": "sec",
                "source_id": f"sec:form4:{identifier}:{snapshot_hash[:16]}",
                "payload_hash": snapshot_hash,
                "metadata": {
                    "instrument_symbol": symbol,
                    "reporting_owner": owner,
                    "officer_title": officer_title or "",
                    "transaction_code": code,
                    "acquired_disposed": acquired_disposed,
                    "price": "" if price is None else str(price),
                    "security_title": security_title,
                    "shares_after": shares_after or "",
                    "direct_or_indirect": direct_or_indirect or "",
                    "filed_date": filed_date.isoformat(),
                },
            }
        )
    if not rows:
        raise ValueError("Form 4 contains no non-derivative transactions")
    return payload, rows


def discover_form4_filings(
    payload: dict[str, Any], *, cik: int | str, limit: int = 50
) -> list[Form4Filing]:
    """Read the submissions index and return recent Form 4/4-A filings."""

    if limit < 1:
        raise ValueError("limit must be positive")
    rows = normalize_submissions(payload, cik=cik, forms=("4", "4/A"))
    filings: list[Form4Filing] = []
    for row in rows[:limit]:
        metadata = row["metadata"]
        filings.append(
            Form4Filing(
                accession=metadata["accession"],
                url=row["source_url"],
                filed_date=date.fromisoformat(metadata["filing_date"]),
            )
        )
    return filings


def ingest_form4_discovery(
    store: Any,
    submissions_source: Any,
    form4_source: Form4Source,
    *,
    cik: int | str,
    instrument_id: str,
    retrieved_at: Any,
    ingested_at: Any,
    limit: int = 50,
) -> int:
    """Discover new Form 4s, fetch each, and store its observations."""

    from trdr.ingest.observations import ingest_normalized_rows

    submissions = submissions_source.fetch(cik)
    filings = discover_form4_filings(submissions, cik=cik, limit=limit)
    processed = 0
    for filing in filings:
        xml = form4_source.fetch(filing.url)
        source_payload, rows = normalize_form4(
            xml,
            instrument_id=instrument_id,
            filed_date=filing.filed_date,
            source_url=filing.url,
            accession=filing.accession,
        )
        processed += ingest_normalized_rows(
            store,
            provider="sec",
            source_id=f"sec:form4:{filing.accession}",
            source_url=filing.url,
            payload=source_payload,
            rows=rows,
            instrument_id=instrument_id,
            retrieved_at=retrieved_at,
            ingested_at=ingested_at,
        )
    return processed


def _strip_namespaces(root: ElementTree.Element) -> None:
    for element in root.iter():
        if "}" in element.tag:
            element.tag = element.tag.split("}", 1)[1]


def _text(element: ElementTree.Element | None) -> str | None:
    if element is None or element.text is None:
        return None
    value = element.text.strip()
    return value or None


def _decimal(value: str, name: str) -> Decimal:
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError):
        raise ValueError(f"Form 4 {name} must be numeric") from None
    if not result.is_finite():
        raise ValueError(f"Form 4 {name} must be finite")
    return result
