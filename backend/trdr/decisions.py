"""Immutable, versioned decision and replay journal contracts.

All monetary inputs are decimal strings, integers, or Decimal; binary floats are
rejected. These contracts confer no broker authority.
"""
from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, model_validator


def exact_decimal(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError('use an exact decimal string, integer, or Decimal')
    try:
        value = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError('decimal text must be numeric') from exc
    if not value.is_finite():
        raise ValueError('decimal must be finite')
    return value


Amount = Annotated[Decimal, BeforeValidator(exact_decimal), Field(ge=0)]
PositiveAmount = Annotated[Decimal, BeforeValidator(exact_decimal), Field(gt=0)]
Fraction = Annotated[Decimal, BeforeValidator(exact_decimal), Field(ge=0, le=1)]
Identifier = Annotated[str, Field(min_length=1)]
Hash = Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]


class DecisionContract(BaseModel):
    model_config = ConfigDict(frozen=True, extra='forbid', strict=True)
    schema_version: Literal[2] = 2


class Instrument(DecisionContract):
    instrument_id: Identifier
    symbol: Identifier
    asset_class: Literal['equity', 'etf', 'crypto']
    sector: Identifier = 'unknown'
    active: bool = True
    liquid: bool = True
    leveraged: bool = False
    shortable: bool = False
    marginable: bool = False
    borrow_rate: Amount | None = None


class Evidence(DecisionContract):
    evidence_id: Identifier
    source_url: Annotated[str, Field(pattern=r'^(?:https?://[^\s]+|/api/v1/replay/evidence/[A-Za-z0-9_-]+)$')]
    source_hash: Hash
    label: Literal['fact', 'estimate', 'hypothesis']
    claim: Identifier
    published_at: AwareDatetime
    available_at: AwareDatetime
    ingested_at: AwareDatetime

    @model_validator(mode='after')
    def monotone_times(self) -> Self:
        if not self.published_at <= self.available_at <= self.ingested_at:
            raise ValueError('publication, availability, ingestion must be chronological')
        return self


class TradeIntent(DecisionContract):
    intent_id: Identifier
    instrument: Instrument
    sleeve: Literal['fundamental', 'tactical', 'protection']
    horizon: Literal['intraday', 'swing', 'position'] = 'position'
    side: Literal['buy', 'sell', 'short', 'cover']
    leverage: Annotated[Decimal, BeforeValidator(exact_decimal), Field(ge=1, le=4)] = Decimal('1')
    quantity: PositiveAmount
    reference_price: PositiveAmount
    estimated_cost: Amount = Decimal('0')
    expected_valuation_loss: Amount = Decimal('0')
    daily_volume: PositiveAmount
    spread_bps: Amount
    market_data_available_at: AwareDatetime
    created_at: AwareDatetime
    expires_at: AwareDatetime
    signal_at: AwareDatetime
    market_data_at: AwareDatetime
    feed: Identifier
    strategy_id: Identifier
    strategy_version: Annotated[int, Field(ge=1)]
    thesis_version: Annotated[int, Field(ge=1)] = 1
    evidence_ids: tuple[Identifier, ...]
    holding_period_hours: Annotated[int, Field(ge=1)]
    mode: Literal['replay', 'paper', 'live', 'sim'] = 'replay'

    @model_validator(mode='after')
    def valid_times(self) -> Self:
        if self.expires_at <= self.created_at:
            raise ValueError('expiry must follow creation')
        if self.market_data_available_at > self.signal_at:
            raise ValueError('signal cannot precede market data availability')
        if self.market_data_available_at < self.market_data_at:
            raise ValueError('market data availability cannot precede observation')
        if self.signal_at > self.created_at or self.market_data_at > self.signal_at:
            raise ValueError('market data and signal cannot postdate creation')
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError('duplicate evidence ids')
        return self

    @property
    def notional(self) -> Decimal:
        return self.quantity * self.reference_price


class Position(DecisionContract):
    instrument: Instrument
    quantity: Amount
    market_price: PositiveAmount
    cost_basis: Amount
    side: Literal['long', 'short'] = 'long'

    @property
    def signed_quantity(self) -> Decimal:
        return -self.quantity if self.side == 'short' else self.quantity

    @property
    def market_value(self) -> Decimal:
        return self.signed_quantity * self.market_price


class PortfolioSnapshot(DecisionContract):
    snapshot_id: Identifier
    as_of: AwareDatetime
    cash: Amount
    positions: tuple[Position, ...]
    day_start_equity: PositiveAmount
    peak_equity: PositiveAmount
    reconciled: bool = True
    paused: bool = False
    order_times: tuple[AwareDatetime, ...] = ()

    @model_validator(mode='after')
    def unique_positions(self) -> Self:
        ids = tuple(p.instrument.instrument_id for p in self.positions)
        if len(set(ids)) != len(ids):
            raise ValueError('duplicate portfolio positions')
        return self

    @property
    def equity(self) -> Decimal:
        return self.cash + sum((p.market_value for p in self.positions), Decimal('0'))


class RiskPolicy(DecisionContract):
    policy_id: Identifier
    version: Annotated[int, Field(ge=1)]
    fixture: bool
    mode: Literal['replay', 'paper', 'live', 'sim']
    allowed_instrument_ids: tuple[Identifier, ...]
    max_order_notional: PositiveAmount
    max_position_fraction: Fraction
    max_asset_fraction: Fraction
    max_sector_fraction: Fraction
    max_total_exposure_fraction: Fraction
    max_spread_bps: Amount
    min_daily_volume: PositiveAmount
    market_open_utc_minute: Annotated[int, Field(ge=0, le=1439)]
    market_close_utc_minute: Annotated[int, Field(ge=1, le=1440)]
    market_weekdays: tuple[Annotated[int, Field(ge=0, le=6)], ...]
    max_daily_loss_fraction: Fraction
    max_drawdown_fraction: Fraction
    min_cash_fraction: Fraction
    max_orders_per_day: Annotated[int, Field(ge=1)]
    max_data_age_seconds: Annotated[int, Field(ge=1)]
    max_portfolio_age_seconds: Annotated[int, Field(ge=1)]
    approval_ttl_seconds: Annotated[int, Field(ge=1, le=300)]
    allow_short: bool = False
    max_gross_leverage: Annotated[Decimal, BeforeValidator(exact_decimal), Field(ge=1, le=4)] = Decimal('2')
    short_margin_fraction: Fraction = Decimal('0.5')

    @model_validator(mode='after')
    def complete_universe(self) -> Self:
        if not self.allowed_instrument_ids or len(set(self.allowed_instrument_ids)) != len(self.allowed_instrument_ids):
            raise ValueError('explicit unique instrument allowlist required')
        if self.market_open_utc_minute >= self.market_close_utc_minute:
            raise ValueError('market window must open before close')
        if not self.market_weekdays or len(set(self.market_weekdays)) != len(self.market_weekdays):
            raise ValueError('explicit unique market weekdays required')
        if self.allow_short and self.short_margin_fraction <= 0:
            raise ValueError('short margin fraction must be positive when shorts are allowed')
        return self


class RiskDecision(DecisionContract):
    decision_id: Identifier
    intent_id: Identifier
    approved: bool
    reasons: tuple[Identifier, ...]
    evaluated_at: AwareDatetime
    valid_until: AwareDatetime
    intent_digest: Hash
    portfolio_digest: Hash
    policy_digest: Hash | None
    estimated_notional: Amount
    reservation_digest: Hash
    projected_cash: Amount | None = None
    mode: Literal['replay', 'paper', 'live', 'sim'] = 'replay'


class IdeaCard(DecisionContract):
    idea_id: Identifier
    sleeve: Literal['fundamental', 'tactical', 'protection']
    intent: TradeIntent | None = None
    thesis: Identifier
    opposing_case: Identifier
    invalidation: Identifier
    alternatives: tuple[Identifier, ...]
    evidence: tuple[Evidence, ...]
    estimated_cost: Amount = Decimal('0')
    residual_risk: Identifier
    abstention_reason: Identifier | None = None

    @model_validator(mode='after')
    def action_or_abstention(self) -> Self:
        if self.intent is not None and self.intent.sleeve != self.sleeve:
            raise ValueError('card sleeve must match its intent')
        if (self.intent is None) != (self.abstention_reason is not None):
            raise ValueError('card requires an intent or an abstention reason')
        return self


class Fill(DecisionContract):
    fill_id: Identifier
    intent_id: Identifier
    instrument_id: Identifier
    side: Literal['buy', 'sell']
    quantity: PositiveAmount
    price: PositiveAmount
    fee: Amount
    slippage: Amount
    filled_at: AwareDatetime


class OrderEvent(DecisionContract):
    event_id: Identifier
    intent_id: Identifier
    event_type: Literal['proposed', 'approved', 'denied', 'submitted', 'acknowledged', 'partially_filled', 'filled', 'cancelled', 'rejected', 'expired', 'unknown']
    occurred_at: AwareDatetime
    detail: Identifier
    fill: Fill | None = None
    risk_decision_id: Identifier | None = None

    @model_validator(mode='after')
    def fill_matches(self) -> Self:
        if self.fill is not None and (self.fill.intent_id != self.intent_id or self.event_type != 'filled'):
            raise ValueError('fill must match a filled event intent')
        if self.event_type == 'filled' and self.fill is None:
            raise ValueError('filled event requires a fill')
        return self


class Reconciliation(DecisionContract):
    reconciliation_id: Identifier
    as_of: AwareDatetime
    snapshot_id: Identifier
    matched: bool
    discrepancies: tuple[Identifier, ...]

    @model_validator(mode='after')
    def status_matches(self) -> Self:
        if self.matched == bool(self.discrepancies):
            raise ValueError('matched status must agree with discrepancies')
        return self


def digest(value: DecisionContract) -> str:
    """Stable content binding including exact decimals and explicit schema version."""
    payload = json.dumps(value.model_dump(mode='json', warnings=False), sort_keys=True, separators=(',', ':'))
    return sha256(payload.encode()).hexdigest()
