from datetime import date, datetime, timezone

import pytest

from trdr.sources._common import payload_hash
from trdr.sources.form4 import Form4Source, normalize_form4


UTC = timezone.utc

FORM4 = """<?xml version="1.0"?>
<ownershipDocument>
  <periodOfReport>2024-05-01</periodOfReport>
  <issuer>
    <issuerCik>0000320193</issuerCik>
    <issuerTradingSymbol>AAPL</issuerTradingSymbol>
  </issuer>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>DOE JANE</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><officerTitle>CFO</officerTitle></reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>2024-05-01</value></transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>1000</value></transactionShares>
        <transactionPricePerShare><value>170.5</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
      <postTransactionAmounts><sharesOwnedFollowingTransaction><value>5000</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
      <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature>
    </nonDerivativeTransaction>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>2024-05-01</value></transactionDate>
      <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>500</value></transactionShares>
        <transactionPricePerShare><value>171</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>
"""

SEC_URL = "https://www.sec.gov/Archives/edgar/data/320193/form4.xml"


def test_form4_becomes_signed_insider_share_observations():
    payload, rows = normalize_form4(
        FORM4,
        instrument_id="AAPL",
        filed_date=date(2024, 5, 2),
        source_url=SEC_URL,
        accession="0000320193-24-000001",
    )
    assert len(rows) == 2
    assert [row["value"] for row in rows] == ["1000", "-500"]
    assert rows[0]["available_at"] == datetime(2024, 5, 3, tzinfo=UTC)
    assert rows[0]["metadata"]["reporting_owner"] == "DOE JANE"
    assert rows[0]["metadata"]["transaction_code"] == "P"
    assert rows[0]["metadata"]["price"] == "170.5"
    assert rows[0]["payload_hash"] == payload_hash(payload)


def test_form4_missing_issuer_or_transactions_fail_closed():
    with pytest.raises(ValueError, match="trading symbol"):
        normalize_form4(
            FORM4.replace("<issuerTradingSymbol>AAPL</issuerTradingSymbol>", ""),
            instrument_id="AAPL",
            filed_date=date(2024, 5, 2),
            source_url=SEC_URL,
        )
    empty = """<?xml version="1.0"?><ownershipDocument>
        <issuer><issuerTradingSymbol>AAPL</issuerTradingSymbol></issuer>
        <reportingOwner><reportingOwnerId><rptOwnerName>DOE</rptOwnerName></reportingOwnerId></reportingOwner>
        </ownershipDocument>"""
    with pytest.raises(ValueError, match="no non-derivative"):
        normalize_form4(
            empty,
            instrument_id="AAPL",
            filed_date=date(2024, 5, 2),
            source_url=SEC_URL,
        )


def test_form4_source_fetches_with_a_user_agent_and_redacts_errors():
    requests = []

    def transport(url, headers, timeout):
        requests.append((url, headers))
        return FORM4

    source = Form4Source(
        user_agent="trdr test contact@example.org", transport=transport
    )
    assert source.fetch(SEC_URL) == FORM4
    assert requests[0][1]["User-Agent"] == "trdr test contact@example.org"

    with pytest.raises(ValueError, match="sec.gov"):
        source.fetch("https://example.test/form4.xml")

    def failing(url, headers, timeout):
        raise RuntimeError(url)

    source = Form4Source(
        user_agent="trdr test contact@example.org", transport=failing
    )
    with pytest.raises(RuntimeError, match="Form 4 fetch failed"):
        source.fetch(SEC_URL)
