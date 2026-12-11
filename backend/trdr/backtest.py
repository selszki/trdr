"""Deterministic momentum backtest and walk-forward harness.

The engine is deliberately small and honest: a signal on bar *i* executes at the
next bar's close, never the same bar's. Costs, slippage and lot flooring are
explicit, and every result is a simulation, not an investment claim.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

from trdr.marketdata import Bar
from trdr.sizing import floor_to_lot, risk_based_quantity


@dataclass(frozen=True)
class BacktestConfig:
    lookback: int = 20
    entry_threshold: Decimal = Decimal("0.01")
    exit_threshold: Decimal = Decimal("-0.005")
    fee: Decimal = Decimal("1")
    slippage_fraction: Decimal = Decimal("0.001")
    lot_size: Decimal = Decimal("1")
    risk_fraction: Decimal = Decimal("0.01")
    stop_distance_fraction: Decimal = Decimal("0.05")
    max_position_fraction: Decimal = Decimal("0.5")
    initial_equity: Decimal = Decimal("100000")

    def __post_init__(self) -> None:
        if self.lookback < 1:
            raise ValueError("lookback must be at least 1")
        if not self.entry_threshold > self.exit_threshold:
            raise ValueError("entry threshold must exceed exit threshold")
        if self.fee < 0:
            raise ValueError("fee must not be negative")
        if not Decimal("0") <= self.slippage_fraction < Decimal("1"):
            raise ValueError("slippage_fraction must be in [0, 1)")
        if self.lot_size <= 0:
            raise ValueError("lot_size must be positive")
        for name, value in (
            ("risk_fraction", self.risk_fraction),
            ("stop_distance_fraction", self.stop_distance_fraction),
            ("max_position_fraction", self.max_position_fraction),
        ):
            if not Decimal("0") < value <= Decimal("1"):
                raise ValueError(f"{name} must be in (0, 1]")
        if self.initial_equity <= 0:
            raise ValueError("initial_equity must be positive")


@dataclass(frozen=True)
class Trade:
    side: str
    at: datetime
    price: Decimal
    quantity: Decimal
    fee: Decimal
    slippage: Decimal


@dataclass(frozen=True)
class BacktestResult:
    initial_equity: Decimal
    final_equity: Decimal
    net_return: Decimal
    max_drawdown: Decimal
    trades: tuple[Trade, ...]
    equity_curve: tuple[tuple[datetime, Decimal], ...]


@dataclass(frozen=True)
class WalkForwardFold:
    train_start: datetime
    test_start: datetime
    config: BacktestConfig
    result: BacktestResult


def run_backtest(
    bars: Sequence[Bar], config: BacktestConfig
) -> BacktestResult:
    ordered = sorted(bars, key=lambda bar: bar.market_at)
    if not ordered:
        return BacktestResult(
            initial_equity=config.initial_equity,
            final_equity=config.initial_equity,
            net_return=Decimal("0"),
            max_drawdown=Decimal("0"),
            trades=(),
            equity_curve=(),
        )

    cash = config.initial_equity
    quantity = Decimal("0")
    peak = config.initial_equity
    max_drawdown = Decimal("0")
    trades: list[Trade] = []
    curve: list[tuple[datetime, Decimal]] = []

    for index, bar in enumerate(ordered):
        equity = cash + quantity * bar.close
        peak = max(peak, equity)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - equity) / peak)
        curve.append((bar.market_at, equity))

        if index < config.lookback or index + 1 >= len(ordered):
            continue
        previous = ordered[index - config.lookback].close
        if previous <= 0:
            continue
        momentum = bar.close / previous - Decimal("1")
        execution = ordered[index + 1]

        if quantity == 0 and momentum >= config.entry_threshold:
            price = execution.close * (Decimal("1") + config.slippage_fraction)
            if price <= 0:
                continue
            desired = risk_based_quantity(
                equity=cash,
                price=price,
                risk_fraction=config.risk_fraction,
                stop_distance_fraction=config.stop_distance_fraction,
                max_position_fraction=config.max_position_fraction,
                lot_size=config.lot_size,
            )
            affordable = floor_to_lot(
                max(Decimal("0"), (cash - config.fee) / price), config.lot_size
            )
            size = min(desired, affordable)
            if size <= 0:
                continue
            cash -= size * price + config.fee
            quantity += size
            trades.append(
                Trade(
                    side="buy",
                    at=execution.market_at,
                    price=price,
                    quantity=size,
                    fee=config.fee,
                    slippage=size * (price - execution.close),
                )
            )
        elif quantity > 0 and momentum <= config.exit_threshold:
            price = execution.close * (Decimal("1") - config.slippage_fraction)
            if price <= 0:
                continue
            cash += quantity * price - config.fee
            trades.append(
                Trade(
                    side="sell",
                    at=execution.market_at,
                    price=price,
                    quantity=quantity,
                    fee=config.fee,
                    slippage=quantity * (execution.close - price),
                )
            )
            quantity = Decimal("0")

    final_equity = curve[-1][1] if curve else config.initial_equity
    return BacktestResult(
        initial_equity=config.initial_equity,
        final_equity=final_equity,
        net_return=(final_equity - config.initial_equity) / config.initial_equity,
        max_drawdown=max_drawdown,
        trades=tuple(trades),
        equity_curve=tuple(curve),
    )


def walk_forward(
    bars: Sequence[Bar],
    *,
    train_size: int,
    test_size: int,
    grid: Sequence[BacktestConfig],
    step: int | None = None,
) -> list[WalkForwardFold]:
    if not grid:
        raise ValueError("grid must not be empty")
    if train_size < 2 or test_size < 1:
        raise ValueError("train_size must be at least 2 and test_size at least 1")
    if step is not None and step < 1:
        raise ValueError("step must be positive")
    ordered = sorted(bars, key=lambda bar: bar.market_at)
    stride = step or test_size
    folds: list[WalkForwardFold] = []
    start = 0
    while start + train_size + test_size <= len(ordered):
        train = ordered[start : start + train_size]
        test = ordered[start + train_size : start + train_size + test_size]
        best = max(grid, key=lambda config: run_backtest(train, config).net_return)
        folds.append(
            WalkForwardFold(
                train_start=train[0].market_at,
                test_start=test[0].market_at,
                config=best,
                result=run_backtest(test, best),
            )
        )
        start += stride
    return folds
