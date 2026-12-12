"""Ingestion orchestration for market bars."""

from __future__ import annotations

from datetime import datetime

from trdr.marketdata.alpaca import AlpacaDataClient, normalize_bars
from trdr.marketdata.store import BarStore


def ingest_bars(
    client: AlpacaDataClient,
    store: BarStore,
    *,
    instrument_id: str,
    symbol: str,
    timeframe: str,
    feed: str,
    start: datetime,
    end: datetime,
    ingested_at: datetime,
) -> int:
    """Fetch, validate and store bars for one instrument. Returns rows inserted."""

    payload = client.fetch_bars(
        symbol,
        timeframe=timeframe,
        start=start,
        end=end,
        feed=feed,
    )
    bars = normalize_bars(
        payload,
        instrument_id=instrument_id,
        symbol=symbol,
        timeframe=timeframe,
        feed=feed,
    )
    return store.add_bars(bars, ingested_at)
