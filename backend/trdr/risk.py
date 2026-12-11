"""Deterministic fail-closed approvals for local fixture replay only.

There is no execution adapter. Approval is a short-lived content binding, not
permission to call a broker. A future broker must re-evaluate risk at submission.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
from uuid import NAMESPACE_URL, uuid5

from pydantic import ValidationError

from trdr.decisions import Evidence, PortfolioSnapshot, RiskDecision, RiskPolicy, TradeIntent, digest
from trdr.market_calendar import US_EQUITIES

ZERO = Decimal('0')


def _validated(cls, value):
    # Revalidate serialized values: frozen model_copy(update=...) deliberately
    # skips Pydantic validation, so trusting an existing instance would be unsafe.
    if isinstance(value, cls):
        return cls.model_validate(value.model_dump(warnings=False))
    return cls.model_validate(value)


def _safe_digest(value):
    try:
        return digest(value)
    except (AttributeError, TypeError, ValueError):
        return sha256(b'invalid-input').hexdigest()


def _reservation_digest(pending):
    payload = json.dumps(sorted(_safe_digest(item) for item in pending), separators=(',', ':'))
    return sha256(payload.encode()).hexdigest()


def evaluate_risk(intent, portfolio, policy, now, evidence=(), pending=(), seen_intent_ids=(), calendar=None) -> RiskDecision:
    """Evaluate independent hard gates against a single shared portfolio.

    Pending buys reserve gross cash and exposure. Pending sells reserve owned
    quantities, but never supply spendable cash or optimistic exposure relief.
    Listed-equity sessions come from the exchange calendar; the policy's UTC
    window fields remain in the contract but do not gate equities.
    """
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('risk evaluation requires an aware timestamp')
    calendar = calendar or US_EQUITIES
    pending = tuple(pending)
    reasons = []

    def deny(reason):
        if reason not in reasons:
            reasons.append(reason)

    def result(ttl=0, projected_cash=None):
        quantity = getattr(intent, 'quantity', ZERO)
        price = getattr(intent, 'reference_price', ZERO)
        notional = quantity * price if isinstance(quantity, Decimal) and isinstance(price, Decimal) else ZERO
        if not notional.is_finite() or notional < ZERO:
            notional = ZERO
        until = now + timedelta(seconds=ttl)
        expiry = getattr(intent, 'expires_at', None)
        if isinstance(expiry, datetime) and expiry.tzinfo is not None and expiry > now:
            until = min(until, expiry)
        bindings = (_safe_digest(intent), _safe_digest(portfolio), _safe_digest(policy) if policy is not None else None, _reservation_digest(pending))
        identity = json.dumps([*bindings, now.isoformat(), reasons], separators=(',', ':'))
        mode = getattr(intent, 'mode', 'replay')
        if mode not in ('replay', 'paper', 'live', 'sim'):
            mode = 'replay'
        return RiskDecision(decision_id=str(uuid5(NAMESPACE_URL, identity)), intent_id=getattr(intent,'intent_id','invalid'),
                            approved=not reasons, reasons=tuple(reasons), evaluated_at=now, valid_until=until,
                            intent_digest=bindings[0], portfolio_digest=bindings[1], policy_digest=bindings[2],
                            reservation_digest=bindings[3], estimated_notional=notional,
                            projected_cash=projected_cash if projected_cash is not None and projected_cash >= ZERO else None,
                            mode=mode)

    # Diagnose only valid aware fields before whole-contract validation.
    def aware(value):
        return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None
    if isinstance(intent, TradeIntent):
        if aware(intent.expires_at) and intent.expires_at <= now:
            deny('intent_expired')
        if any(aware(t) and t > now for t in (intent.created_at,intent.signal_at)):
            deny('intent_future')
        if aware(intent.market_data_available_at) and intent.market_data_available_at > now:
            deny('market_data_future')
    try:
        intent = _validated(TradeIntent, intent)
    except (ValidationError, ValueError, TypeError):
        deny('intent_invalid')
        return result()
    try:
        portfolio = _validated(PortfolioSnapshot, portfolio)
    except (ValidationError, ValueError, TypeError):
        deny('portfolio_invalid')
        return result()
    try:
        policy = _validated(RiskPolicy, policy)
    except (ValidationError, ValueError, TypeError):
        deny('policy_invalid')
        return result()

    if intent.mode != policy.mode:
        deny('mode_disabled')
    elif policy.mode == 'replay' and not policy.fixture:
        deny('fixture_policy_required')
    if portfolio.paused:
        deny('portfolio_paused')
    if not portfolio.reconciled:
        deny('portfolio_unreconciled')
    if portfolio.as_of > now:
        deny('portfolio_future')
    elif (now - portfolio.as_of).total_seconds() > policy.max_portfolio_age_seconds:
        deny('portfolio_stale')
    if intent.intent_id in seen_intent_ids or any(getattr(item,'intent_id',None) == intent.intent_id for item in pending):
        deny('duplicate_intent')
    if intent.instrument.instrument_id not in policy.allowed_instrument_ids:
        deny('instrument_not_allowed')
    if not intent.instrument.active or not intent.instrument.liquid or intent.instrument.leveraged:
        deny('instrument_ineligible')
    if intent.side in ('short', 'cover') and not policy.allow_short:
        deny('short_not_allowed')
    if intent.side == 'short' and not intent.instrument.shortable:
        deny('instrument_not_shortable')
    if intent.side == 'short' and not intent.instrument.marginable:
        deny('instrument_not_marginable')
    if intent.leverage > policy.max_gross_leverage:
        deny('leverage_limit')
    if intent.instrument.sector == 'unknown' and intent.instrument.asset_class != 'crypto':
        deny('instrument_identity_unknown')
    if intent.market_data_at > now or intent.market_data_available_at > now:
        deny('market_data_future')
    elif (now - intent.market_data_at).total_seconds() > policy.max_data_age_seconds:
        deny('market_data_stale')
    if intent.instrument.asset_class in ('equity','etf'):
        if intent.feed != 'SIP':
            deny('sip_feed_required')
        if (now-intent.market_data_at).total_seconds() < 900:
            deny('sip_delay_required')
        if not calendar.is_open(now):
            deny('market_closed')
    if intent.spread_bps > policy.max_spread_bps:
        deny('spread_limit')
    if intent.daily_volume < policy.min_daily_volume:
        deny('liquidity_limit')
    if intent.notional > policy.max_order_notional:
        deny('order_size_limit')

    evidence_by_id = {}
    for raw in evidence:
        try:
            record = _validated(Evidence, raw)
        except (ValidationError, TypeError, ValueError):
            deny('evidence_invalid')
            continue
        if record.evidence_id in evidence_by_id and digest(record) != digest(evidence_by_id[record.evidence_id]):
            deny('evidence_conflict')
        evidence_by_id[record.evidence_id] = record
    if not intent.evidence_ids:
        deny('evidence_missing')
    for evidence_id in intent.evidence_ids:
        record = evidence_by_id.get(evidence_id)
        if record is None:
            deny('evidence_missing')
        elif max(record.published_at,record.available_at,record.ingested_at) > min(now,intent.created_at):
            deny('evidence_future')

    identities = {}
    exposures = {}
    long_qty = {}
    short_qty = {}
    for position in portfolio.positions:
        key = position.instrument.instrument_id
        identities[key] = position.instrument
        exposures[key] = abs(position.market_value)
        if position.side == 'short':
            short_qty[key] = short_qty.get(key, ZERO) + position.quantity
        else:
            long_qty[key] = long_qty.get(key, ZERO) + position.quantity
        if position.instrument.sector == 'unknown' and position.instrument.asset_class != 'crypto':
            deny('portfolio_identity_unknown')
    if intent.instrument.instrument_id in identities and identities[intent.instrument.instrument_id] != intent.instrument:
        deny('portfolio_identity_conflict')
    identities[intent.instrument.instrument_id] = intent.instrument
    reserved_cash = ZERO
    reserved_cost = ZERO
    reserved_valuation_loss = ZERO
    reserved_sell = {}
    reserved_cover = {}
    valid_pending = []
    for raw in pending:
        try:
            item = _validated(TradeIntent, raw)
        except (ValidationError, ValueError, TypeError):
            deny('pending_invalid')
            continue
        key = item.instrument.instrument_id
        if (item.mode != policy.mode or item.expires_at <= now or item.created_at > now
                or key not in policy.allowed_instrument_ids or not item.instrument.active
                or not item.instrument.liquid or item.instrument.leveraged):
            deny('pending_invalid')
        if item.side in ('short', 'cover') and not policy.allow_short:
            deny('pending_invalid')
        if item.side == 'short' and (not item.instrument.shortable or not item.instrument.marginable):
            deny('pending_invalid')
        if item.leverage > policy.max_gross_leverage:
            deny('pending_invalid')
        if key in identities and identities[key] != item.instrument:
            deny('portfolio_identity_conflict')
        identities[key] = item.instrument
        valid_pending.append(item)
        reserved_cost += item.estimated_cost
        reserved_valuation_loss += item.expected_valuation_loss
        if item.side == 'buy':
            reserved_cash += item.notional + item.estimated_cost
            exposures[key] = exposures.get(key, ZERO) + item.notional
        elif item.side == 'short':
            reserved_cash += item.notional * policy.short_margin_fraction + item.estimated_cost
            exposures[key] = exposures.get(key, ZERO) + item.notional
        elif item.side == 'sell':
            reserved_sell[key] = reserved_sell.get(key, ZERO) + item.quantity
            exposures[key] = max(ZERO, exposures.get(key, ZERO) - item.notional)
        else:
            reserved_cover[key] = reserved_cover.get(key, ZERO) + item.quantity
            reserved_cash += item.notional + item.estimated_cost
            exposures[key] = max(ZERO, exposures.get(key, ZERO) - item.notional)
    if len({item.intent_id for item in valid_pending}) != len(valid_pending):
        deny('pending_duplicate')
    if any(quantity > long_qty.get(key, ZERO) for key, quantity in reserved_sell.items()):
        deny('pending_position_invalid')
    if any(quantity > short_qty.get(key, ZERO) for key, quantity in reserved_cover.items()):
        deny('pending_position_invalid')
    if any(t > now for t in portfolio.order_times):
        deny('portfolio_future')
    today = now.astimezone(timezone.utc).date()
    count = sum(t.astimezone(timezone.utc).date() == today for t in portfolio.order_times)
    count += sum(t.created_at.astimezone(timezone.utc).date() == today for t in valid_pending)
    if count >= policy.max_orders_per_day:
        deny('order_frequency_limit')

    key = intent.instrument.instrument_id
    projected_cash = portfolio.cash - reserved_cash
    if intent.side == 'buy':
        projected_cash -= intent.notional + intent.estimated_cost
        exposures[key] = exposures.get(key, ZERO) + intent.notional
    elif intent.side == 'short':
        projected_cash -= intent.notional * policy.short_margin_fraction + intent.estimated_cost
        exposures[key] = exposures.get(key, ZERO) + intent.notional
    elif intent.side == 'sell':
        if intent.quantity + reserved_sell.get(key, ZERO) > long_qty.get(key, ZERO):
            deny('insufficient_position')
        projected_cash += intent.notional - intent.estimated_cost
        exposures[key] = max(ZERO, exposures.get(key, ZERO) - intent.notional)
    else:
        if intent.quantity + reserved_cover.get(key, ZERO) > short_qty.get(key, ZERO):
            deny('insufficient_position')
        projected_cash -= intent.notional + intent.estimated_cost
        exposures[key] = max(ZERO, exposures.get(key, ZERO) - intent.notional)
    equity = portfolio.equity
    projected_equity = equity - reserved_cost - intent.estimated_cost - reserved_valuation_loss - intent.expected_valuation_loss
    if equity <= ZERO or projected_equity <= ZERO:
        deny('portfolio_equity_invalid')
    else:
        if (portfolio.day_start_equity-min(equity,projected_equity))/portfolio.day_start_equity >= policy.max_daily_loss_fraction:
            deny('daily_loss_limit')
        if (portfolio.peak_equity-min(equity,projected_equity))/portfolio.peak_equity >= policy.max_drawdown_fraction:
            deny('drawdown_limit')
        if projected_cash / projected_equity < policy.min_cash_fraction:
            deny('cash_reserve_limit')
        if any(value / projected_equity > policy.max_position_fraction for value in exposures.values()):
            deny('position_exposure_limit')
        asset_exposures = {}
        sector_exposures = {}
        for item,value in exposures.items():
            asset = identities[item].asset_class
            sector = identities[item].sector
            asset_exposures[asset] = asset_exposures.get(asset,ZERO)+value
            sector_exposures[sector] = sector_exposures.get(sector,ZERO)+value
        if any(value / projected_equity > policy.max_asset_fraction for value in asset_exposures.values()):
            deny('asset_exposure_limit')
        if any(value / projected_equity > policy.max_sector_fraction for value in sector_exposures.values()):
            deny('sector_exposure_limit')
        if sum(exposures.values(),ZERO) / projected_equity > policy.max_total_exposure_fraction:
            deny('total_exposure_limit')
        if sum(exposures.values(), ZERO) > projected_equity * policy.max_gross_leverage:
            deny('gross_leverage_limit')
    if projected_cash < ZERO:
        deny('insufficient_cash')
    return result(policy.approval_ttl_seconds if not reasons else 0, projected_cash)


def approval_matches(decision, intent, portfolio, policy, now, pending=()) -> bool:
    """A replay fill may consume only unchanged, unexpired approval inputs."""
    try:
        decision = _validated(RiskDecision,decision)
        intent = _validated(TradeIntent,intent)
        portfolio = _validated(PortfolioSnapshot,portfolio)
        policy = _validated(RiskPolicy,policy)
        return (decision.approved and not decision.reasons
                and intent.mode == policy.mode == decision.mode
                and (policy.mode != 'replay' or policy.fixture)
                and decision.evaluated_at <= now < decision.valid_until
                and now < intent.expires_at
                and decision.intent_id == intent.intent_id
                and decision.intent_digest == digest(intent)
                and decision.portfolio_digest == digest(portfolio)
                and decision.policy_digest == digest(policy)
                and decision.reservation_digest == _reservation_digest(tuple(pending)))
    except (ValidationError,ValueError,TypeError):
        return False
