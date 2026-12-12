from datetime import datetime, timezone
from decimal import Decimal

import pytest

from trdr.marketdata.alpaca import (
    AlpacaDataClient,
    AlpacaError,
    normalize_bars,
)


UTC = timezone.utc
START = datetime(2026, 1, 5, 14, 30, tzinfo=UTC)
END = datetime(2026, 1, 5, 21, 0, tzinfo=UTC)


def record(minute: int, close: str = "100.50") -> dict:
    return {
        "t": f"2026-01-05T14:{minute:02d}:00Z",
        "o": "100.00",
        "h": "101.00",
        "l": "99.50",
        "c": close,
        "v": "1200",
        "n": 42,
        "vw": "100.25",
    }


class FakeResponse:
    def __init__(self, status_code: int, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, headers=None, params=None, timeout=None):
        self.calls.append({"url": url, "headers": headers, "params": dict(params or {})})
        return self.responses.pop(0)


def client_with(*responses) -> tuple[AlpacaDataClient, FakeClient]:
    fake = FakeClient(responses)
    return (
        AlpacaDataClient("key", "secret", client=fake),
        fake,
    )


def test_fetch_bars_sends_credentials_and_follows_page_tokens():
    client, fake = client_with(
        FakeResponse(200, {"bars": {"AAPL": [record(30)]}, "next_page_token": "next"}),
        FakeResponse(200, {"bars": {"AAPL": [record(31)]}}),
    )
    payload = client.fetch_bars("AAPL", start=START, end=END)

    assert [bar["c"] for bar in payload["bars"]] == ["100.50", "100.50"]
    assert fake.calls[0]["headers"]["APCA-API-KEY-ID"] == "key"
    assert fake.calls[0]["headers"]["APCA-API-SECRET-KEY"] == "secret"
    assert fake.calls[0]["params"]["start"] == "2026-01-05T14:30:00Z"
    assert fake.calls[0]["params"]["feed"] == "iex"
    assert "page_token" not in fake.calls[0]["params"]
    assert fake.calls[1]["params"]["page_token"] == "next"


def test_fetch_bars_raises_redacted_error_on_rate_limit():
    client, _ = client_with(FakeResponse(429, {}))
    with pytest.raises(AlpacaError, match="rate limited"):
        client.fetch_bars("AAPL", start=START, end=END)


def test_fetch_bars_raises_redacted_error_on_server_failure():
    client, _ = client_with(FakeResponse(500, {}))
    with pytest.raises(AlpacaError, match="status 500"):
        client.fetch_bars("AAPL", start=START, end=END)


def test_fetch_bars_rejects_a_bad_window():
    client, _ = client_with()
    with pytest.raises(ValueError, match="after start"):
        client.fetch_bars("AAPL", start=END, end=START)
    with pytest.raises(ValueError, match="timezone-aware"):
        client.fetch_bars("AAPL", start=datetime(2026, 1, 5), end=END)


def test_normalize_bars_parses_decimals_and_sorts_by_time():
    payload = {"bars": [record(31), record(30)]}
    bars = normalize_bars(
        payload, instrument_id="AAPL", symbol="AAPL", timeframe="1Min", feed="iex"
    )
    assert [bar.market_at.minute for bar in bars] == [30, 31]
    assert bars[0].open == Decimal("100.00")
    assert bars[0].close == Decimal("100.50")
    assert bars[0].volume == Decimal("1200")
    assert bars[0].trade_count == 42
    assert bars[0].vwap == Decimal("100.25")
    assert bars[0].market_at.tzinfo is not None


def test_normalize_bars_keeps_the_last_print_for_a_duplicate_time():
    payload = {"bars": [record(30, "100.00"), record(30, "101.00")]}
    bars = normalize_bars(
        payload, instrument_id="AAPL", symbol="AAPL", timeframe="1Min", feed="iex"
    )
    assert len(bars) == 1
    assert bars[0].close == Decimal("101.00")


def test_normalize_bars_accepts_symbol_keyed_mapping():
    payload = {"bars": {"AAPL": [record(30)]}}
    bars = normalize_bars(
        payload, instrument_id="AAPL", symbol="AAPL", timeframe="1Min", feed="iex"
    )
    assert len(bars) == 1


def test_normalize_bars_rejects_inconsistent_ohlc():
    bad = record(30)
    bad["h"] = "98.00"
    with pytest.raises(ValueError, match="inconsistent OHLC"):
        normalize_bars(
            {"bars": [bad]},
            instrument_id="AAPL",
            symbol="AAPL",
            timeframe="1Min",
            feed="iex",
        )


def test_normalize_bars_rejects_missing_field():
    bad = record(30)
    del bad["c"]
    with pytest.raises(ValueError, match="missing c"):
        normalize_bars(
            {"bars": [bad]},
            instrument_id="AAPL",
            symbol="AAPL",
            timeframe="1Min",
            feed="iex",
        )


def test_normalize_bars_rejects_naive_timestamp():
    bad = record(30)
    bad["t"] = "2026-01-05T14:30:00"
    with pytest.raises(ValueError, match="timezone"):
        normalize_bars(
            {"bars": [bad]},
            instrument_id="AAPL",
            symbol="AAPL",
            timeframe="1Min",
            feed="iex",
        )
