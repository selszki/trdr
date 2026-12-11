"""Deterministic portfolio construction from ranked candidates.

Weights are score-proportional, then capped by position, sector and cluster.
Any weight that cannot be deployed stays in cash. Quantities are floored to the
lot size, so the returned weights are the actual deployed weights.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from trdr.sizing import floor_to_lot


@dataclass(frozen=True)
class Candidate:
    symbol: str
    score: Decimal
    volatility: Decimal = Decimal("0.2")
    sector: str = "unknown"
    cluster: str = "unknown"


@dataclass(frozen=True)
class Allocation:
    symbol: str
    weight: Decimal
    notional: Decimal
    quantity: Decimal


def construct(
    candidates: Iterable[Candidate],
    *,
    equity: Decimal,
    prices: Mapping[str, Decimal],
    max_positions: int = 10,
    max_weight: Decimal = Decimal("0.2"),
    max_sector_weight: Decimal = Decimal("0.4"),
    max_cluster_weight: Decimal = Decimal("0.4"),
    min_score: Decimal = Decimal("0"),
) -> list[Allocation]:
    equity_value = _decimal(equity, "equity")
    if equity_value <= 0:
        raise ValueError("equity must be positive")
    if max_positions < 1:
        raise ValueError("max_positions must be at least 1")
    for name, value in (
        ("max_weight", max_weight),
        ("max_sector_weight", max_sector_weight),
        ("max_cluster_weight", max_cluster_weight),
    ):
        cap = _decimal(value, name)
        if not Decimal("0") < cap <= Decimal("1"):
            raise ValueError(f"{name} must be in (0, 1]")
    floor = _decimal(min_score, "min_score")

    eligible = [
        candidate
        for candidate in candidates
        if _decimal(candidate.score, "score") >= floor
        and _decimal(prices.get(candidate.symbol, Decimal("0")), "price") > 0
    ]
    eligible.sort(key=lambda candidate: (-candidate.score, candidate.symbol))
    selected = eligible[:max_positions]
    if not selected:
        return []

    total_score = sum((candidate.score for candidate in selected), Decimal("0"))
    if total_score <= 0:
        return []
    weights = {
        candidate.symbol: candidate.score / total_score for candidate in selected
    }
    weights = _cap_weights(weights, _decimal(max_weight, "max_weight"))
    weights = _cap_group(
        weights, selected, _decimal(max_sector_weight, "max_sector_weight"), "sector"
    )
    weights = _cap_group(
        weights, selected, _decimal(max_cluster_weight, "max_cluster_weight"), "cluster"
    )

    allocations: list[Allocation] = []
    for candidate in selected:
        weight = weights[candidate.symbol]
        if weight <= 0:
            continue
        price = _decimal(prices[candidate.symbol], "price")
        quantity = floor_to_lot((equity_value * weight) / price)
        if quantity <= 0:
            continue
        notional = quantity * price
        allocations.append(
            Allocation(
                symbol=candidate.symbol,
                weight=(notional / equity_value).quantize(Decimal("0.0001")),
                notional=notional,
                quantity=quantity,
            )
        )
    return allocations


def _cap_weights(
    weights: dict[str, Decimal], cap: Decimal
) -> dict[str, Decimal]:
    result = dict(weights)
    for _ in range(20):
        excess = sum((max(Decimal("0"), value - cap) for value in result.values()), Decimal("0"))
        if excess <= 0:
            break
        uncapped = {key: value for key, value in result.items() if value < cap}
        total_uncapped = sum(uncapped.values(), Decimal("0"))
        for key in result:
            result[key] = min(result[key], cap)
        if total_uncapped <= 0:
            break
        for key, value in uncapped.items():
            result[key] += excess * (value / total_uncapped)
    return result


def _cap_group(
    weights: dict[str, Decimal],
    candidates: list[Candidate],
    cap: Decimal,
    attribute: str,
) -> dict[str, Decimal]:
    groups: dict[str, list[str]] = {}
    for candidate in candidates:
        groups.setdefault(getattr(candidate, attribute), []).append(candidate.symbol)
    for symbols in groups.values():
        total = sum((weights[symbol] for symbol in symbols), Decimal("0"))
        if total > cap and total > 0:
            scale = cap / total
            for symbol in symbols:
                weights[symbol] *= scale
    return weights


def _decimal(value: object, name: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an exact decimal")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{name} must be an exact decimal") from None
    if not result.is_finite():
        raise ValueError(f"{name} must be finite")
    return result
