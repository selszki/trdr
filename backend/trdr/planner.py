"""Turn a verified research proposal into a sized, executable intent.

This is the seam between the verification mesh and the OMS: a proposal that did
not pass every gate cannot produce an intent, and the quantity always comes from
the deterministic sizing module, never from a model.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from typing import Any

from trdr.decisions import Instrument, TradeIntent
from trdr.sizing import risk_based_quantity
from trdr.verify import Proposal, VerificationReport


HORIZONS = {
    "intraday": {"sleeve": "tactical", "holding_hours": 6},
    "swing": {"sleeve": "tactical", "holding_hours": 120},
    "position": {"sleeve": "fundamental", "holding_hours": 8760},
}


class PlanRejected(ValueError):
    """A proposal or instrument cannot be turned into an intent."""


@dataclass(frozen=True)
class EntryPlan:
    instrument: Instrument
    as_of: datetime
    reference_price: Decimal
    equity: Decimal
    daily_volume: Decimal
    spread_bps: Decimal
    risk_fraction: Decimal
    stop_distance_fraction: Decimal
    max_position_fraction: Decimal
    lot_size: Decimal = Decimal("1")
    estimated_cost: Decimal = Decimal("0")
    mode: str = "paper"
    horizon: str = "position"
    side: str = "buy"
    leverage: Decimal = Decimal("1")
    feed: str = "SIP"
    time_in_force: str = "day"
    strategy_id: str = "verified-research"
    strategy_version: int = 1
    thesis_version: int = 1
    entry_window_minutes: int = 5
    market_data_at: datetime | None = None


def plan_from_payload(
    payload: dict[str, Any], *, instrument: Instrument
) -> EntryPlan:
    required = (
        "as_of",
        "market_data_at",
        "reference_price",
        "equity",
        "daily_volume",
        "spread_bps",
        "risk_fraction",
        "stop_distance_fraction",
        "max_position_fraction",
    )
    missing = [name for name in required if name not in payload]
    if missing:
        raise ValueError(f"plan missing {', '.join(missing)}")

    def moment(name: str) -> datetime:
        value = payload[name]
        if isinstance(value, datetime):
            parsed = value
        elif isinstance(value, str):
            normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
            try:
                parsed = datetime.fromisoformat(normalized)
            except ValueError:
                raise ValueError(f"{name} must be ISO 8601") from None
        else:
            raise ValueError(f"{name} must be a datetime")
        if parsed.utcoffset() is None:
            raise ValueError(f"{name} must be timezone-aware")
        return parsed

    def decimal(name: str, default: Decimal | None = None) -> Decimal:
        if name not in payload or payload[name] in (None, ""):
            if default is None:
                raise ValueError(f"{name} is required")
            return default
        try:
            value = Decimal(str(payload[name]))
        except (InvalidOperation, ValueError):
            raise ValueError(f"{name} must be a decimal") from None
        if not value.is_finite():
            raise ValueError(f"{name} must be finite")
        return value

    def integer(name: str, default: int) -> int:
        try:
            return int(payload.get(name, default))
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be an integer") from None

    return EntryPlan(
        instrument=instrument,
        as_of=moment("as_of"),
        market_data_at=moment("market_data_at"),
        reference_price=decimal("reference_price"),
        equity=decimal("equity"),
        daily_volume=decimal("daily_volume"),
        spread_bps=decimal("spread_bps"),
        risk_fraction=decimal("risk_fraction"),
        stop_distance_fraction=decimal("stop_distance_fraction"),
        max_position_fraction=decimal("max_position_fraction"),
        lot_size=decimal("lot_size", Decimal("1")),
        estimated_cost=decimal("estimated_cost", Decimal("0")),
        mode=str(payload.get("mode", "paper")),
        horizon=str(payload.get("horizon", "position")),
        side=str(payload.get("side", "buy")),
        leverage=decimal("leverage", Decimal("1")),
        feed=str(payload.get("feed", "SIP")),
        time_in_force=str(payload.get("time_in_force", "day")),
        strategy_id=str(payload.get("strategy_id", "verified-research")),
        strategy_version=integer("strategy_version", 1),
        thesis_version=integer("thesis_version", 1),
        entry_window_minutes=integer("entry_window_minutes", 5),
    )


def plan_entry(
    proposal: Proposal, report: VerificationReport, plan: EntryPlan
) -> TradeIntent:
    if not report.approved:
        raise PlanRejected(
            "verification failed: " + ", ".join(report.reasons)
        )
    if report.proposal_id != proposal.proposal_id:
        raise PlanRejected("verification report does not match the proposal")
    if plan.horizon not in HORIZONS:
        raise PlanRejected("unknown horizon")
    if plan.mode not in ("paper", "live"):
        raise PlanRejected("mode must be paper or live")
    if plan.side not in ("buy", "short"):
        raise PlanRejected("planner supports buy or short entries")
    if not Decimal("1") <= plan.leverage <= Decimal("4"):
        raise PlanRejected("leverage must be between 1 and 4")
    if plan.market_data_at is None:
        raise PlanRejected("market_data_at is required")
    if plan.market_data_at.utcoffset() is None:
        raise PlanRejected("market_data_at must be timezone-aware")
    if plan.market_data_at > plan.as_of:
        raise PlanRejected("market data cannot postdate the decision")
    if (
        not plan.instrument.active
        or not plan.instrument.liquid
        or plan.instrument.leveraged
    ):
        raise PlanRejected("instrument is not eligible")
    if plan.side == "short" and (
        not plan.instrument.shortable or not plan.instrument.marginable
    ):
        raise PlanRejected("instrument is not shortable")

    quantity = risk_based_quantity(
        equity=plan.equity,
        price=plan.reference_price,
        risk_fraction=plan.risk_fraction,
        stop_distance_fraction=plan.stop_distance_fraction,
        max_position_fraction=plan.max_position_fraction,
        lot_size=plan.lot_size,
    )
    if quantity <= 0:
        raise PlanRejected("sizing produced no quantity")

    horizon = HORIZONS[plan.horizon]
    created = plan.as_of
    identity = (
        f"{proposal.proposal_id}:{plan.instrument.instrument_id}:"
        f"{plan.horizon}:{created.isoformat()}"
    )
    return TradeIntent(
        intent_id="intent-" + sha256(identity.encode()).hexdigest()[:24],
        instrument=plan.instrument,
        sleeve=horizon["sleeve"],
        horizon=plan.horizon,
        side=plan.side,
        leverage=plan.leverage,
        quantity=quantity,
        reference_price=plan.reference_price,
        estimated_cost=plan.estimated_cost,
        daily_volume=plan.daily_volume,
        spread_bps=plan.spread_bps,
        market_data_available_at=created,
        created_at=created,
        expires_at=created + timedelta(minutes=plan.entry_window_minutes),
        signal_at=created,
        market_data_at=plan.market_data_at,
        feed=plan.feed,
        strategy_id=plan.strategy_id,
        strategy_version=plan.strategy_version,
        thesis_version=plan.thesis_version,
        evidence_ids=tuple(
            dict.fromkeys(claim.evidence_id for claim in proposal.claims)
        ),
        holding_period_hours=horizon["holding_hours"],
        mode=plan.mode,
    )
