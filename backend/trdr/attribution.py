"""Per-sleeve and per-horizon attribution from the order and fill journal."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from psycopg import Connection


@dataclass(frozen=True)
class AttributionRow:
    sleeve: str
    horizon: str
    fill_count: int
    notional: Decimal
    fees: Decimal
    slippage: Decimal


def attribution_report(
    conn: Connection, *, since: datetime, until: datetime
) -> list[AttributionRow]:
    _require_aware(since, "since")
    _require_aware(until, "until")
    if until < since:
        raise ValueError("until must not precede since")

    rows = conn.execute(
        """SELECT o.sleeve, o.horizon, COUNT(*),
                  COALESCE(SUM(f.quantity * f.price), 0),
                  COALESCE(SUM(f.fee), 0),
                  COALESCE(SUM(f.slippage), 0)
           FROM fills AS f
           JOIN orders AS o ON o.order_id = f.order_id
           WHERE f.filled_at >= %s AND f.filled_at < %s
             AND o.origin = 'live'
           GROUP BY o.sleeve, o.horizon
           ORDER BY o.sleeve, o.horizon""",
        (since, until),
    ).fetchall()
    return [
        AttributionRow(
            sleeve=row[0],
            horizon=row[1],
            fill_count=row[2],
            notional=row[3],
            fees=row[4],
            slippage=row[5],
        )
        for row in rows
    ]


def _require_aware(value: datetime, name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime")
    if value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
