"""Deterministic position sizing.

A model may express conviction, but only this module converts it to a quantity.
All functions are pure, exact-decimal and lot-aware.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_DOWN
from typing import Any


def floor_to_lot(quantity: Any, lot_size: Any = Decimal("1")) -> Decimal:
    value = _decimal(quantity, "quantity")
    lot = _decimal(lot_size, "lot_size")
    if value < 0:
        raise ValueError("quantity must not be negative")
    if lot <= 0:
        raise ValueError("lot_size must be positive")
    return (value / lot).to_integral_value(rounding=ROUND_DOWN) * lot


def risk_based_quantity(
    *,
    equity: Any,
    price: Any,
    risk_fraction: Any,
    stop_distance_fraction: Any,
    max_position_fraction: Any,
    lot_size: Any = Decimal("1"),
) -> Decimal:
    """Size so a stop-out loses at most ``risk_fraction`` of equity."""

    equity_value = _decimal(equity, "equity")
    price_value = _decimal(price, "price")
    risk = _decimal(risk_fraction, "risk_fraction")
    stop = _decimal(stop_distance_fraction, "stop_distance_fraction")
    cap = _decimal(max_position_fraction, "max_position_fraction")
    if equity_value <= 0 or price_value <= 0:
        raise ValueError("equity and price must be positive")
    if not Decimal("0") < risk <= Decimal("1"):
        raise ValueError("risk_fraction must be in (0, 1]")
    if not Decimal("0") < stop <= Decimal("1"):
        raise ValueError("stop_distance_fraction must be in (0, 1]")
    if not Decimal("0") < cap <= Decimal("1"):
        raise ValueError("max_position_fraction must be in (0, 1]")

    raw = (equity_value * risk) / (price_value * stop)
    capped = (equity_value * cap) / price_value
    return floor_to_lot(min(raw, capped), lot_size)


def volatility_target_quantity(
    *,
    equity: Any,
    price: Any,
    annual_volatility: Any,
    target_volatility: Any,
    max_position_fraction: Any,
    lot_size: Any = Decimal("1"),
) -> Decimal:
    """Weight the position so its volatility contribution hits the target."""

    equity_value = _decimal(equity, "equity")
    price_value = _decimal(price, "price")
    annual = _decimal(annual_volatility, "annual_volatility")
    target = _decimal(target_volatility, "target_volatility")
    cap = _decimal(max_position_fraction, "max_position_fraction")
    if equity_value <= 0 or price_value <= 0:
        raise ValueError("equity and price must be positive")
    if annual <= 0 or target <= 0:
        raise ValueError("volatilities must be positive")
    if not Decimal("0") < cap <= Decimal("1"):
        raise ValueError("max_position_fraction must be in (0, 1]")

    weight = min(target / annual, cap)
    return floor_to_lot((equity_value * weight) / price_value, lot_size)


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
