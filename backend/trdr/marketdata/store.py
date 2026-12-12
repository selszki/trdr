"""Point-in-time storage for market bars."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Sequence

from psycopg import Connection

from trdr.marketdata.alpaca import Bar


class BarStore:
    """Append-only bar storage with point-in-time reads."""

    def __init__(self, conn: Connection):
        self.conn = conn

    def add_bars(self, bars: Sequence[Bar], ingested_at: datetime) -> int:
        """Insert bars, keeping revised payloads as distinct rows.

        Returns the number of newly inserted rows. Re-ingesting an identical
        payload is a no-op.
        """

        _require_aware(ingested_at, "ingested_at")
        inserted = 0
        for bar in bars:
            row = self.conn.execute(
                """INSERT INTO bars
                   (instrument_id, symbol, timeframe, feed, market_at, open, high, low,
                    close, volume, trade_count, vwap, ingested_at, payload_hash)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (instrument_id, timeframe, feed, market_at, payload_hash)
                   DO NOTHING
                   RETURNING id""",
                (
                    bar.instrument_id,
                    bar.symbol,
                    bar.timeframe,
                    bar.feed,
                    bar.market_at,
                    bar.open,
                    bar.high,
                    bar.low,
                    bar.close,
                    bar.volume,
                    bar.trade_count,
                    bar.vwap,
                    ingested_at,
                    bar_hash(bar),
                ),
            ).fetchone()
            if row is not None:
                inserted += 1
        return inserted

    def as_of(
        self,
        instrument_id: str,
        *,
        timeframe: str,
        feed: str,
        as_of: datetime,
    ) -> list[Bar]:
        """Bars known by ``as_of``, latest ingested revision per market time."""

        _require_aware(as_of, "as_of")
        rows = self.conn.execute(
            """SELECT instrument_id, symbol, timeframe, feed, market_at, open, high, low,
                      close, volume, trade_count, vwap
               FROM bars
               WHERE instrument_id = %s AND timeframe = %s AND feed = %s
                 AND market_at <= %s AND ingested_at <= %s
               ORDER BY market_at, ingested_at DESC, id DESC""",
            (instrument_id, timeframe, feed, as_of, as_of),
        ).fetchall()
        seen: set[datetime] = set()
        result: list[Bar] = []
        for row in rows:
            if row[4] in seen:
                continue
            seen.add(row[4])
            result.append(
                Bar(
                    instrument_id=row[0],
                    symbol=row[1],
                    timeframe=row[2],
                    feed=row[3],
                    market_at=row[4],
                    open=row[5],
                    high=row[6],
                    low=row[7],
                    close=row[8],
                    volume=row[9],
                    trade_count=row[10],
                    vwap=row[11],
                )
            )
        return result


def bar_hash(bar: Bar) -> str:
    canonical = json.dumps(
        {
            "instrument_id": bar.instrument_id,
            "symbol": bar.symbol,
            "timeframe": bar.timeframe,
            "feed": bar.feed,
            "market_at": bar.market_at.astimezone(timezone.utc).isoformat(),
            "open": str(bar.open),
            "high": str(bar.high),
            "low": str(bar.low),
            "close": str(bar.close),
            "volume": str(bar.volume),
            "trade_count": bar.trade_count,
            "vwap": None if bar.vwap is None else str(bar.vwap),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _require_aware(value: datetime, name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime")
    if value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
