"""SEC Form 13F information-table source and normalizer.

13F values are reported in thousands of US dollars. Each holding produces a
shares observation and a value observation, dated by the filing date.
"""

from __future__ import annotations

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
from trdr.sources.rate_limit import RateLimiter


class Form13FSource:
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
            raise ValueError("Form 13F URL must be on https://www.sec.gov/")
        self.rate_limiter.acquire()
        try:
            return self.transport(
                url,
                {"User-Agent": self.user_agent, "Accept": "application/xml"},
                self.timeout,
            )
        except Exception:
            raise RuntimeError("Form 13F fetch failed") from None


def normalize_form13f(
    xml_text: str,
    *,
    instrument_id: str,
    filed_date: date,
    period_end: date,
    source_url: str,
    accession: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not instrument_id or not source_url:
        raise ValueError("instrument_id and source_url are required")
    if not xml_text.strip():
        raise ValueError("Form 13F XML is empty")
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError:
        raise ValueError("Form 13F is not valid XML") from None
    _strip_namespaces(root)

    payload = {
        "xml": xml_text,
        "accession": accession,
        "filed_date": filed_date.isoformat(),
        "period_end": period_end.isoformat(),
    }
    snapshot_hash = payload_hash(payload)
    available_at = next_utc_midnight(filed_date.isoformat())

    rows: list[dict[str, Any]] = []
    for holding in root.findall(".//infoTable"):
        issuer = _text(holding.find("nameOfIssuer"))
        cusip = _text(holding.find("cusip"))
        if not issuer or not cusip:
            raise ValueError("Form 13F holding missing issuer or cusip")
        value_text = _text(holding.find("value"))
        shares_text = _text(holding.find("shrsOrPrnAmt/sshPrnamt"))
        if value_text is None or shares_text is None:
            raise ValueError("Form 13F holding missing value or shares")
        value = _decimal(value_text, "value")
        shares = _decimal(shares_text, "shares")
        if value < 0 or shares < 0:
            raise ValueError("Form 13F value and shares must not be negative")
        metadata = {
            "issuer": issuer,
            "cusip": cusip,
            "title_of_class": _text(holding.find("titleOfClass")) or "unknown",
            "investment_discretion": _text(holding.find("investmentDiscretion")) or "",
            "voting_sole": _text(holding.find("votingAuthority/sole")) or "",
            "filed_date": filed_date.isoformat(),
            "period_end": period_end.isoformat(),
        }
        for suffix, metric, unit, amount in (
            ("shares", "13f:shares", "shares", shares),
            ("value", "13f:value_usd", "USD", value * Decimal("1000")),
        ):
            rows.append(
                {
                    "metric": metric,
                    "value": str(amount),
                    "unit": unit,
                    "period_end": period_end,
                    "published_at": None,
                    "available_at": available_at,
                    "source_url": source_url,
                    "label": "fact",
                    "provider": "sec",
                    "source_id": (
                        f"sec:13f:{accession or cusip}:{snapshot_hash[:16]}:{suffix}"
                    ),
                    "payload_hash": snapshot_hash,
                    "metadata": metadata,
                }
            )
    if not rows:
        raise ValueError("Form 13F contains no holdings")
    return payload, rows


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
        raise ValueError(f"Form 13F {name} must be numeric") from None
    if not result.is_finite():
        raise ValueError(f"Form 13F {name} must be finite")
    return result
