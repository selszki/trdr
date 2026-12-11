from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from trdr.backtest import BacktestConfig, run_backtest, walk_forward
from trdr.marketdata import Bar


UTC = timezone.utc
START = datetime(2026, 1, 5, 14, 30, tzinfo=UTC)


def bar(price, minute):
    value = Decimal(str(price))
    return Bar(
        instrument_id="AAPL",
        symbol="AAPL",
        timeframe="1Min",
        feed="SIP",
        market_at=START + timedelta(minutes=minute),
        open=value,
        high=value,
        low=value,
        close=value,
        volume=Decimal("1000000"),
    )


def config(**overrides):
    values = dict(
        lookback=2,
        entry_threshold=Decimal("0.005"),
        exit_threshold=Decimal("-0.005"),
        fee=Decimal("1"),
        slippage_fraction=Decimal("0.001"),
        lot_size=Decimal("1"),
        risk_fraction=Decimal("0.01"),
        stop_distance_fraction=Decimal("0.05"),
        max_position_fraction=Decimal("0.5"),
        initial_equity=Decimal("100000"),
    )
    values.update(overrides)
    return BacktestConfig(**values)


def test_rising_prices_produce_a_long_entry_at_the_next_bar_close():
    bars = [bar(price, i) for i, price in enumerate([100, 100, 101, 102, 103])]
    result = run_backtest(bars, config())
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.side == "buy"
    assert trade.at == bars[3].market_at
    assert trade.price == Decimal("102") * Decimal("1.001")
    assert trade.quantity > 0
    assert result.final_equity > result.initial_equity
    assert result.max_drawdown < Decimal("0.001")


def test_falling_prices_do_not_open_a_long():
    bars = [bar(price, i) for i, price in enumerate([100, 100, 99, 98, 97])]
    result = run_backtest(bars, config())
    assert result.trades == ()
    assert result.final_equity == Decimal("100000")


def test_exit_closes_the_position_after_momentum_turns():
    prices = [100, 100, 101, 102, 103, 104, 103, 102, 101, 100]
    bars = [bar(price, i) for i, price in enumerate(prices)]
    result = run_backtest(bars, config())
    sides = [trade.side for trade in result.trades]
    assert "buy" in sides and "sell" in sides
    assert result.max_drawdown > 0


def test_costs_are_recorded_and_empty_inputs_are_safe():
    bars = [bar(price, i) for i, price in enumerate([100, 100, 101, 102, 103])]
    result = run_backtest(bars, config(fee=Decimal("2")))
    assert result.trades[0].fee == Decimal("2")
    assert result.trades[0].slippage > 0

    empty = run_backtest([], config())
    assert empty.final_equity == Decimal("100000")
    assert empty.trades == ()


def test_walk_forward_builds_folds_and_selects_from_the_grid():
    bars = [bar(100 + (i % 3), i) for i in range(12)]
    grid = [config(entry_threshold=Decimal("0.005")), config(entry_threshold=Decimal("0.02"))]
    folds = walk_forward(bars, train_size=4, test_size=2, grid=grid)
    assert len(folds) == 4
    assert all(fold.config in grid for fold in folds)
    assert all(fold.result.initial_equity == Decimal("100000") for fold in folds)


def test_backtest_inputs_are_validated():
    with pytest.raises(ValueError, match="lookback"):
        config(lookback=0)
    with pytest.raises(ValueError, match="threshold"):
        config(entry_threshold=Decimal("-0.01"), exit_threshold=Decimal("0"))
    with pytest.raises(ValueError, match="fees|fee"):
        config(fee=Decimal("-1"))
    with pytest.raises(ValueError, match="grid"):
        walk_forward([], train_size=2, test_size=1, grid=[])
