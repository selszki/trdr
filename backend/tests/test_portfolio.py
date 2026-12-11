from decimal import Decimal

import pytest

from trdr.portfolio import Candidate, construct


def candidate(symbol, score="1", sector="tech", cluster="mega"):
    return Candidate(
        symbol=symbol,
        score=Decimal(score),
        sector=sector,
        cluster=cluster,
    )


def test_weights_are_capped_and_excess_stays_in_cash():
    allocations = construct(
        [candidate("A"), candidate("B"), candidate("C")],
        equity=Decimal("100000"),
        prices={"A": Decimal("100"), "B": Decimal("100"), "C": Decimal("100")},
        max_weight=Decimal("0.2"),
        max_sector_weight=Decimal("1"),
        max_cluster_weight=Decimal("1"),
    )
    assert [allocation.symbol for allocation in allocations] == ["A", "B", "C"]
    assert all(allocation.weight == Decimal("0.2000") for allocation in allocations)
    assert sum(allocation.notional for allocation in allocations) == Decimal("60000")


def test_sector_and_cluster_caps_scale_the_group():
    allocations = construct(
        [candidate("A", "1", "energy"), candidate("B", "1", "energy")],
        equity=Decimal("100000"),
        prices={"A": Decimal("100"), "B": Decimal("100")},
        max_weight=Decimal("0.5"),
        max_sector_weight=Decimal("0.4"),
    )
    assert [allocation.weight for allocation in allocations] == [
        Decimal("0.2000"),
        Decimal("0.2000"),
    ]


def test_positions_are_ranked_and_limited():
    allocations = construct(
        [
            candidate("LOW", "1"),
            candidate("HIGH", "3"),
            candidate("MID", "2"),
        ],
        equity=Decimal("100000"),
        prices={"LOW": Decimal("100"), "HIGH": Decimal("100"), "MID": Decimal("100")},
        max_positions=2,
        max_weight=Decimal("1"),
        max_sector_weight=Decimal("1"),
        max_cluster_weight=Decimal("1"),
    )
    assert [allocation.symbol for allocation in allocations] == ["HIGH", "MID"]
    assert allocations[0].weight > allocations[1].weight


def test_min_score_filters_candidates():
    allocations = construct(
        [candidate("A", "1"), candidate("B", "0.1")],
        equity=Decimal("100000"),
        prices={"A": Decimal("100"), "B": Decimal("100")},
        min_score=Decimal("0.5"),
    )
    assert [allocation.symbol for allocation in allocations] == ["A"]


def test_quantities_are_floored_and_actual_weights_are_reported():
    allocations = construct(
        [candidate("A")],
        equity=Decimal("100000"),
        prices={"A": Decimal("300")},
        max_weight=Decimal("0.2"),
    )
    assert allocations[0].quantity == Decimal("66")
    assert allocations[0].notional == Decimal("19800")
    assert allocations[0].weight == Decimal("0.1980")


def test_missing_or_invalid_prices_are_skipped():
    allocations = construct(
        [candidate("A"), candidate("B")],
        equity=Decimal("100000"),
        prices={"A": Decimal("0")},
    )
    assert allocations == []


def test_construction_inputs_are_validated():
    with pytest.raises(ValueError, match="equity"):
        construct([], equity=Decimal("0"), prices={})
    with pytest.raises(ValueError, match="max_weight"):
        construct([], equity=Decimal("1"), prices={}, max_weight=Decimal("2"))
    with pytest.raises(ValueError, match="max_positions"):
        construct([], equity=Decimal("1"), prices={}, max_positions=0)
