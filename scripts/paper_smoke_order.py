"""Enqueue one controlled BTC/USD paper proposal (no direct broker call).

The runtime processes the job: verification -> sizing -> risk -> Alpaca paper.
Run the service once afterwards.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg

from trdr.contracts import Observation
from trdr.instruments import InstrumentRegistry
from trdr.jobs import JobQueue
from trdr.migrations import apply_migrations
from trdr.store import ObservationStore


SYMBOL = "BTC/USD"


def main() -> int:
    dsn = os.environ.get("TRDR_PAPER_DATABASE_DSN")
    if not dsn:
        raise SystemExit("TRDR_PAPER_DATABASE_DSN is required")

    now = datetime.now(timezone.utc)
    market_data_at = now - timedelta(minutes=15)
    price = Decimal("95000")
    equity = Decimal("100000")

    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        registry = InstrumentRegistry(conn)
        record = registry.get(SYMBOL)
        instrument = record.as_contract()

        store = ObservationStore(conn)
        snapshot = store.add_snapshot(
            "paper-seed",
            "btc-close",
            "https://paper.local/seed/btc-close",
            {"symbol": SYMBOL, "close": str(price)},
            now - timedelta(hours=1),
        )
        store.add_observation(
            SYMBOL,
            Observation(
                metric="close",
                value=price,
                unit="USD",
                period_end=now.date(),
                published_at=None,
                available_at=market_data_at,
                source_url="https://paper.local/seed/btc-close",
                label="fact",
                provider="paper-seed",
                source_id="btc-close",
                payload_hash=snapshot.payload_hash,
                metadata={"symbol": SYMBOL},
            ),
            snapshot.id,
            market_data_at,
        )

        portfolio = {
            "schema_version": 2,
            "snapshot_id": "paper-smoke-" + now.strftime("%Y%m%dT%H%M%SZ"),
            "as_of": now.isoformat(),
            "cash": str(equity),
            "positions": [],
            "day_start_equity": str(equity),
            "peak_equity": str(equity),
            "reconciled": True,
            "paused": False,
            "order_times": [],
        }
        proposal = {
            "proposal_id": "paper-smoke-btc-" + now.strftime("%Y%m%dT%H%M%SZ"),
            "instrument_id": SYMBOL,
            "thesis": "Controlled paper smoke test of the verified proposal path.",
            "opposing_case": "This is an operational smoke test, not an investment view.",
            "invalidation": "Abort if verification or risk denies the proposal.",
            "alternatives": ["do nothing"],
            "claims": [
                {
                    "text": "BTC/USD close is 95000",
                    "evidence_id": "btc-close",
                    "value": "95000",
                    "tolerance": "0",
                }
            ],
            "statistical_support": True,
            "confidence": "0.8",
        }
        plan = {
            "as_of": now.isoformat(),
            "market_data_at": market_data_at.isoformat(),
            "reference_price": str(price),
            "equity": str(equity),
            "daily_volume": "1000000",
            "spread_bps": "5",
            "risk_fraction": "0.01",
            "stop_distance_fraction": "0.05",
            "max_position_fraction": "0.05",
            "lot_size": "0.0001",
            "estimated_cost": "1",
            "mode": "paper",
            "horizon": "swing",
            "side": "buy",
            "feed": "CRYPTO",
            "time_in_force": "gtc",
            "strategy_id": "paper-smoke",
        }
        job_id = JobQueue(conn).enqueue(
            "proposal-decide",
            {
                "proposal": proposal,
                "instrument": instrument.model_dump(mode="json"),
                "plan": plan,
                "portfolio": portfolio,
            },
            idempotency_key="paper-smoke-btc-v1",
            actor="operator",
        )
        conn.commit()

    print(f"enqueued proposal-decide job {job_id} for {SYMBOL}")
    print("run: python -m trdr.service --once")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
