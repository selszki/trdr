"""Apply migrations and register a minimal paper-trading universe."""

from __future__ import annotations

import os

import psycopg

from trdr.instruments import InstrumentRegistry
from trdr.migrations import apply_migrations


INSTRUMENTS = (
    ("AAPL", "AAPL", "equity", "technology", "XNAS", "0000320193"),
    ("MSFT", "MSFT", "equity", "technology", "XNAS", "0000789019"),
    ("SPY", "SPY", "etf", "broad_market", "ARCX", None),
    ("QQQ", "QQQ", "etf", "broad_market", "XNAS", None),
    ("BTC/USD", "BTC/USD", "crypto", "crypto", None, None),
)


def main() -> int:
    dsn = os.environ.get("TRDR_PAPER_DATABASE_DSN")
    if not dsn:
        raise SystemExit("TRDR_PAPER_DATABASE_DSN is required")
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        registry = InstrumentRegistry(conn)
        for instrument_id, symbol, asset_class, sector, exchange, cik in INSTRUMENTS:
            tradable = asset_class in ("equity", "etf")
            try:
                registry.add(
                    instrument_id,
                    symbol,
                    asset_class,
                    sector=sector,
                    exchange=exchange,
                    cik=cik,
                    active=True,
                    liquid=True,
                    marginable=tradable,
                    shortable=tradable,
                    borrow_rate="0.03" if tradable else None,
                    actor="paper-seed",
                )
            except ValueError as exc:
                if "already registered" not in str(exc):
                    raise
        conn.commit()
    print("paper instruments ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
