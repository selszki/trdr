"""Alpaca market-data adapter for historical bars.

Speaks the Alpaca Data API over an injectable httpx client so tests never touch
the network and no SDK version needs pinning. Provider timestamps are parsed to
UTC; prices and volumes stay exact ``Decimal`` values with the feed recorded on
every bar.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx


DEFAULT_BASE_URL = "https://data.alpaca.markets"


class AlpacaError(RuntimeError):
    """A redacted market-data failure (never includes credentials)."""


@dataclass(frozen=True)
class Bar:
    instrument_id: str
    symbol: str
    timeframe: str
    feed: str
    market_at: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    trade_count: int | None = None
    vwap: Decimal | None = None


class AlpacaDataClient:
    """Minimal read-only client for the Alpaca stock-bars endpoint."""

    def __init__(
        self,
        key_id: str,
        secret_key: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        client: httpx.Client | None = None,
        timeout: float = 15.0,
    ):
        if not key_id or not secret_key:
            raise ValueError("Alpaca key_id and secret_key are required")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self._key_id = key_id
        self._secret_key = secret_key
        self._base_url = base_url.rstrip("/")
        self._client = client
        self._timeout = timeout

    def fetch_bars(
        self,
        symbol: str,
        *,
        timeframe: str = "1Min",
        start: datetime,
        end: datetime,
        feed: str = "iex",
        adjustment: str = "raw",
        limit: int = 10_000,
        max_pages: int = 100,
    ) -> dict[str, Any]:
        """Fetch every bar in ``[start, end]``, following page tokens."""

        if not symbol:
            raise ValueError("symbol must be non-empty")
        if not timeframe:
            raise ValueError("timeframe must be non-empty")
        _require_aware(start, "start")
        _require_aware(end, "end")
        if end <= start:
            raise ValueError("end must be after start")
        if not 1 <= limit <= 10_000:
            raise ValueError("limit must be between 1 and 10000")
        if max_pages < 1:
            raise ValueError("max_pages must be at least 1")

        headers = {
            "APCA-API-KEY-ID": self._key_id,
            "APCA-API-SECRET-KEY": self._secret_key,
            "Accept": "application/json",
        }
        params: dict[str, Any] = {
            "timeframe": timeframe,
            "start": _isoformat(start),
            "end": _isoformat(end),
            "feed": feed,
            "adjustment": adjustment,
            "limit": limit,
        }
        url = f"{self._base_url}/v2/stocks/{symbol}/bars"
        collected: list[Any] = []
        token: str | None = None

        for _ in range(max_pages):
            page_params = dict(params)
            if token is not None:
                page_params["page_token"] = token
            payload = self._get_json(url, headers, page_params)
            page = _page_bars(payload, symbol)
            collected.extend(page)
            token = payload.get("next_page_token")
            if not token:
                break
        else:
            raise AlpacaError("bar pagination exceeded max_pages")

        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "feed": feed,
            "bars": collected,
        }

    def _get_json(
        self, url: str, headers: dict[str, str], params: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            if self._client is not None:
                response = self._client.get(
                    url, headers=headers, params=params, timeout=self._timeout
                )
            else:
                response = httpx.get(
                    url, headers=headers, params=params, timeout=self._timeout
                )
        except httpx.HTTPError:
            raise AlpacaError("Alpaca bar fetch failed") from None
        if response.status_code == 429:
            raise AlpacaError("Alpaca rate limited the bar request")
        if response.status_code >= 400:
            raise AlpacaError(
                f"Alpaca bar fetch failed with status {response.status_code}"
            )
        try:
            payload = response.json()
        except ValueError:
            raise AlpacaError("Alpaca returned a non-JSON response") from None
        if not isinstance(payload, dict):
            raise AlpacaError("Alpaca returned an unexpected payload")
        return payload


def normalize_bars(
    payload: dict[str, Any],
    *,
    instrument_id: str,
    symbol: str,
    timeframe: str,
    feed: str,
) -> list[Bar]:
    """Turn a raw bar payload into validated, chronologically deduped bars."""

    if not instrument_id:
        raise ValueError("instrument_id must be non-empty")
    records = payload.get("bars")
    if isinstance(records, dict):
        records = records.get(symbol, [])
    if not isinstance(records, list):
        raise ValueError("payload bars must be a list or a symbol-keyed mapping")

    by_time: dict[datetime, Bar] = {}
    for record in records:
        bar = _normalize_bar(
            record,
            instrument_id=instrument_id,
            symbol=symbol,
            timeframe=timeframe,
            feed=feed,
        )
        by_time[bar.market_at] = bar
    return [by_time[key] for key in sorted(by_time)]


def _normalize_bar(
    record: Any, *, instrument_id: str, symbol: str, timeframe: str, feed: str
) -> Bar:
    if not isinstance(record, dict):
        raise ValueError("bar record must be an object")
    market_at = _parse_time(record.get("t"))
    open_ = _decimal(record, "o")
    high = _decimal(record, "h")
    low = _decimal(record, "l")
    close = _decimal(record, "c")
    volume = _decimal(record, "v")
    if volume < 0:
        raise ValueError("bar volume must not be negative")
    if not (low <= min(open_, close) and high >= max(open_, close) and low <= high):
        raise ValueError("inconsistent OHLC values in bar")

    trade_count = record.get("n")
    if trade_count is not None:
        if isinstance(trade_count, bool) or not isinstance(trade_count, int):
            raise ValueError("bar trade count must be an integer")
        if trade_count < 0:
            raise ValueError("bar trade count must not be negative")

    vwap = record.get("vw")
    vwap_value = None if vwap is None else _as_decimal(vwap, "vw")

    return Bar(
        instrument_id=instrument_id,
        symbol=symbol,
        timeframe=timeframe,
        feed=feed,
        market_at=market_at,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=volume,
        trade_count=trade_count,
        vwap=vwap_value,
    )


def _decimal(record: dict[str, Any], key: str) -> Decimal:
    if key not in record:
        raise ValueError(f"bar record missing {key}")
    return _as_decimal(record[key], key)


def _as_decimal(value: Any, name: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"bar {name} must be a number")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"bar {name} must be a decimal number") from None
    if not result.is_finite():
        raise ValueError(f"bar {name} must be finite")
    return result


def _parse_time(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError("bar timestamp must be a string")
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        raise ValueError("bar timestamp is not ISO 8601") from None
    if parsed.utcoffset() is None:
        raise ValueError("bar timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def _page_bars(payload: dict[str, Any], symbol: str) -> list[Any]:
    bars = payload.get("bars")
    if bars is None:
        return []
    if isinstance(bars, dict):
        page = bars.get(symbol, [])
    else:
        page = bars
    if not isinstance(page, list):
        raise AlpacaError("Alpaca returned an unexpected bars payload")
    return page


def _isoformat(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _require_aware(value: datetime, name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime")
    if value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
