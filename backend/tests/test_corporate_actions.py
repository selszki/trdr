from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from trdr.sources.corporate_actions import (
    AlpacaCorporateActionsClient,
    AlpacaCorporateActionsError,
    normalize_corporate_actions,
    to_replay_action,
)


UTC = timezone.utc
NOW = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, headers=None, params=None, timeout=None):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": headers or {},
                "params": dict(params or {}),
            }
        )
        return self.responses.pop(0)


def client(*responses):
    fake = FakeClient(responses)
    return (
        AlpacaCorporateActionsClient("key", "secret", client=fake),
        fake,
    )


def announcement(**overrides):
    payload = {
        "id": "ca-1",
        "ca_type": "dividend",
        "symbol": "AAPL",
        "cusip": "037833100",
        "ex_date": "2024-05-10",
        "record_date": "2024-05-13",
        "payable_date": "2024-05-16",
        "rate": "0.25",
    }
    payload.update(overrides)
    return payload


def test_fetch_paginates_and_sends_credentials():
    source, fake = client(
        FakeResponse(200, {"announcements": [announcement()], "next_page_token": "next"}),
        FakeResponse(200, {"announcements": [announcement(id="ca-2")]}),
    )
    payload = source.fetch(since=date(2024, 5, 1), symbol="AAPL", page_size=50)
    assert len(payload["announcements"]) == 2
    assert fake.calls[0]["url"].endswith("/v2/corporate_actions/announcements")
    assert fake.calls[0]["headers"]["APCA-API-KEY-ID"] == "key"
    assert fake.calls[0]["params"]["ca_types"] == "dividend,split,merger,spin_off"
    assert fake.calls[0]["params"]["since"] == "2024-05-01"
    assert fake.calls[0]["params"]["symbol"] == "AAPL"
    assert fake.calls[1]["params"]["page_token"] == "next"


def test_errors_are_redacted():
    source, _ = client(FakeResponse(401, {}))
    with pytest.raises(AlpacaCorporateActionsError) as error:
        source.fetch()
    assert "status 401" in str(error.value)
    assert "secret" not in str(error.value)


def test_normalize_and_map_to_replay():
    events = normalize_corporate_actions({"announcements": [announcement()]})
    assert events[0].action_type == "dividend"
    assert events[0].rate == Decimal("0.25")
    assert events[0].ex_date == date(2024, 5, 10)

    action = to_replay_action(
        events[0],
        instrument_id="AAPL",
        effective_at=NOW,
        available_at=NOW,
        ingested_at=NOW,
        published_at=NOW,
    )
    assert action.kind == "dividend"
    assert action.amount == Decimal("0.25")

    split = normalize_corporate_actions(
        {"announcements": [announcement(ca_type="split", old_rate="1", new_rate="4")]}
    )[0]
    split_action = to_replay_action(
        split,
        instrument_id="AAPL",
        effective_at=NOW,
        available_at=NOW,
        ingested_at=NOW,
        published_at=NOW,
    )
    assert split_action.kind == "split"
    assert split_action.amount == Decimal("4")


def test_unsupported_actions_and_bad_inputs_fail_closed():
    with pytest.raises(ValueError, match="id and symbol"):
        normalize_corporate_actions({"announcements": [{"id": "x"}]})
    merger = normalize_corporate_actions(
        {"announcements": [announcement(ca_type="merger")]}
    )[0]
    with pytest.raises(ValueError, match="unsupported"):
        to_replay_action(
            merger,
            instrument_id="AAPL",
            effective_at=NOW,
            available_at=NOW,
            ingested_at=NOW,
            published_at=NOW,
        )
    source, _ = client()
    with pytest.raises(ValueError, match="page_size"):
        source.fetch(page_size=0)
