from datetime import datetime, timedelta, timezone
from decimal import Decimal
from importlib import import_module

import pytest

from trdr.decisions import Evidence, Instrument, PortfolioSnapshot, Position, RiskPolicy, TradeIntent, digest

NOW = datetime(2025, 1, 2, 16, tzinfo=timezone.utc)


def inputs():
    instrument = Instrument(instrument_id='ABC', symbol='ABC', asset_class='equity', sector='technology')
    evidence = Evidence(evidence_id='e1', source_url='https://example.test/filing', source_hash='a'*64,
                        label='fact', claim='Fixture claim', published_at=NOW-timedelta(days=2),
                        available_at=NOW-timedelta(days=1), ingested_at=NOW-timedelta(hours=1))
    intent = TradeIntent(intent_id='i1', instrument=instrument, sleeve='fundamental', side='buy',
                        quantity='5', reference_price='10', estimated_cost='1', daily_volume='1000000', spread_bps='5', market_data_available_at=NOW, created_at=NOW,
                        expires_at=NOW+timedelta(minutes=5), signal_at=NOW,
                        market_data_at=NOW-timedelta(minutes=15), feed='SIP', strategy_id='quality',
                        strategy_version=1, evidence_ids=('e1',), holding_period_hours=720)
    portfolio = PortfolioSnapshot(snapshot_id='s1', as_of=NOW, cash='1000', positions=(),
                                  day_start_equity='1000', peak_equity='1000')
    policy = RiskPolicy(policy_id='fixture-policy', version=1, fixture=True, mode='replay',
                        allowed_instrument_ids=('ABC', 'OTHER'), max_order_notional='200',
                        max_position_fraction='0.25', max_asset_fraction='0.7', max_sector_fraction='0.5',
                        max_total_exposure_fraction='0.9', max_spread_bps='20', min_daily_volume='100000',
                        market_open_utc_minute=780, market_close_utc_minute=1260, market_weekdays=(0,1,2,3,4),
                        max_daily_loss_fraction='0.1', max_drawdown_fraction='0.2', min_cash_fraction='0.1',
                        max_orders_per_day=5, max_data_age_seconds=3600,
                        max_portfolio_age_seconds=120, approval_ttl_seconds=60)
    return intent, portfolio, policy, evidence


def evaluate(**changes):
    risk = import_module('trdr.risk')
    intent, portfolio, policy, evidence = inputs()
    intent = intent.model_copy(update=changes.pop('intent', {}))
    portfolio = portfolio.model_copy(update=changes.pop('portfolio', {}))
    policy = policy.model_copy(update=changes.pop('policy', {})) if changes.get('policy', True) is not None else None
    changes.pop('policy', None)
    return risk.evaluate_risk(intent, portfolio, policy, NOW, evidence=(evidence,), **changes)


def test_approval_is_deterministic_short_lived_and_binds_all_inputs():
    decision = evaluate()
    intent, portfolio, policy, _ = inputs()
    assert decision.approved
    assert decision == evaluate()
    assert decision.intent_digest == digest(intent)
    assert decision.portfolio_digest == digest(portfolio)
    assert decision.policy_digest == digest(policy)
    assert decision.valid_until == NOW+timedelta(seconds=60)
    assert decision.projected_cash == Decimal('949')


@pytest.mark.parametrize('change,reason', [
    ({'policy':None}, 'policy_invalid'),
    ({'policy':{'max_order_notional':Decimal('-1')}}, 'policy_invalid'),
    ({'policy':{'mode':'live'}}, 'mode_disabled'),
    ({'policy':{'fixture':False}}, 'fixture_policy_required'),
    ({'intent':{'mode':'paper'}}, 'mode_disabled'),
    ({'portfolio':{'paused':True}}, 'portfolio_paused'),
    ({'portfolio':{'reconciled':False}}, 'portfolio_unreconciled'),
    ({'portfolio':{'as_of':NOW-timedelta(minutes=3)}}, 'portfolio_stale'),
    ({'portfolio':{'as_of':NOW+timedelta(seconds=1)}}, 'portfolio_future'),
    ({'intent':{'expires_at':NOW}}, 'intent_expired'),
    ({'intent':{'created_at':NOW+timedelta(minutes=1)}}, 'intent_future'),
    ({'intent':{'market_data_at':NOW-timedelta(hours=2)}}, 'market_data_stale'),
    ({'intent':{'market_data_at':NOW+timedelta(seconds=1)}}, 'intent_invalid'),
    ({'intent':{'market_data_at':NOW-timedelta(minutes=14)}}, 'sip_delay_required'),
    ({'intent':{'feed':'IEX'}}, 'sip_feed_required'),
    ({'intent':{'quantity':Decimal('21')}}, 'order_size_limit'),
    ({'policy':{'allowed_instrument_ids':('OTHER',)}}, 'instrument_not_allowed'),
    ({'policy':{'max_position_fraction':Decimal('0.01')}}, 'position_exposure_limit'),
    ({'policy':{'max_asset_fraction':Decimal('0.01')}}, 'asset_exposure_limit'),
    ({'policy':{'max_sector_fraction':Decimal('0.01')}}, 'sector_exposure_limit'),
    ({'policy':{'min_cash_fraction':Decimal('0.99')}}, 'cash_reserve_limit'),
    ({'portfolio':{'day_start_equity':Decimal('1200')}}, 'daily_loss_limit'),
    ({'portfolio':{'peak_equity':Decimal('1500')}}, 'drawdown_limit'),
    ({'seen_intent_ids':('i1',)}, 'duplicate_intent'),
    ({'policy':{'max_total_exposure_fraction':Decimal('0.01')}}, 'total_exposure_limit'),
    ({'intent':{'daily_volume':Decimal('1')}}, 'liquidity_limit'),
    ({'intent':{'spread_bps':Decimal('21')}}, 'spread_limit'),
    ({'intent':{'market_data_available_at':NOW+timedelta(seconds=1)}}, 'market_data_future'),
])
def test_required_boundary_denies_fail_closed(change, reason):
    decision = evaluate(**change)
    assert not decision.approved
    assert reason in decision.reasons


def test_missing_future_or_conflicting_evidence_denies():
    risk = import_module('trdr.risk')
    i,p,c,e = inputs()
    for evidence in [(), (e.model_copy(update={'ingested_at':NOW+timedelta(seconds=1)}),),
                     (e,e.model_copy(update={'claim':'Conflicting record'}))]:
        decision = risk.evaluate_risk(i,p,c,NOW,evidence=evidence)
        assert not decision.approved
        assert any(reason in decision.reasons for reason in ['evidence_missing','evidence_future','evidence_conflict'])


def test_pending_buys_reserve_cash_and_same_instrument_exposure():
    i,p,c,e = inputs()
    pending = i.model_copy(update={'intent_id':'pending', 'quantity':Decimal('24')})
    decision = evaluate(pending=(pending,))
    assert not decision.approved
    assert 'position_exposure_limit' in decision.reasons
    pending = pending.model_copy(update={'quantity':Decimal('99'), 'instrument':Instrument(instrument_id='OTHER',symbol='OTHER',asset_class='crypto')})
    decision = evaluate(pending=(pending,))
    assert not decision.approved
    assert 'insufficient_cash' in decision.reasons


def test_pending_sells_reserve_quantity_without_crediting_sale_cash():
    i,p,c,e = inputs()
    position = Position(instrument=i.instrument, quantity='10', market_price='10', cost_basis='90')
    sell = i.model_copy(update={'intent_id':'sell', 'side':'sell', 'quantity':Decimal('8')})
    pending = sell.model_copy(update={'intent_id':'pending', 'quantity':Decimal('3')})
    risk = import_module('trdr.risk')
    decision = risk.evaluate_risk(sell,p.model_copy(update={'positions':(position,)}),c,NOW,evidence=(e,),pending=(pending,))
    assert not decision.approved
    assert 'insufficient_position' in decision.reasons


def test_eligibility_unknown_positions_frequency_and_invalid_pending_deny():
    i,p,c,e = inputs()
    for change in [dict(active=False),dict(liquid=False),dict(leveraged=True)]:
        decision = evaluate(intent={'instrument':i.instrument.model_copy(update=change)})
        assert not decision.approved
        assert 'instrument_ineligible' in decision.reasons
    assert 'order_frequency_limit' in evaluate(portfolio={'order_times':(NOW,)*5}).reasons
    unknown = Position(instrument=i.instrument.model_copy(update={'sector':'unknown'}),quantity='1',market_price='10',cost_basis='10')
    assert 'portfolio_identity_conflict' in evaluate(portfolio={'positions':(unknown,)}).reasons
    assert 'pending_invalid' in evaluate(pending=(i.model_copy(update={'mode':'live'}),)).reasons


def test_approval_cannot_be_reused_for_changed_state_or_after_expiry():
    risk = import_module('trdr.risk')
    i,p,c,e = inputs()
    decision = risk.evaluate_risk(i,p,c,NOW,evidence=(e,))
    assert risk.approval_matches(decision,i,p,c,NOW)
    assert not risk.approval_matches(decision,i.model_copy(update={'quantity':Decimal('6')}),p,c,NOW)
    assert not risk.approval_matches(decision,i,p.model_copy(update={'cash':Decimal('999')}),c,NOW)
    assert not risk.approval_matches(decision,i,p,c.model_copy(update={'version':2}),NOW)
    assert not risk.approval_matches(decision,i,p,c,NOW+timedelta(seconds=60))


def test_approval_binds_pending_reservations_and_clips_to_intent_expiry():
    risk = import_module('trdr.risk')
    i,p,c,e = inputs()
    i=i.model_copy(update={'expires_at':NOW+timedelta(seconds=10)})
    decision=risk.evaluate_risk(i,p,c,NOW,evidence=(e,))
    assert decision.valid_until == i.expires_at
    assert not risk.approval_matches(decision,i,p,c,NOW,pending=(i.model_copy(update={'intent_id':'pending'}),))


@pytest.mark.parametrize('part,changes,reason', [
    ('intent', {'created_at':None}, 'intent_invalid'),
    ('intent', {'expires_at':None}, 'intent_invalid'),
    ('intent', {'created_at':NOW.replace(tzinfo=None)}, 'intent_invalid'),
    ('intent', {'quantity':Decimal('NaN')}, 'intent_invalid'),
    ('portfolio', {'cash':Decimal('-1')}, 'portfolio_invalid'),
    ('policy', {'min_cash_fraction':'invalid'}, 'policy_invalid'),
])
def test_unsafe_model_copies_deny_without_crashing(part, changes, reason):
    decision = evaluate(**{part:changes})
    assert not decision.approved
    assert reason in decision.reasons


def test_signal_cannot_use_market_data_available_after_signal_time():
    decision = evaluate(intent={'signal_at':NOW-timedelta(minutes=1)})
    assert not decision.approved
    assert 'intent_invalid' in decision.reasons


def test_existing_unrelated_position_breach_blocks_new_exposure():
    other = Instrument(instrument_id='OTHER',symbol='OTHER',asset_class='crypto')
    position = Position(instrument=other,quantity='30',market_price='10',cost_basis='300')
    decision = evaluate(portfolio={'cash':Decimal('700'),'positions':(position,)})
    assert not decision.approved
    assert 'position_exposure_limit' in decision.reasons


def test_reserved_and_candidate_costs_cannot_cross_hard_loss_limits():
    decision = evaluate(intent={'estimated_cost':Decimal('101')})
    assert not decision.approved
    assert 'daily_loss_limit' in decision.reasons
    decision = evaluate(intent={'estimated_cost':Decimal('201')})
    assert not decision.approved
    assert 'drawdown_limit' in decision.reasons


def test_paper_mode_approval_is_recorded_and_consumable():
    risk = import_module('trdr.risk')
    i, p, c, e = inputs()
    i = i.model_copy(update={'mode': 'paper'})
    c = c.model_copy(update={'mode': 'paper', 'fixture': False})
    decision = risk.evaluate_risk(i, p, c, NOW, evidence=(e,))
    assert decision.approved, decision.reasons
    assert decision.mode == 'paper'
    assert risk.approval_matches(decision, i, p, c, NOW)


def test_paper_mode_requires_matching_intent_and_policy_modes():
    decision = evaluate(intent={'mode': 'paper'})
    assert not decision.approved
    assert 'mode_disabled' in decision.reasons


def test_naive_approval_consumption_time_fails_closed():
    risk=import_module('trdr.risk')
    i,p,c,e=inputs()
    decision=risk.evaluate_risk(i,p,c,NOW,evidence=(e,))
    assert not risk.approval_matches(decision,i,p,c,NOW.replace(tzinfo=None))


def test_execution_slippage_mark_loss_counts_against_limits_without_double_cash_reservation():
    decision = evaluate(intent={'expected_valuation_loss':Decimal('100')})
    assert not decision.approved
    assert 'daily_loss_limit' in decision.reasons
    assert decision.projected_cash == Decimal('949')
    i,p,c,e=inputs()
    pending=i.model_copy(update={'intent_id':'pending','expected_valuation_loss':Decimal('201')})
    decision=evaluate(pending=(pending,))
    assert 'drawdown_limit' in decision.reasons
    assert decision.projected_cash == Decimal('898')


def test_shorting_requires_policy_and_instrument_flags():
    i, _, _, _ = inputs()
    assert 'short_not_allowed' in evaluate(intent={'side': 'short'}).reasons

    decision = evaluate(intent={'side': 'short'}, policy={'allow_short': True})
    assert 'instrument_not_shortable' in decision.reasons

    shortable = i.instrument.model_copy(update={'shortable': True})
    decision = evaluate(
        intent={'side': 'short', 'instrument': shortable},
        policy={'allow_short': True},
    )
    assert 'instrument_not_marginable' in decision.reasons

    marginable = shortable.model_copy(update={'marginable': True})
    decision = evaluate(
        intent={'side': 'short', 'instrument': marginable},
        policy={'allow_short': True},
    )
    assert decision.approved, decision.reasons


def test_leverage_limit_denies():
    decision = evaluate(intent={'leverage': Decimal('3')})
    assert 'leverage_limit' in decision.reasons


def test_covering_requires_a_short_position():
    i, _, c, _ = inputs()
    instrument = i.instrument.model_copy(update={'shortable': True, 'marginable': True})
    short = Position(instrument=instrument, quantity='1', market_price='10', cost_basis='10', side='short')
    decision = evaluate(
        intent={'side': 'cover', 'instrument': instrument},
        portfolio={'cash': Decimal('990'), 'positions': (short,)},
        policy={'allow_short': True},
    )
    assert 'insufficient_position' in decision.reasons


def test_short_margin_fraction_is_validated_when_shorts_are_allowed():
    decision = evaluate(policy={'allow_short': True, 'short_margin_fraction': Decimal('0')})
    assert not decision.approved
    assert 'policy_invalid' in decision.reasons


def _shift_inputs_to(at):
    i, p, c, e = inputs()
    shift = at - NOW
    times = ('created_at', 'expires_at', 'signal_at', 'market_data_at', 'market_data_available_at')
    intent = i.model_copy(update={name: getattr(i, name) + shift for name in times})
    portfolio = p.model_copy(update={'as_of': p.as_of + shift})
    return intent, portfolio, c, e


def test_equity_sessions_use_the_exchange_calendar_not_fixture_windows():
    risk = import_module('trdr.risk')
    # 2025-01-04 is a Saturday; the policy's Mon-Fri 13:00-21:00 window would
    # have allowed it, but the exchange calendar must not.
    saturday = datetime(2025, 1, 4, 16, tzinfo=timezone.utc)
    intent, portfolio, policy, evidence = _shift_inputs_to(saturday)
    decision = risk.evaluate_risk(intent, portfolio, policy, saturday, evidence=(evidence,))
    assert 'market_closed' in decision.reasons

    crypto = intent.model_copy(update={'instrument': intent.instrument.model_copy(update={
        'instrument_id': 'BTC', 'symbol': 'BTC', 'asset_class': 'crypto', 'sector': 'crypto'})})
    crypto_policy = policy.model_copy(update={'allowed_instrument_ids': ('BTC',)})
    decision = risk.evaluate_risk(crypto, portfolio, crypto_policy, saturday, evidence=(evidence,))
    assert 'market_closed' not in decision.reasons


def test_equity_market_closed_on_an_exchange_holiday():
    risk = import_module('trdr.risk')
    new_years_day = datetime(2025, 1, 1, 16, tzinfo=timezone.utc)
    intent, portfolio, policy, evidence = _shift_inputs_to(new_years_day)
    decision = risk.evaluate_risk(intent, portfolio, policy, new_years_day, evidence=(evidence,))
    assert 'market_closed' in decision.reasons
