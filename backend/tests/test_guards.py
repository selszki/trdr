from datetime import date
from decimal import Decimal

import pytest

from trdr.guards import (
    LeveragePolicy,
    LossLadder,
    PdtState,
    leverage_allows,
    maintenance_allows,
    max_gross_exposure,
    pdt_allows_day_trade,
)


def test_pdt_blocks_a_fourth_day_trade_below_the_threshold():
    on = date(2026, 1, 10)
    state = PdtState(equity=Decimal("10000"), day_trades=(date(2026, 1, 8), date(2026, 1, 9), on))
    assert pdt_allows_day_trade(state, on) is False

    fewer = PdtState(equity=Decimal("10000"), day_trades=(date(2026, 1, 9), on))
    assert pdt_allows_day_trade(fewer, on) is True


def test_pdt_window_excludes_older_trades():
    on = date(2026, 1, 10)
    state = PdtState(
        equity=Decimal("10000"),
        day_trades=(date(2026, 1, 1), date(2026, 1, 9), on),
    )
    assert pdt_allows_day_trade(state, on) is True


def test_pdt_is_unrestricted_at_or_above_the_threshold():
    on = date(2026, 1, 10)
    state = PdtState(equity=Decimal("25000"), day_trades=(on, on, on, on))
    assert pdt_allows_day_trade(state, on) is True


def test_leverage_and_maintenance_limits():
    policy = LeveragePolicy(max_gross_leverage=Decimal("2"))
    assert max_gross_exposure("10000", policy) == Decimal("20000")
    assert leverage_allows("10000", "20000", policy) is True
    assert leverage_allows("10000", "20001", policy) is False
    assert maintenance_allows("10000", "8000", policy) is True
    assert maintenance_allows("10000", "8100", policy) is False


def test_loss_ladder_degrades_before_it_halts():
    ladder = LossLadder(daily_loss_limit=Decimal("0.02"), drawdown_limit=Decimal("0.10"))
    assert ladder.action(day_return="0", drawdown="0") == "normal"
    assert ladder.action(day_return="-0.016", drawdown="0") == "reduce"
    assert ladder.action(day_return="0", drawdown="0.08") == "reduce"
    assert ladder.action(day_return="-0.021", drawdown="0") == "halt"
    assert ladder.action(day_return="0", drawdown="0.10") == "halt"


def test_guards_validate_inputs():
    with pytest.raises(ValueError, match="gross_leverage"):
        LeveragePolicy(max_gross_leverage=Decimal("5"))
    with pytest.raises(ValueError, match="daily_loss_limit"):
        LossLadder(daily_loss_limit=Decimal("0"), drawdown_limit=Decimal("0.1"))
    with pytest.raises(ValueError, match="negative"):
        PdtState(equity=Decimal("-1"), day_trades=())
