"""Instrument registry: identity, capability flags and dated aliases.

Listed equities fail closed: a new instrument is inactive, illiquid and not
shortable until the registry says otherwise. Aliases are dated, so a symbol can
move to a different instrument over time, and resolution for a past date never
sees a later assignment.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Sequence

from psycopg import Connection, errors

from trdr.clock import Clock, SystemClock
from trdr.decisions import Instrument as InstrumentContract


ASSET_CLASSES = frozenset({"equity", "etf", "crypto"})
_COLUMNS = (
    "instrument_id, symbol, asset_class, sector, exchange, cik, active, liquid, "
    "leveraged, marginable, shortable, borrow_rate, lot_size"
)


@dataclass(frozen=True)
class InstrumentRecord:
    instrument_id: str
    symbol: str
    asset_class: str
    sector: str
    exchange: str | None
    cik: str | None
    active: bool
    liquid: bool
    leveraged: bool
    marginable: bool
    shortable: bool
    borrow_rate: Decimal | None
    lot_size: Decimal

    def as_contract(self) -> InstrumentContract:
        return InstrumentContract(
            instrument_id=self.instrument_id,
            symbol=self.symbol,
            asset_class=self.asset_class,
            sector=self.sector,
            active=self.active,
            liquid=self.liquid,
            leveraged=self.leveraged,
        )


class InstrumentRegistry:
    def __init__(self, conn: Connection, clock: Clock | None = None):
        self.conn = conn
        self.clock = clock or SystemClock()

    def add(
        self,
        instrument_id: str,
        symbol: str,
        asset_class: str,
        *,
        sector: str = "unknown",
        exchange: str | None = None,
        cik: str | None = None,
        active: bool = False,
        liquid: bool = False,
        leveraged: bool = False,
        marginable: bool = False,
        shortable: bool = False,
        borrow_rate: Any | None = None,
        lot_size: Any = Decimal("1"),
        alias_from: date | None = None,
        actor: str = "system",
    ) -> InstrumentRecord:
        if not instrument_id or not symbol:
            raise ValueError("instrument_id and symbol must be non-empty")
        if asset_class not in ASSET_CLASSES:
            raise ValueError("asset_class must be equity, etf or crypto")
        if not sector:
            raise ValueError("sector must be non-empty")
        lot = _decimal(lot_size, "lot_size")
        if lot <= 0:
            raise ValueError("lot_size must be positive")
        borrow = None if borrow_rate is None else _decimal(borrow_rate, "borrow_rate")
        if borrow is not None and borrow < 0:
            raise ValueError("borrow_rate must not be negative")

        row = self.conn.execute(
            f"""INSERT INTO instruments
                (instrument_id, symbol, asset_class, sector, exchange, cik, active,
                 liquid, leveraged, marginable, shortable, borrow_rate, lot_size)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (instrument_id) DO NOTHING
                RETURNING {_COLUMNS}""",
            (
                instrument_id,
                symbol,
                asset_class,
                sector,
                exchange,
                cik,
                active,
                liquid,
                leveraged,
                marginable,
                shortable,
                borrow,
                lot,
            ),
        ).fetchone()
        if row is None:
            raise ValueError("instrument already registered")
        self._audit(actor, "instrument.added", instrument_id)
        self.add_alias(
            symbol,
            instrument_id,
            valid_from=alias_from or self._now().date(),
            actor=actor,
        )
        return _record(row)

    def get(self, instrument_id: str) -> InstrumentRecord:
        row = self.conn.execute(
            f"SELECT {_COLUMNS} FROM instruments WHERE instrument_id = %s",
            (instrument_id,),
        ).fetchone()
        if row is None:
            raise KeyError(instrument_id)
        return _record(row)

    def resolve(self, alias: str, on: date | None = None) -> InstrumentRecord | None:
        """The instrument a symbol referred to on ``on`` (default today)."""

        if not alias:
            raise ValueError("alias must be non-empty")
        point = on or self._now().date()
        rows = self.conn.execute(
            f"""SELECT {", ".join("i." + name for name in _split(_COLUMNS))}
                FROM instrument_aliases AS a
                JOIN instruments AS i ON i.instrument_id = a.instrument_id
                WHERE a.alias = %s
                  AND a.valid_from <= %s
                  AND (a.valid_to IS NULL OR a.valid_to > %s)
                ORDER BY a.valid_from DESC
                LIMIT 2""",
            (alias, point, point),
        ).fetchall()
        if len(rows) > 1:
            raise ValueError("ambiguous alias for the requested date")
        return _record(rows[0]) if rows else None

    def add_alias(
        self,
        alias: str,
        instrument_id: str,
        *,
        valid_from: date,
        valid_to: date | None = None,
        actor: str = "system",
    ) -> None:
        if not alias:
            raise ValueError("alias must be non-empty")
        if valid_to is not None and valid_to <= valid_from:
            raise ValueError("valid_to must be after valid_from")
        self.get(instrument_id)
        try:
            self.conn.execute(
                """INSERT INTO instrument_aliases
                   (alias, instrument_id, valid_from, valid_to)
                   VALUES (%s, %s, %s, %s)""",
                (alias, instrument_id, valid_from, valid_to),
            )
        except errors.UniqueViolation:
            raise ValueError("alias already assigned on that start date") from None
        self._audit(actor, "instrument.alias_added", instrument_id, {"alias": alias})

    def end_alias(
        self,
        alias: str,
        instrument_id: str,
        *,
        valid_to: date,
        actor: str = "system",
    ) -> None:
        """Stop a symbol resolving to an instrument from ``valid_to`` onward."""

        row = self.conn.execute(
            """UPDATE instrument_aliases SET valid_to = %s
               WHERE alias = %s AND instrument_id = %s AND valid_to IS NULL
               RETURNING id""",
            (valid_to, alias, instrument_id),
        ).fetchone()
        if row is None:
            raise KeyError(f"{alias} is not open for {instrument_id}")
        self._audit(actor, "instrument.alias_ended", instrument_id, {"alias": alias})

    def set_capabilities(
        self,
        instrument_id: str,
        *,
        active: bool | None = None,
        liquid: bool | None = None,
        marginable: bool | None = None,
        shortable: bool | None = None,
        actor: str = "system",
    ) -> InstrumentRecord:
        updates = {
            key: value
            for key, value in (
                ("active", active),
                ("liquid", liquid),
                ("marginable", marginable),
                ("shortable", shortable),
            )
            if value is not None
        }
        if not updates:
            return self.get(instrument_id)
        assignments = ", ".join(f"{key} = %s" for key in updates)
        self.conn.execute(
            f"UPDATE instruments SET {assignments}, updated_at = %s WHERE instrument_id = %s",
            (*updates.values(), self._now(), instrument_id),
        )
        self._audit(actor, "instrument.updated", instrument_id, updates)
        return self.get(instrument_id)

    def _now(self) -> datetime:
        now = self.clock.now()
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise ValueError("clock.now() must be timezone-aware")
        return now

    def _audit(
        self,
        actor: str,
        action: str,
        subject: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        self.conn.execute(
            """INSERT INTO audit_log (actor, action, subject, detail, created_at)
               VALUES (%s, %s, %s, %s, %s)""",
            (
                actor,
                action,
                subject,
                json.dumps(detail or {}, sort_keys=True, separators=(",", ":"), default=str),
                self._now(),
            ),
        )


def _split(columns: str) -> list[str]:
    return [part.strip() for part in columns.split(",")]


def _record(row: Sequence[Any]) -> InstrumentRecord:
    return InstrumentRecord(*row)


def _decimal(value: Any, name: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an exact decimal")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{name} must be an exact decimal") from None
    if not result.is_finite():
        raise ValueError(f"{name} must be finite")
    return result
