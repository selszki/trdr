from datetime import datetime, timezone

import pytest

from trdr.sources.congress import normalize_congress_disclosures
from trdr.sources.edgar import (
    SecFullTextSearchSource,
    SecSubmissionsSource,
    discover_filings,
    normalize_full_text_search,
    normalize_submissions,
    submissions_url,
)
from trdr.sources.reddit import RedditSource, normalize_reddit_listing


UTC = timezone.utc


def reddit_payload():
    return {
        "data": {
            "children": [
                {
                    "data": {
                        "id": "abc",
                        "title": "AAPL to the moon",
                        "created_utc": 1767571200.0,
                        "author": "u1",
                        "score": 10,
                        "num_comments": 2,
                        "permalink": "/r/test/comments/abc/x/",
                    }
                },
                {
                    "data": {
                        "id": "def",
                        "title": "Second post",
                        "created_utc": 1767571200.0,
                    }
                },
            ]
        }
    }


def test_reddit_posts_become_mention_observations():
    rows = normalize_reddit_listing(reddit_payload(), subreddit="wallstreetbets")
    assert len(rows) == 2
    row = rows[0]
    assert row["metric"] == "reddit:mentions"
    assert row["value"] == "1"
    assert row["available_at"] == datetime(2026, 1, 5, tzinfo=UTC)
    assert row["metadata"]["title"] == "AAPL to the moon"
    assert row["source_url"].startswith("https://www.reddit.com/r/test/")
    assert "wallstreetbets" in row["source_id"]


def test_reddit_missing_fields_fail_closed():
    broken = reddit_payload()
    del broken["data"]["children"][0]["data"]["created_utc"]
    with pytest.raises(ValueError, match="created_utc"):
        normalize_reddit_listing(broken, subreddit="wallstreetbets")


def test_reddit_source_uses_a_user_agent_and_redacts_errors():
    requests = []

    def transport(url, headers, timeout):
        requests.append((url, headers))
        return reddit_payload()

    source = RedditSource(user_agent="trdr test contact@example.org", transport=transport)
    assert source.fetch("wallstreetbets", limit=50) == reddit_payload()
    assert requests[0][1]["User-Agent"] == "trdr test contact@example.org"
    assert "limit=50" in requests[0][0]

    def failing(url, headers, timeout):
        raise RuntimeError(url)

    source = RedditSource(user_agent="trdr test contact@example.org", transport=failing)
    with pytest.raises(RuntimeError, match="Reddit listing fetch failed"):
        source.fetch("wallstreetbets")


def test_congress_disclosures_are_dated_by_disclosure_availability():
    payload = {
        "disclosures": [
            {
                "id": "d1",
                "member": "Jane Doe",
                "ticker": "aapl",
                "transaction_date": "2025-12-01",
                "disclosure_date": "2026-01-05",
                "amount_low": "1001",
                "amount_high": "15000",
            }
        ]
    }
    rows = normalize_congress_disclosures(payload, chamber="senate")
    assert len(rows) == 1
    row = rows[0]
    assert row["available_at"] == datetime(2026, 1, 6, tzinfo=UTC)
    assert row["period_end"].isoformat() == "2025-12-01"
    assert row["metadata"]["ticker"] == "AAPL"
    assert row["metadata"]["lag_days"] == "35"
    assert row["metadata"]["chamber"] == "senate"


def test_congress_bad_records_fail_closed():
    with pytest.raises(ValueError, match="missing ticker"):
        normalize_congress_disclosures(
            [{"member": "A", "transaction_date": "2025-01-01", "disclosure_date": "2025-02-01"}]
        )
    with pytest.raises(ValueError, match="chamber"):
        normalize_congress_disclosures([], chamber="parliament")


def submissions_payload():
    return {
        "cik": 123456,
        "filings": {
            "recent": {
                "accessionNumber": ["0000123456-24-000001", "0000123456-24-000002"],
                "form": ["10-Q", "8-K"],
                "filingDate": ["2024-05-01", "2024-05-02"],
                "primaryDocument": ["q1.htm", "8k.htm"],
            }
        },
    }


def test_submissions_become_filing_observations_and_can_be_filtered():
    rows = normalize_submissions(submissions_payload(), cik=123456, forms=("8-K",))
    assert len(rows) == 1
    row = rows[0]
    assert row["metric"] == "sec:filing"
    assert row["metadata"]["form"] == "8-K"
    assert row["available_at"] == datetime(2024, 5, 3, tzinfo=UTC)
    assert "000012345624000002" in row["source_url"]


def test_discover_filings_supports_any_form():
    filings = discover_filings(submissions_payload(), cik=123456, forms=("8-K",))
    assert len(filings) == 1
    assert filings[0].form == "8-K"
    assert filings[0].filed_date.isoformat() == "2024-05-02"


def fulltext_payload():
    return {
        "hits": {
            "hits": [
                {
                    "_id": "0000123456-24-000001:doc.htm",
                    "_source": {
                        "adsh": "0000123456-24-000001",
                        "file_date": "2024-05-01",
                        "form": "8-K",
                        "display_names": ["Example Co"],
                        "ciks": ["0000123456"],
                    },
                }
            ]
        }
    }


def test_full_text_hits_become_filing_observations():
    rows = normalize_full_text_search(fulltext_payload(), query="liquidity")
    assert len(rows) == 1
    row = rows[0]
    assert row["metric"] == "sec:full_text_hit"
    assert row["available_at"] == datetime(2024, 5, 2, tzinfo=UTC)
    assert row["metadata"]["form"] == "8-K"
    assert row["metadata"]["display_names"] == "Example Co"
    assert "q=liquidity" in row["source_url"]


def test_full_text_source_and_validation():
    requests = []

    def transport(url, headers, timeout):
        requests.append((url, headers))
        return fulltext_payload()

    source = SecFullTextSearchSource(
        user_agent="trdr test contact@example.org", transport=transport
    )
    assert source.fetch("liquidity") == fulltext_payload()
    assert requests[0][1]["User-Agent"] == "trdr test contact@example.org"

    with pytest.raises(ValueError, match="file_date"):
        normalize_full_text_search(
            {"hits": {"hits": [{"_source": {"adsh": "x"}}]}}, query="x"
        )


def test_submissions_url_zero_pads_and_source_redacts_errors():
    assert submissions_url(123456).endswith("CIK0000123456.json")
    requests = []

    def transport(url, headers, timeout):
        requests.append((url, headers))
        return submissions_payload()

    source = SecSubmissionsSource(
        user_agent="trdr test contact@example.org", transport=transport
    )
    assert source.fetch(123456) == submissions_payload()
    assert requests[0][1]["User-Agent"] == "trdr test contact@example.org"

    def failing(url, headers, timeout):
        raise RuntimeError(url)

    source = SecSubmissionsSource(
        user_agent="trdr test contact@example.org", transport=failing
    )
    with pytest.raises(RuntimeError, match="SEC submissions fetch failed"):
        source.fetch(123456)
