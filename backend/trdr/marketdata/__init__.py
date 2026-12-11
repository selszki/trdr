"""Market-data adapters and point-in-time bar storage."""

from trdr.marketdata.alpaca import (
    AlpacaDataClient,
    AlpacaError,
    Bar,
    normalize_bars,
)
from trdr.marketdata.ingest import ingest_bars
from trdr.marketdata.store import BarStore, bar_hash

__all__ = [
    "AlpacaDataClient",
    "AlpacaError",
    "Bar",
    "BarStore",
    "bar_hash",
    "ingest_bars",
    "normalize_bars",
]
