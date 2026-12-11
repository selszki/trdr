from datetime import date, datetime, timezone

import pytest

from trdr.sources._common import payload_hash
from trdr.sources.form13f import Form13FSource, normalize_form13f


UTC = timezone.utc

FORM13F = """<?xml version="1.0"?>
<informationTable>
  <infoTable>
    <nameOfIssuer>Apple Inc.</nameOfIssuer>
    <titleOfClass>COM</titleOfClass>
    <cusip>037833100</cusip>
    <value>150000</value>
    <shrsOrPrnAmt><sshPrnamt>1000</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>
    <investmentDiscretion>SOLE</investmentDiscretion>
    <votingAuthority><sole>1000</sole></votingAuthority>
  </infoTable>
</informationTable>
"""

SEC_URL = "https://www.sec.gov/Archives/edgar/data/1/form13f.xml"


def test_form13f_holdings_become_share_and_value_observations():
    payload, rows = normalize_form13f(
        FORM13F,
        instrument_id="FUND:1",
        filed_date=date(2024, 5, 2),
        period_end=date(2024, 3, 31),
        source_url=SEC_URL,
        accession="0001",
    )
    assert len(rows) == 2
    assert [row["metric"] for row in rows] == ["13f:shares", "13f:value_usd"]
    assert rows[0]["value"] == "1000"
    assert rows[1]["value"] == "150000000"
    assert rows[0]["available_at"] == datetime(2024, 5, 3, tzinfo=UTC)
    assert rows[0]["metadata"]["cusip"] == "037833100"
    assert {row["payload_hash"] for row in rows} == {payload_hash(payload)}


def test_form13f_missing_fields_fail_closed():
    with pytest.raises(ValueError, match="issuer"):
        normalize_form13f(
            FORM13F.replace("<nameOfIssuer>Apple Inc.</nameOfIssuer>", ""),
            instrument_id="FUND:1",
            filed_date=date(2024, 5, 2),
            period_end=date(2024, 3, 31),
            source_url=SEC_URL,
        )
    empty = "<informationTable></informationTable>"
    with pytest.raises(ValueError, match="no holdings"):
        normalize_form13f(
            empty,
            instrument_id="FUND:1",
            filed_date=date(2024, 5, 2),
            period_end=date(2024, 3, 31),
            source_url=SEC_URL,
        )


def test_form13f_source_uses_a_user_agent_and_redacts_errors():
    requests = []

    def transport(url, headers, timeout):
        requests.append((url, headers))
        return FORM13F

    source = Form13FSource(
        user_agent="trdr test contact@example.org", transport=transport
    )
    assert source.fetch(SEC_URL) == FORM13F
    assert requests[0][1]["User-Agent"] == "trdr test contact@example.org"

    with pytest.raises(ValueError, match="sec.gov"):
        source.fetch("https://example.test/form13f.xml")

    def failing(url, headers, timeout):
        raise RuntimeError(url)

    source = Form13FSource(
        user_agent="trdr test contact@example.org", transport=failing
    )
    with pytest.raises(RuntimeError, match="Form 13F fetch failed"):
        source.fetch(SEC_URL)
