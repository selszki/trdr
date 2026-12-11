"""Run a deterministic backtest over stored bars and record it as knowledge.

Results are labeled ``estimate``: a simulation is not an observed fill and never
an investment claim.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from trdr.backtest import BacktestConfig, BacktestResult, run_backtest
from trdr.decisions import (
    Evidence,
    Instrument,
    PortfolioSnapshot,
    Position,
    RiskPolicy,
    TradeIntent,
)
from trdr.knowledge import KnowledgeStore
from trdr.marketdata import BarStore
from trdr.oms import OrderManager
from trdr.risk import evaluate_risk
from trdr.sizing import floor_to_lot, risk_based_quantity


def run_sandbox(
    store: BarStore,
    knowledge: KnowledgeStore,
    *,
    instrument_id: str,
    timeframe: str,
    feed: str,
    as_of: datetime,
    config: BacktestConfig,
    topic_prefix: str = "sandbox",
) -> BacktestResult:
    if not instrument_id or not timeframe or not feed:
        raise ValueError("instrument_id, timeframe and feed are required")
    bars = store.as_of(
        instrument_id, timeframe=timeframe, feed=feed, as_of=as_of
    )
    result = run_backtest(bars, config)
    body = json.dumps(
        {
            "instrument_id": instrument_id,
            "timeframe": timeframe,
            "feed": feed,
            "bars": len(bars),
            "trades": len(result.trades),
            "initial_equity": str(result.initial_equity),
            "final_equity": str(result.final_equity),
            "net_return": str(result.net_return),
            "max_drawdown": str(result.max_drawdown),
            "parameters": {
                "lookback": config.lookback,
                "entry_threshold": str(config.entry_threshold),
                "exit_threshold": str(config.exit_threshold),
                "fee": str(config.fee),
                "slippage_fraction": str(config.slippage_fraction),
            },
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    identity = (
        f"sandbox:{instrument_id}:{timeframe}:{feed}:{as_of.isoformat()}:{config}"
    )
    note_id = "note-" + hashlib.sha256(identity.encode()).hexdigest()[:24]
    knowledge.add_note(
        topic=f"{topic_prefix}: {instrument_id} {timeframe}",
        body=body,
        label="estimate",
        available_at=as_of,
        note_id=note_id,
        actor="sandbox",
    )
    return result


@dataclass(frozen=True)
class SandboxReport:
    bars: int
    approved: int
    denied: int
    fills: int
    final_equity: Decimal
    note_id: str
    denial_reasons: dict[str, int]


def sandbox_policy(
    instrument_id: str,
    *,
    max_spread_bps: Decimal = Decimal("50"),
    max_order_notional: Decimal = Decimal("50000"),
) -> RiskPolicy:
    return RiskPolicy(
        policy_id="sandbox-policy",
        version=1,
        fixture=False,
        mode="sim",
        allowed_instrument_ids=(instrument_id,),
        max_order_notional=max_order_notional,
        max_position_fraction=Decimal("0.5"),
        max_asset_fraction=Decimal("0.9"),
        max_sector_fraction=Decimal("0.9"),
        max_total_exposure_fraction=Decimal("0.9"),
        max_spread_bps=max_spread_bps,
        min_daily_volume=Decimal("1"),
        market_open_utc_minute=0,
        market_close_utc_minute=1440,
        market_weekdays=(0, 1, 2, 3, 4, 5, 6),
        max_daily_loss_fraction=Decimal("0.1"),
        max_drawdown_fraction=Decimal("0.2"),
        min_cash_fraction=Decimal("0.05"),
        max_orders_per_day=200,
        max_data_age_seconds=3600,
        max_portfolio_age_seconds=120,
        approval_ttl_seconds=60,
    )


def run_risk_gated_sandbox(
    store: BarStore,
    knowledge: KnowledgeStore,
    orders: OrderManager,
    broker: Any,
    *,
    policy: RiskPolicy,
    instrument: Instrument,
    timeframe: str,
    feed: str,
    as_of: datetime,
    config: BacktestConfig,
    spread_bps: Decimal = Decimal("5"),
    holding_hours: int = 120,
    actor: str = "sandbox",
) -> SandboxReport:
    """Run a simulated signal through risk and the paper broker.

    The OrderManager must use ``origin='sandbox'`` so simulated orders never
    appear in live reconciliation, costs or attribution.
    """

    if orders.origin != "sandbox":
        raise ValueError(
            "risk-gated sandbox requires an OrderManager with origin='sandbox'"
        )
    bars = store.as_of(
        instrument.instrument_id, timeframe=timeframe, feed=feed, as_of=as_of
    )
    cash = config.initial_equity
    quantity = Decimal("0")
    cost_basis = Decimal("0")
    peak = config.initial_equity
    approved = denied = fills = 0
    reasons: dict[str, int] = {}
    setter = getattr(orders.clock, "set", None)

    for index, bar in enumerate(bars):
        peak = max(peak, cash + quantity * bar.close)
        if index < config.lookback or index + 1 >= len(bars):
            continue
        previous = bars[index - config.lookback].close
        if previous <= 0:
            continue
        momentum = bar.close / previous - Decimal("1")
        now = bar.market_at + timedelta(minutes=15, seconds=1)
        execution = bars[index + 1]
        if execution.market_at <= now:
            continue

        if quantity == 0 and momentum >= config.entry_threshold:
            side = "buy"
        elif quantity > 0 and momentum <= config.exit_threshold:
            side = "sell"
        else:
            continue

        if side == "buy":
            unit = bar.close * (Decimal("1") + config.slippage_fraction)
            desired = risk_based_quantity(
                equity=cash,
                price=unit,
                risk_fraction=config.risk_fraction,
                stop_distance_fraction=config.stop_distance_fraction,
                max_position_fraction=config.max_position_fraction,
                lot_size=config.lot_size,
            )
            affordable = floor_to_lot(
                max(Decimal("0"), (cash - config.fee) / unit), config.lot_size
            )
            size = min(desired, affordable)
        else:
            size = quantity
        if size <= 0:
            continue

        digest = hashlib.sha256(
            f"{instrument.instrument_id}:{bar.market_at.isoformat()}:{side}:{size}".encode()
        ).hexdigest()
        evidence_id = "bar-" + digest[:24]
        evidence = Evidence(
            evidence_id=evidence_id,
            source_url=(
                f"https://sandbox.local/bars/{instrument.instrument_id}/"
                f"{bar.market_at.isoformat()}"
            ),
            source_hash=digest,
            label="fact",
            claim=f"{instrument.symbol} close {bar.close}",
            published_at=bar.market_at,
            available_at=now,
            ingested_at=now,
        )
        intent = TradeIntent(
            intent_id="sbx-" + digest[:24],
            instrument=instrument,
            sleeve="tactical",
            horizon="swing",
            side=side,
            quantity=size,
            reference_price=bar.close,
            estimated_cost=config.fee,
            daily_volume=bar.volume if bar.volume > 0 else Decimal("1"),
            spread_bps=spread_bps,
            market_data_available_at=now,
            created_at=now,
            expires_at=now + timedelta(minutes=5),
            signal_at=now,
            market_data_at=bar.market_at,
            feed=feed,
            strategy_id="sandbox-momentum",
            strategy_version=1,
            evidence_ids=(evidence_id,),
            holding_period_hours=holding_hours,
            mode="sim",
        )
        positions = ()
        if quantity > 0:
            positions = (
                Position(
                    instrument=instrument,
                    quantity=quantity,
                    market_price=bar.close,
                    cost_basis=cost_basis
                    if cost_basis > 0
                    else bar.close * quantity,
                ),
            )
        portfolio = PortfolioSnapshot(
            snapshot_id=f"sbx-{bar.market_at.isoformat()}",
            as_of=now,
            cash=cash,
            positions=positions,
            day_start_equity=config.initial_equity,
            peak_equity=peak,
            reconciled=True,
            paused=False,
        )
        decision = evaluate_risk(
            intent, portfolio, policy, now, evidence=(evidence,)
        )
        if not decision.approved:
            denied += 1
            for reason in decision.reasons:
                reasons[reason] = reasons.get(reason, 0) + 1
            continue

        approved += 1
        if setter is not None:
            setter(now)
        order = orders.submit(
            intent,
            decision,
            actor=actor,
            portfolio=portfolio,
            policy=policy,
            evidence=(evidence,),
            equity=portfolio.equity,
        )
        if order.broker_order_id is None:
            raise RuntimeError("sandbox broker did not return an order id")
        fill_price = execution.close * (
            Decimal("1") + config.slippage_fraction
            if side == "buy"
            else Decimal("1") - config.slippage_fraction
        )
        broker.fill(
            order.broker_order_id,
            quantity=size,
            price=fill_price,
            fee=config.fee,
            slippage=size * abs(fill_price - execution.close),
        )
        orders.apply(broker.get(order.broker_order_id), actor=actor)
        fills += 1
        if side == "buy":
            cash -= size * fill_price + config.fee
            quantity += size
            cost_basis += size * fill_price + config.fee
        else:
            cash += size * fill_price - config.fee
            quantity = Decimal("0")
            cost_basis = Decimal("0")

    final_equity = (
        cash + quantity * bars[-1].close if bars else config.initial_equity
    )
    body = json.dumps(
        {
            "instrument_id": instrument.instrument_id,
            "timeframe": timeframe,
            "feed": feed,
            "bars": len(bars),
            "approved": approved,
            "denied": denied,
            "fills": fills,
            "final_equity": str(final_equity),
            "net_return": str(
                (final_equity - config.initial_equity) / config.initial_equity
            ),
            "denial_reasons": reasons,
            "parameters": {
                "lookback": config.lookback,
                "entry_threshold": str(config.entry_threshold),
                "exit_threshold": str(config.exit_threshold),
            },
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    identity = (
        f"sandbox-risk:{instrument.instrument_id}:{timeframe}:{feed}:"
        f"{as_of.isoformat()}:{config}"
    )
    note_id = "note-" + hashlib.sha256(identity.encode()).hexdigest()[:24]
    knowledge.add_note(
        topic=f"sandbox-risk: {instrument.instrument_id} {timeframe}",
        body=body,
        label="estimate",
        available_at=as_of,
        note_id=note_id,
        actor=actor,
    )
    return SandboxReport(
        bars=len(bars),
        approved=approved,
        denied=denied,
        fills=fills,
        final_equity=final_equity,
        note_id=note_id,
        denial_reasons=reasons,
    )
