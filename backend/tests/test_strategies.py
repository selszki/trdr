from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D


def test_three_sleeves_emit_evidence_action_and_opposing_case():
    from trdr.demo_replay import demo_inputs
    from trdr.strategies import evaluate
    steps, _, _ = demo_inputs()
    cards = evaluate(steps[0].strategy_snapshot)
    assert {card.intent.sleeve for card in cards if card.intent} == {'fundamental', 'tactical', 'protection'}
    for card in cards:
        assert card.thesis and card.opposing_case and card.invalidation and card.evidence
        assert card.intent.evidence_ids == tuple(e.evidence_id for e in card.evidence)
        assert card.intent.market_data_at <= card.intent.created_at - timedelta(minutes=15) or card.intent.instrument.asset_class == 'crypto'


def test_future_revision_and_late_ingestion_prevent_action():
    from trdr.demo_replay import demo_inputs
    from trdr.strategies import evaluate
    steps, _, _ = demo_inputs()
    snapshot = steps[0].strategy_snapshot
    bad = tuple(e.model_copy(update={'ingested_at': snapshot.as_of + timedelta(seconds=1)}) for e in snapshot.evidence)
    cards = evaluate(replace(snapshot, evidence=bad))
    assert all(c.intent is None for c in cards)
    assert all(c.abstention_reason for c in cards)


def test_missing_metrics_and_insufficient_tactical_bars_abstain():
    from trdr.demo_replay import demo_inputs
    from trdr.strategies import evaluate
    steps, _, _ = demo_inputs()
    snapshot = replace(steps[0].strategy_snapshot, metrics={}, bars=())
    cards = evaluate(snapshot)
    assert all(c.intent is None for c in cards)


def test_strategy_intents_repeat_without_mutating_input():
    from trdr.demo_replay import demo_inputs
    from trdr.strategies import evaluate
    steps, _, _ = demo_inputs()
    snapshot = steps[0].strategy_snapshot
    assert evaluate(snapshot) == evaluate(snapshot)
    assert snapshot.portfolio.cash == D('9000')


def test_conflicting_source_identity_abstains_without_sizing_on_unsupported_claims():
    from trdr.demo_replay import demo_inputs
    from trdr.strategies import evaluate
    steps,_,_=demo_inputs()
    snapshot=steps[0].strategy_snapshot
    conflict=snapshot.evidence[0].model_copy(update={'claim':'Contradictory replacement source value'})
    cards=evaluate(replace(snapshot,evidence=snapshot.evidence+(conflict,)))
    assert all(card.intent is None for card in cards)
    assert all('conflicting' in card.abstention_reason.lower() for card in cards)
