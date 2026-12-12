from decimal import Decimal

import pytest

from trdr.sizing import floor_to_lot, risk_based_quantity, volatility_target_quantity


def test_risk_based_quantity_sizes_for_the_stop():
    quantity = risk_based_quantity(
        equity="100000",
        price="100",
        risk_fraction="0.01",
        stop_distance_fraction="0.1",
        max_position_fraction="0.5",
    )
    assert quantity == Decimal("100")


def test_risk_based_quantity_is_capped_by_position_weight():
    quantity = risk_based_quantity(
        equity="100000",
        price="100",
        risk_fraction="0.5",
        stop_distance_fraction="0.1",
        max_position_fraction="0.1",
    )
    assert quantity == Decimal("100")


def test_quantity_is_floored_to_the_lot_size():
    quantity = risk_based_quantity(
        equity="100000",
        price="100",
        risk_fraction="0.01",
        stop_distance_fraction="0.1",
        max_position_fraction="1",
        lot_size="10",
    )
    assert quantity == Decimal("100")


def test_volatility_target_quantity_uses_the_vol_ratio():
    quantity = volatility_target_quantity(
        equity="100000",
        price="100",
        annual_volatility="0.2",
        target_volatility="0.1",
        max_position_fraction="0.5",
    )
    assert quantity == Decimal("500")


def test_sizing_rejects_invalid_inputs():
    with pytest.raises(ValueError, match="positive"):
        risk_based_quantity(
            equity="0", price="100", risk_fraction="0.01",
            stop_distance_fraction="0.1", max_position_fraction="0.1",
        )
    with pytest.raises(ValueError, match="risk_fraction"):
        risk_based_quantity(
            equity="1000", price="100", risk_fraction="0",
            stop_distance_fraction="0.1", max_position_fraction="0.1",
        )
    with pytest.raises(ValueError, match="volatilities"):
        volatility_target_quantity(
            equity="1000", price="100", annual_volatility="0",
            target_volatility="0.1", max_position_fraction="0.5",
        )


def test_floor_to_lot_validates_and_floors():
    assert floor_to_lot("105", "10") == Decimal("100")
    assert floor_to_lot("9.9", "1") == Decimal("9")
    with pytest.raises(ValueError, match="negative"):
        floor_to_lot("-1")
    with pytest.raises(ValueError, match="lot_size"):
        floor_to_lot("1", "0")
