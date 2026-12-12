"""Cost reporting from the fill journal."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from psycopg import Connection


@dataclass(frozen=True)
class CostReport:
    fill_count: int
    notional: Decimal
    fees: Decimal
    slippage: Decimal
    by_instrument: dict[str, Decimal]


def cost_report(
    conn: Connection, *, since: datetime, until: datetime
) -> CostReport:
    _require_aware(since, "since")
    _require_aware(until, "until")
    if until < since:
        raise ValueError("until must not precede since")

    rows = conn.execute(
        """SELECT instrument_id, quantity, price, fee, slippage
           FROM fills
           WHERE filled_at >= %s AND filled_at < %s AND origin = 'live'""",
        (since, until),
    ).fetchall()
    notional = Decimal("0")
    fees = Decimal("0")
    slippage = Decimal("0")
    by_instrument: dict[str, Decimal] = {}
    for instrument_id, quantity, price, fee, slip in rows:
        value = quantity * price
        notional += value
        fees += fee
        slippage += slip
        by_instrument[instrument_id] = by_instrument.get(instrument_id, Decimal("0")) + value
    return CostReport(
        fill_count=len(rows),
        notional=notional,
        fees=fees,
        slippage=slippage,
        by_instrument=by_instrument,
    )


def _require_aware(value: datetime, name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime")
    if value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
