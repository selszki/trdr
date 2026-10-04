"""Seed a clearly synthetic, sourced example for the local M1 interface."""

import os
from datetime import date, datetime, timedelta, timezone

import psycopg

from trdr.contracts import Observation
from trdr.migrations import apply_migrations
from trdr.store import ObservationStore


SAMPLE_TIME = datetime(2025, 3, 1, tzinfo=timezone.utc)

COMPANY_REVENUE = (
    (date(2023, 3, 31), "820000"),
    (date(2023, 6, 30), "865000"),
    (date(2023, 9, 30), "910000"),
    (date(2023, 12, 31), "960000"),
    (date(2024, 3, 31), "1010000"),
    (date(2024, 6, 30), "1065000"),
    (date(2024, 9, 30), "1110000"),
    (date(2024, 12, 31), "1180000"),
)

MACRO_RATE = tuple(
    (date(2024, month, 1), value)
    for month, value in enumerate(
        ("5.25", "5.25", "5.25", "5.25", "5.25", "5.25",
         "5.25", "5.25", "5.00", "4.75", "4.75", "4.50"),
        start=1,
    )
)


def seed_demo(conn: psycopg.Connection) -> None:
    store = ObservationStore(conn)
    examples = [
        ("DEMO:COMPANY", "Revenue", value, "USD", period_end, 35)
        for period_end, value in COMPANY_REVENUE
    ] + [
        ("DEMO:MACRO", "Policy Rate", value, "PCT", period_end, 10)
        for period_end, value in MACRO_RATE
    ]
    for instrument_id, metric, value, unit, period_end, release_lag_days in examples:
        source_id = f"{instrument_id}:{metric}:{period_end.isoformat()}"
        snapshot = store.add_snapshot(
            "DEMO",
            source_id,
            "local synthetic fixture",
            {"metric": metric, "value": value, "unit": unit,
             "period_end": period_end.isoformat(), "synthetic": True},
            SAMPLE_TIME,
        )
        store.add_observation(
            instrument_id,
            Observation(
                metric=metric,
                value=value,
                unit=unit,
                period_end=period_end,
                published_at=None,
                available_at=datetime.combine(
                    period_end + timedelta(days=release_lag_days),
                    datetime.min.time(), tzinfo=timezone.utc,
                ),
                source_url=f"/api/v1/sources/{snapshot.id}",
                label="fact",
                provider="DEMO",
                source_id=source_id,
                payload_hash=snapshot.payload_hash,
                metadata={"synthetic": "true"},
            ),
            snapshot.id,
            SAMPLE_TIME,
        )
    conn.commit()


def main() -> None:
    dsn = os.getenv("TRDR_DATABASE_DSN")
    if not dsn:
        raise SystemExit("TRDR_DATABASE_DSN is required")
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        seed_demo(conn)
    print("Seeded synthetic trdr demo observations.")


if __name__ == "__main__":
    main()
