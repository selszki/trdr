"""Turn a verified research proposal into a sized, executable intent.

This is the seam between the verification mesh and the OMS: a proposal that did
not pass every gate cannot produce an intent, and the quantity always comes from
the deterministic sizing module, never from a model.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256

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
    strategy_id: str = "verified-research"
    strategy_version: int = 1
    thesis_version: int = 1
    entry_window_minutes: int = 5
    market_data_at: datetime | None = None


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
