"""Pure, deterministic synthetic sleeve evaluators; no order authority.

These deliberately simple rules exercise M2 decision plumbing. They are fixture
strategies, not validated investing models or research on watched companies.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from types import MappingProxyType
from typing import Mapping

from trdr.decisions import Evidence, IdeaCard, Instrument, PortfolioSnapshot, TradeIntent

D = Decimal
STRATEGY_PARAMETERS = {
    'fundamental': {'version': 1, 'min_growth': '0.10', 'min_fcf_margin': '0.10', 'max_debt_multiple': '2', 'max_fair_value_fraction': '0.80', 'quantity': '5'},
    'tactical': {'version': 1, 'min_momentum': '0.02', 'quantity': '0.01', 'horizon_hours': 48},
    'protection': {'version': 1, 'concentration_trigger': '0.08', 'reduce_quantity': '2'},
}


def aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('timezone-aware timestamp required')


def positive(value: Decimal, *, zero: bool = False) -> None:
    if not isinstance(value, Decimal) or not value.is_finite() or (value < 0 if zero else value <= 0):
        raise ValueError('finite exact Decimal required')


@dataclass(frozen=True)
class MarketBar:
    bar_id: str
    instrument_id: str
    price: Decimal
    market_at: datetime
    available_at: datetime
    ingested_at: datetime
    feed: str
    volume: Decimal = D('1000000')
    spread_fraction: Decimal = D('0.002')

    def __post_init__(self):
        positive(self.price)
        positive(self.volume, zero=True)
        positive(self.spread_fraction, zero=True)
        for at in (self.market_at, self.available_at, self.ingested_at):
            aware(at)
        if not self.market_at <= self.available_at <= self.ingested_at:
            raise ValueError('market, availability, ingestion must be chronological')


@dataclass(frozen=True)
class Metric:
    value: Decimal
    evidence_id: str

    def __post_init__(self):
        if not isinstance(self.value, Decimal) or not self.value.is_finite():
            raise ValueError('finite exact metric Decimal required')


@dataclass(frozen=True)
class StrategySnapshot:
    as_of: datetime
    portfolio: PortfolioSnapshot
    fundamental_instrument: Instrument
    tactical_instrument: Instrument
    bars: tuple[MarketBar, ...]
    evidence: tuple[Evidence, ...]
    metrics: Mapping[str, Metric]
    evaluate_sleeves: bool = True
    fee: Decimal = D('1')
    slippage_fraction: Decimal = D('0.01')

    def __post_init__(self):
        aware(self.as_of)
        positive(self.fee, zero=True)
        positive(self.slippage_fraction, zero=True)
        object.__setattr__(self, 'metrics', MappingProxyType(dict(self.metrics)))


def known_evidence(snapshot: StrategySnapshot) -> tuple[Evidence, ...]:
    return tuple(e for e in snapshot.evidence if max(e.published_at, e.available_at, e.ingested_at) <= snapshot.as_of)


def visible_bars(snapshot: StrategySnapshot, instrument: Instrument) -> tuple[MarketBar, ...]:
    return tuple(sorted((b for b in snapshot.bars if b.instrument_id == instrument.instrument_id
        and max(b.market_at, b.available_at, b.ingested_at) <= snapshot.as_of
        and (instrument.asset_class == 'crypto' or (b.feed == 'SIP' and snapshot.as_of - b.market_at >= timedelta(minutes=15)))), key=lambda b: (b.market_at, b.ingested_at, b.bar_id)))


def evaluate(snapshot: StrategySnapshot) -> tuple[IdeaCard, ...]:
    """One auditable action or abstention per sleeve, from only known evidence."""
    if not snapshot.evaluate_sleeves:
        return ()
    known = known_evidence(snapshot)
    by_id = {}
    conflicting = False
    for record in known:
        if record.evidence_id in by_id and by_id[record.evidence_id] != record:
            conflicting = True
        by_id[record.evidence_id] = record
    evidence = known if conflicting else tuple(by_id.values())
    evidence_ids = {e.evidence_id for e in evidence}
    metrics = {key: metric.value for key, metric in snapshot.metrics.items() if metric.evidence_id in evidence_ids}
    cards = []
    for sleeve in ('fundamental', 'tactical', 'protection'):
        instrument = snapshot.tactical_instrument if sleeve == 'tactical' else snapshot.fundamental_instrument
        bars = visible_bars(snapshot, instrument)
        latest = bars[-1] if bars else None
        reason = None
        quantity = D('0.01') if sleeve == 'tactical' else D('5') if sleeve == 'fundamental' else D('2')
        side = 'sell' if sleeve == 'protection' else 'buy'
        thesis, opposing, invalidation, residual = {
            'fundamental': ('Synthetic financial quality and price below the fixture fair-value estimate support a long-term candidate.',
                'The growth and valuation estimate may not survive weaker demand or dilution.',
                'Invalidate when revenue growth or cash-flow margin falls below the declared fixture threshold.',
                'A valuation estimate and historical financial quality do not prevent permanent loss.'),
            'tactical': ('Two known samples show momentum above the fixture threshold for an hours-to-days candidate.',
                'Momentum can reverse before the delayed signal can be acted on.',
                'Invalidate when the latest known sample loses the prior sample level.',
                'Delayed signals and conservative costs may erase the entire short-term opportunity.'),
            'protection': ('Reduce synthetic stock concentration by selling into cash in the shared portfolio.',
                'Cash protection reduces participation if the concentrated holding rises.',
                'Reassess after stock concentration falls below the fixture trigger.',
                'Cash reduces this holding exposure; it does not guarantee a portfolio loss limit.'),
        }[sleeve]
        if conflicting:
            reason = 'Conflicting records share a source identity; resolve the source before sizing.'
        elif not evidence:
            reason = 'No evidence was published, available and ingested by this decision time.'
        elif not latest or snapshot.as_of - latest.market_at > timedelta(hours=2):
            reason = 'Missing, stale or ineligible point-in-time market data.'
        elif sleeve == 'fundamental':
            required = {'revenue_growth', 'fcf_margin', 'debt_multiple', 'fair_value'}
            if not required <= metrics.keys():
                reason = 'Missing source-bound fundamental metrics; financial quality is unknown.'
            elif not (metrics['revenue_growth'] >= D('0.10') and metrics['fcf_margin'] >= D('0.10')
                    and metrics['debt_multiple'] <= D('2') and latest.price <= metrics['fair_value'] * D('0.80')):
                reason = 'Financial quality or valuation does not meet the declared fixture rule.'
        elif sleeve == 'tactical':
            if len(bars) < 2 or bars[-2].market_at >= latest.market_at:
                reason = 'At least two distinct known market samples are required.'
            elif latest.price / bars[-2].price - 1 < D('0.02'):
                reason = 'Momentum does not meet the declared fixture threshold.'
        else:
            position = next((p for p in snapshot.portfolio.positions if p.instrument.instrument_id == instrument.instrument_id), None)
            if not position or position.quantity < quantity or snapshot.portfolio.equity <= 0:
                reason = 'No sufficient held quantity exists for cash protection.'
            elif position.market_value / snapshot.portfolio.equity <= D('0.08'):
                reason = 'Concentration is below the fixture trigger; hold the existing allocation.'
        identity = sha256(f'{sleeve}:{instrument.instrument_id}:{snapshot.as_of.isoformat()}:v1'.encode()).hexdigest()[:20]
        cost = snapshot.fee + (quantity * latest.price * snapshot.slippage_fraction if latest else D('0'))
        intent = None if reason else TradeIntent(
            intent_id=f'intent-{identity}', instrument=instrument, sleeve=sleeve, side=side,
            quantity=quantity, reference_price=latest.price, estimated_cost=cost,
            created_at=snapshot.as_of, expires_at=snapshot.as_of + timedelta(hours=2), signal_at=snapshot.as_of,
            market_data_at=latest.market_at, market_data_available_at=latest.available_at, daily_volume=latest.volume, spread_bps=latest.spread_fraction*10000, feed=latest.feed, strategy_id=f'fixture-{sleeve}', strategy_version=1,
            evidence_ids=tuple(e.evidence_id for e in evidence), holding_period_hours=8760 if sleeve=='fundamental' else 48 if sleeve=='tactical' else 168)
        cards.append(IdeaCard(idea_id=f'idea-{identity}', sleeve=sleeve, intent=intent, thesis=thesis, opposing_case=opposing,
            invalidation=invalidation, alternatives=('Hold cash', 'Take no action'), evidence=evidence,
            estimated_cost=cost, residual_risk=residual, abstention_reason=reason))
    return tuple(cards)
