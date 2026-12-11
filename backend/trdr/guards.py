"""Portfolio guards: PDT, leverage headroom and the loss ladder."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any


PDT_EQUITY_THRESHOLD = Decimal("25000")
MAX_DAY_TRADES_IN_WINDOW = 3
PDT_WINDOW_DAYS = 4  # inclusive calendar-day lookback for a five-day window


@dataclass(frozen=True)
class PdtState:
    equity: Decimal
    day_trades: tuple[date, ...]

    def __post_init__(self) -> None:
        if self.equity < 0:
            raise ValueError("equity must not be negative")


def pdt_allows_day_trade(state: PdtState, on: date) -> bool:
    """Fail closed below $25k after three day trades in the rolling window."""

    if state.equity >= PDT_EQUITY_THRESHOLD:
        return True
    start = on - timedelta(days=PDT_WINDOW_DAYS)
    recent = sum(1 for day in state.day_trades if start <= day <= on)
    return recent < MAX_DAY_TRADES_IN_WINDOW


@dataclass(frozen=True)
class LeveragePolicy:
    max_gross_leverage: Decimal = Decimal("2")
    maintenance_buffer: Decimal = Decimal("0.25")

    def __post_init__(self) -> None:
        if not Decimal("0") < self.max_gross_leverage <= Decimal("4"):
            raise ValueError("max_gross_leverage must be in (0, 4]")
        if not Decimal("0") <= self.maintenance_buffer < Decimal("1"):
            raise ValueError("maintenance_buffer must be in [0, 1)")


def max_gross_exposure(equity: Any, policy: LeveragePolicy) -> Decimal:
    equity_value = _decimal(equity, "equity")
    if equity_value < 0:
        raise ValueError("equity must not be negative")
    return equity_value * policy.max_gross_leverage


def leverage_allows(equity: Any, gross_exposure: Any, policy: LeveragePolicy) -> bool:
    exposure = _decimal(gross_exposure, "gross_exposure")
    if exposure < 0:
        raise ValueError("gross_exposure must not be negative")
    return exposure <= max_gross_exposure(equity, policy)


def maintenance_allows(
    equity: Any, maintenance_requirement: Any, policy: LeveragePolicy
) -> bool:
    equity_value = _decimal(equity, "equity")
    requirement = _decimal(maintenance_requirement, "maintenance_requirement")
    if equity_value < 0 or requirement < 0:
        raise ValueError("equity and requirement must not be negative")
    return equity_value >= requirement * (Decimal("1") + policy.maintenance_buffer)


@dataclass(frozen=True)
class LossLadder:
    daily_loss_limit: Decimal
    drawdown_limit: Decimal

    def __post_init__(self) -> None:
        if not Decimal("0") < self.daily_loss_limit <= Decimal("1"):
            raise ValueError("daily_loss_limit must be in (0, 1]")
        if not Decimal("0") < self.drawdown_limit <= Decimal("1"):
            raise ValueError("drawdown_limit must be in (0, 1]")

    def action(self, *, day_return: Any, drawdown: Any) -> str:
        """Return ``normal``, ``reduce`` or ``halt`` (never widen a breach)."""

        day = _decimal(day_return, "day_return")
        down = _decimal(drawdown, "drawdown")
        if down >= self.drawdown_limit or day <= -self.daily_loss_limit:
            return "halt"
        if down >= self.drawdown_limit * Decimal("0.75"):
            return "reduce"
        if day <= -self.daily_loss_limit * Decimal("0.75"):
            return "reduce"
        return "normal"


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
