from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
import json
import pytest


def test_three_sleeves_replay_exact_cash_costs_and_outcomes():
    from trdr.demo_replay import run_demo
    report = run_demo()
    json.dumps(report)
    assert report['demo'] and not report['execution_enabled']
    assert report['policy_label'] == 'Synthetic fixture limits'
    filled = [j for j in report['journal'] if j['kind'] == 'filled']
    assert {j['sleeve'] for j in filled} == {'fundamental', 'tactical', 'protection'}
    assert len(filled) == 3
    # Stock: buy 5 at 101 + 1 fee; crypto buy .01 at 20200 + 1;
    # protection: sell 2 at 99 - 1. Final marks: stock110, crypto22000.
    assert D(report['portfolio']['cash']) == D('8488')
    assert D(report['portfolio']['equity']) == D('10138')
    assert D(report['metadata']['fees']) == D('3')
    assert D(report['metadata']['slippage_cost']) == D('9')
    assert D(report['timeline'][-1]['realized_pnl']) == D('-3.8')
    assert D(report['timeline'][-1]['unrealized_pnl']) == D('141.8')
    assert all(j['market_at'] > j['created_at'] for j in filled)
    assert all(j['execution_risk_approved'] for j in filled)


def test_replay_reproducibility_and_version_hashes():
    from trdr.demo_replay import run_demo
    left, right = run_demo(), run_demo()
    assert left == right
    assert len(left['metadata']['strategy_hash']) == 64
    assert len(left['metadata']['data_hash']) == 64
    assert len(left['metadata']['policy_hash']) == 64
    assert left['metadata']['evidence_level'] == 'synthetic replay fixture'


def test_same_bar_cannot_fill_and_future_marks_are_excluded():
    from trdr.demo_replay import demo_inputs
    from trdr.replay import run_replay
    steps, policy, costs = demo_inputs()
    report = run_replay(steps[:1], policy, costs)
    assert not any(j['kind'] == 'filled' for j in report['journal'])
    assert D(report['portfolio']['equity']) == D('10000')
    snapshot = steps[0].strategy_snapshot
    future = replace(snapshot.bars[-1], price=D('99999'), available_at=snapshot.as_of+timedelta(days=1), ingested_at=snapshot.as_of+timedelta(days=1))
    changed = replace(steps[0], strategy_snapshot=replace(snapshot, bars=snapshot.bars+(future,)))
    assert run_replay((changed,), policy, costs)['portfolio'] == report['portfolio']


def test_duplicate_intents_are_journaled_and_never_refilled():
    from trdr.demo_replay import demo_inputs
    from trdr.replay import run_replay
    steps, policy, costs = demo_inputs()
    replayed = run_replay((steps[0], steps[0], *steps[1:]), policy, costs)
    assert len([j for j in replayed['journal'] if j['kind'] == 'filled']) == 3
    assert any('duplicate' in ' '.join(j.get('reasons', [])) for j in replayed['journal'])


def test_split_and_dividend_preserve_wealth_and_adjust_cost_basis():
    from trdr.demo_replay import demo_inputs
    from trdr.replay import CorporateAction, run_replay
    steps, policy, costs = demo_inputs()
    first = steps[0]
    snapshot = replace(first.strategy_snapshot, evaluate_sleeves=False)
    split = CorporateAction('split-1', 'SYNTH', 'split', snapshot.as_of, snapshot.as_of, D('2'), snapshot.as_of, snapshot.as_of)
    bars = tuple(replace(b, price=b.price / 2) if b.instrument_id == 'SYNTH' else b for b in snapshot.bars)
    split_report = run_replay((replace(first, strategy_snapshot=replace(snapshot,bars=bars), corporate_actions=(split,)),), policy, costs)
    position = split_report['portfolio']['positions'][0]
    assert D(position['quantity']) == 20 and D(position['cost_basis']) == 50
    assert D(split_report['portfolio']['equity']) == 10000
    dividend = CorporateAction('div-1','SYNTH','dividend',snapshot.as_of,snapshot.as_of,D('2'),snapshot.as_of,snapshot.as_of)
    div_report = run_replay((replace(first,strategy_snapshot=snapshot,corporate_actions=(dividend,)),), policy, costs)
    assert D(div_report['portfolio']['cash']) == 9020


def test_unsupported_delisting_stops_replay_without_fabricated_liquidation():
    from trdr.demo_replay import demo_inputs
    from trdr.replay import CorporateAction, run_replay
    steps, policy, costs = demo_inputs()
    action = CorporateAction('delist-1','SYNTH','delisting',steps[0].at,steps[0].at,D('0'),steps[0].at,steps[0].at)
    with pytest.raises(ValueError, match='unsupported corporate action'):
        run_replay((replace(steps[0],corporate_actions=(action,)),),policy,costs)


def test_pending_exposure_denies_second_buy_under_fixture_order_limit():
    from trdr.demo_replay import demo_inputs
    from trdr.replay import run_replay
    steps, policy, costs = demo_inputs()
    constrained = policy.model_copy(update={'max_orders_per_day':1})
    report = run_replay(steps,constrained,costs)
    assert len([j for j in report['journal'] if j['kind']=='filled']) <= 1
    assert any(not d['approved'] for d in report['decisions'])


def test_fee_sensitivity_and_price_gap_rechecks_cash_before_fill():
    from trdr.demo_replay import demo_inputs
    from trdr.replay import run_replay
    steps, policy, costs = demo_inputs()
    report = run_replay(steps,policy,replace(costs,fee=D('2')))
    assert D(report['portfolio']['cash']) == D('8485')
    assert D(report['metadata']['fees']) == D('6')
    gap_bars=tuple(replace(b,price=b.price*100) for b in steps[1].strategy_snapshot.bars)
    gap_step=replace(steps[1],strategy_snapshot=replace(steps[1].strategy_snapshot,bars=gap_bars))
    gap_report=run_replay((steps[0],gap_step),policy,costs)
    assert not any(j['kind']=='filled' and j['side']=='buy' for j in gap_report['journal'])
    assert any(j['kind']=='fill_denied' for j in gap_report['journal'])


def test_partial_fill_respects_liquidity_and_does_not_reuse_the_same_bar():
    from trdr.demo_replay import demo_inputs
    from trdr.replay import run_replay
    steps, policy, costs = demo_inputs()
    # 10 units of next-bar volume and 10% participation permits only one share.
    thin_bars=tuple(replace(b,volume=D('10')) if b.instrument_id=='SYNTH' else b for b in steps[1].strategy_snapshot.bars)
    thin=replace(steps[1],strategy_snapshot=replace(steps[1].strategy_snapshot,bars=thin_bars))
    low_volume_policy=policy.model_copy(update={'min_daily_volume':D('1')})
    report=run_replay((steps[0],thin,thin),low_volume_policy,costs)
    fills=[j for j in report['journal'] if j['kind']=='filled' and j['symbol']=='SYNTH']
    assert [D(j['quantity']) for j in fills] == [D('1')]
    assert len([j for j in report['journal'] if j['kind']=='partial'])==1
    assert len([j for j in report['journal'] if j['kind']=='unfilled'])==2


def test_daily_loss_and_drawdown_recheck_block_previously_approved_orders():
    from trdr.demo_replay import demo_inputs
    from trdr.replay import run_replay
    steps,policy,costs=demo_inputs()
    dropped=tuple(replace(b,price=b.price/D('10')) if b.instrument_id=='SYNTH' else b for b in steps[1].strategy_snapshot.bars)
    strict=policy.model_copy(update={'max_daily_loss_fraction':D('0.05'),'max_drawdown_fraction':D('0.05')})
    step=replace(steps[1],strategy_snapshot=replace(steps[1].strategy_snapshot,bars=dropped))
    report=run_replay((steps[0],step),strict,costs)
    assert len([j for j in report['journal'] if j['kind']=='risk_approved'])==3
    assert not any(j['kind']=='filled' for j in report['journal'])
    assert any('daily_loss_limit' in j.get('reasons',[]) and 'drawdown_limit' in j.get('reasons',[]) for j in report['journal'])
    assert D(report['timeline'][-1]['drawdown'])==D('0.09')


def test_future_ingested_mark_is_not_eligible_for_fills_or_portfolio_value():
    from trdr.demo_replay import demo_inputs
    from trdr.replay import run_replay
    steps,policy,costs=demo_inputs()
    future=tuple(replace(b,price=D('999999'),ingested_at=steps[1].at+timedelta(days=1)) if b.market_at>steps[0].at else b for b in steps[1].strategy_snapshot.bars)
    step=replace(steps[1],strategy_snapshot=replace(steps[1].strategy_snapshot,bars=future))
    report=run_replay((steps[0],step),policy,costs)
    assert not any(j['kind']=='filled' for j in report['journal'])
    assert D(report['portfolio']['equity'])==10000


def test_missing_next_bar_abstains_and_expiry_has_auditable_reason():
    from trdr.demo_replay import demo_inputs
    from trdr.replay import run_replay,ReplayStep
    steps,policy,costs=demo_inputs()
    end=steps[0].at+timedelta(hours=2)
    bars=tuple(replace(b,market_at=end-timedelta(minutes=15),available_at=end,ingested_at=end) for b in steps[0].strategy_snapshot.bars)
    snapshot=replace(steps[0].strategy_snapshot,as_of=end,bars=bars,evaluate_sleeves=False)
    report=run_replay((steps[0],ReplayStep(end,snapshot)),policy,costs)
    assert len([j for j in report['journal'] if j['kind']=='expired'])==3
    assert not any(j['kind']=='filled' for j in report['journal'])


def test_late_ingested_corporate_action_fails_closed_and_repeated_dividend_is_idempotent():
    from trdr.demo_replay import demo_inputs
    from trdr.replay import CorporateAction,run_replay
    steps,policy,costs=demo_inputs()
    now=steps[0].at
    snapshot=replace(steps[0].strategy_snapshot,evaluate_sleeves=False)
    dividend=CorporateAction('dividend-1','SYNTH','dividend',now,now,D('2'),now+timedelta(minutes=1),now)
    step=replace(steps[0],strategy_snapshot=snapshot,corporate_actions=(dividend,))
    with pytest.raises(ValueError,match='unavailable'):
        run_replay((step,),policy,costs)
    valid=replace(dividend,ingested_at=now)
    step=replace(step,corporate_actions=(valid,))
    report=run_replay((step,step),policy,costs)
    assert D(report['portfolio']['cash'])==9020
    assert len([j for j in report['journal'] if j['kind']=='corporate_action'])==1


def test_execution_slippage_loss_crossing_threshold_denies_before_cash_changes():
    from trdr.demo_replay import demo_inputs
    from trdr.replay import run_replay
    steps,policy,costs=demo_inputs()
    # Initial total proposed losses: 6+3+3=12 on10000, below15 cap.
    # Later crypto gaps5x: realized execution loss is 10 slippage+1 fee,
    # plus already-filled stock loss6 and pending protection loss3 =>20.
    strict=policy.model_copy(update={'max_daily_loss_fraction':D('0.0015')})
    bars=tuple(replace(b,price=b.price*5) if b.instrument_id=='BTC/USD' and b.market_at>steps[0].at else b for b in steps[1].strategy_snapshot.bars)
    step=replace(steps[1],strategy_snapshot=replace(steps[1].strategy_snapshot,bars=bars))
    report=run_replay((steps[0],step),strict,costs)
    assert len([j for j in report['journal'] if j['kind']=='risk_approved'])==3
    assert not any(j['kind']=='filled' and j['sleeve']=='tactical' for j in report['journal'])
    assert any(j['kind']=='fill_denied' and j['sleeve']=='tactical' and 'daily_loss_limit' in j['reasons'] for j in report['journal'])


def test_fixture_source_market_timestamp_never_precedes_its_actual_sample():
    from datetime import datetime
    from trdr.demo_replay import demo_evidence
    row=next(row for row in demo_evidence() if row['evidence_id']=='fixture-market')
    sample=datetime.fromisoformat(json.loads(row['payload'])['market_at'])
    assert datetime.fromisoformat(row['published_at']) >= sample
    assert datetime.fromisoformat(row['available_at']) >= sample+timedelta(minutes=15)
    for record in demo_evidence():
        from hashlib import sha256
        assert sha256(record['payload'].encode()).hexdigest()==record['source_hash']


def test_new_day_loss_anchor_keeps_overnight_gap_and_peak_history():
    from trdr.demo_replay import demo_inputs
    from trdr.replay import run_replay,ReplayStep
    steps,policy,costs=demo_inputs()
    first=replace(steps[0],strategy_snapshot=replace(steps[0].strategy_snapshot,evaluate_sleeves=False))
    next_day=steps[0].at+timedelta(days=1)
    bars=tuple(replace(b,price=b.price/D('10') if b.instrument_id=='SYNTH' else b.price,
        market_at=b.market_at+timedelta(days=1),available_at=b.available_at+timedelta(days=1),ingested_at=b.ingested_at+timedelta(days=1)) for b in steps[0].strategy_snapshot.bars)
    snapshot=replace(steps[0].strategy_snapshot,as_of=next_day,bars=bars)
    strict=policy.model_copy(update={'max_daily_loss_fraction':D('0.05')})
    report=run_replay((first,ReplayStep(next_day,snapshot)),strict,costs)
    assert not any(d['approved'] for d in report['decisions'])
    assert all('daily_loss_limit' in d['reasons'] for d in report['decisions'])
    assert D(report['portfolio']['day_start_equity'])==10000
    assert D(report['portfolio']['peak_equity'])==10000
    assert D(report['timeline'][-1]['drawdown'])==D('0.09')


def test_simulation_journal_version_and_abstention_sleeve_remain_auditable():
    from trdr.demo_replay import demo_inputs
    from trdr.replay import run_replay
    steps,policy,costs=demo_inputs()
    first=replace(steps[0],strategy_snapshot=replace(steps[0].strategy_snapshot,metrics={}))
    report=run_replay((first,),policy,costs)
    abstention=next(j for j in report['journal'] if j['kind']=='abstained')
    assert abstention['sleeve']=='fundamental'
    assert all(j['schema_version']==1 and j['event_schema']=='simulation-event' for j in report['journal'])
