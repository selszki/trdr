from datetime import datetime, timezone
from decimal import Decimal
from importlib import import_module

import pytest
from pydantic import ValidationError


def instrument_data():
    return dict(instrument_id='ABC', symbol='ABC', asset_class='equity', sector='technology')


def test_decision_contracts_are_immutable_exact_and_versioned():
    d = import_module('trdr.decisions')
    instrument = d.Instrument(**instrument_data())
    p = d.Position(instrument=instrument, quantity='2.5', market_price='10.10', cost_basis='20')
    assert p.market_value == Decimal('25.250')
    assert p.model_dump(mode='json')['quantity'] == '2.5'
    assert p.schema_version == 2
    with pytest.raises(ValidationError):
        p.quantity = Decimal('3')
    for invalid in [float('nan'), 2.5, 'NaN', '-1']:
        with pytest.raises(ValidationError):
            d.Position(instrument=instrument, quantity=invalid, market_price='10', cost_basis='20')
    with pytest.raises(ValidationError):
        d.Instrument(**instrument_data(), schema_version=3)


def test_evidence_requires_hash_provenance_and_monotone_aware_times():
    d = import_module('trdr.decisions')
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    values = dict(evidence_id='e1', source_url='https://example.test/filing', source_hash='a'*64,
                  label='fact', claim='Revenue', published_at=now, available_at=now, ingested_at=now)
    evidence = d.Evidence(**values)
    assert d.digest(evidence) == d.digest(d.Evidence(**values))
    for change in [dict(published_at=now.replace(tzinfo=None)), dict(source_hash='bad'),
                   dict(available_at=now.replace(year=2024)), dict(ingested_at=now.replace(year=2024))]:
        with pytest.raises(ValidationError):
            d.Evidence(**(values | change))


def test_portfolio_rejects_duplicate_positions_and_uses_exact_equity():
    d = import_module('trdr.decisions')
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    p = d.Position(instrument=d.Instrument(**instrument_data()), quantity='2', market_price='10', cost_basis='15')
    values = dict(snapshot_id='s1', as_of=now, cash='80', positions=(p,), day_start_equity='100', peak_equity='100')
    snapshot = d.PortfolioSnapshot(**values)
    assert snapshot.equity == Decimal('100')
    assert isinstance(snapshot.positions, tuple)
    with pytest.raises(ValidationError):
        d.PortfolioSnapshot(**(values | dict(positions=(p,p))))


def test_journal_contracts_preserve_costs_and_risk_bindings():
    d = import_module('trdr.decisions')
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    fill = d.Fill(fill_id='f1', intent_id='i1', instrument_id='ABC', side='buy', quantity='1', price='10', fee='0.25', slippage='0.01', filled_at=now)
    event = d.OrderEvent(event_id='o1', intent_id='i1', event_type='filled', occurred_at=now, detail='Replay fill', fill=fill)
    assert event.fill.fee == Decimal('0.25')
    reconciliation = d.Reconciliation(reconciliation_id='r1', as_of=now, snapshot_id='s1', matched=True, discrepancies=())
    assert reconciliation.matched


def test_fixture_evidence_url_is_locally_inspectable_without_arbitrary_relative_paths():
    d = import_module('trdr.decisions')
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    values = dict(evidence_id='e1', source_url='/api/v1/replay/evidence/e1', source_hash='a'*64,
                  label='fact', claim='Fixture', published_at=now, available_at=now, ingested_at=now)
    assert d.Evidence(**values).source_url == '/api/v1/replay/evidence/e1'
    with pytest.raises(ValidationError):
        d.Evidence(**(values | dict(source_url='/other/path')))


def test_nonnumeric_decimal_text_is_a_validation_error():
    d = import_module('trdr.decisions')
    with pytest.raises(ValidationError):
        d.Position(instrument=d.Instrument(**instrument_data()), quantity='invalid', market_price='10', cost_basis='20')


def test_abstention_card_carries_sleeve_without_an_intent():
    d=import_module('trdr.decisions')
    card=d.IdeaCard(idea_id='abstain',sleeve='protection',thesis='Hold cash',opposing_case='Inflation',
                    invalidation='New exposure',alternatives=('No action',),evidence=(),residual_risk='Cash risk',
                    abstention_reason='No eligible reduction')
    assert card.sleeve == 'protection'
    assert card.intent is None


def test_action_card_sleeve_must_match_intent():
    d=import_module('trdr.decisions')
    now=datetime(2025,1,1,tzinfo=timezone.utc)
    from datetime import timedelta
    intent=d.TradeIntent(intent_id='i1',instrument=d.Instrument(**instrument_data()),sleeve='fundamental',
                         side='buy',quantity='1',reference_price='10',daily_volume='100000',spread_bps='5',
                         market_data_available_at=now,created_at=now,expires_at=now+timedelta(minutes=1),
                         signal_at=now,market_data_at=now-timedelta(minutes=15),feed='SIP',strategy_id='s1',
                         strategy_version=1,evidence_ids=('e1',),holding_period_hours=24)
    with pytest.raises(ValidationError):
        d.IdeaCard(idea_id='bad-sleeve',sleeve='tactical',intent=intent,thesis='Fixture',opposing_case='Fixture',
                   invalidation='Fixture',alternatives=('Hold',),evidence=(),residual_risk='Fixture')


def test_short_position_has_signed_market_value_and_reduces_equity():
    d = import_module('trdr.decisions')
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    instrument = d.Instrument(**instrument_data(), shortable=True, marginable=True)
    short = d.Position(
        instrument=instrument, quantity='2', market_price='10', cost_basis='20',
        side='short',
    )
    assert short.signed_quantity == Decimal('-2')
    assert short.market_value == Decimal('-20')
    portfolio = d.PortfolioSnapshot(
        snapshot_id='s1', as_of=now, cash='100', positions=(short,),
        day_start_equity='100', peak_equity='100',
    )
    assert portfolio.equity == Decimal('80')
