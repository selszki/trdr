"""Local synthetic replay with exact cash accounting and fresh risk at each fill.

The event adapter contains no networking and cannot place broker orders. Prices
are known, delayed samples; fills only use a later sample than the proposal.
"""
from dataclasses import dataclass, fields, is_dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from collections.abc import Mapping

from trdr.decisions import Fill, PortfolioSnapshot, Position, TradeIntent, digest
from trdr.risk import evaluate_risk
from trdr.strategies import STRATEGY_PARAMETERS, StrategySnapshot, aware, evaluate, positive, visible_bars

D = Decimal


@dataclass(frozen=True)
class ReplayCosts:
    fee: Decimal = D('1')
    slippage_fraction: Decimal = D('0.01')
    max_participation_fraction: Decimal = D('0.10')
    max_spread_bps: Decimal = D('50')

    def __post_init__(self):
        positive(self.fee, zero=True)
        positive(self.slippage_fraction, zero=True)
        positive(self.max_participation_fraction)
        positive(self.max_spread_bps, zero=True)
        if self.slippage_fraction >= 1 or self.max_participation_fraction > 1:
            raise ValueError('invalid execution cost fraction')


@dataclass(frozen=True)
class CorporateAction:
    action_id: str
    instrument_id: str
    kind: str
    effective_at: datetime
    available_at: datetime
    amount: Decimal
    ingested_at: datetime
    published_at: datetime

    def __post_init__(self):
        aware(self.effective_at)
        aware(self.available_at)
        aware(self.ingested_at)
        aware(self.published_at)
        if not self.published_at <= self.available_at <= self.ingested_at:
            raise ValueError("corporate action publication, availability, ingestion must be chronological")
        positive(self.amount, zero=True)


@dataclass(frozen=True)
class ReplayStep:
    at: datetime
    strategy_snapshot: StrategySnapshot
    corporate_actions: tuple[CorporateAction, ...] = ()

    def __post_init__(self):
        aware(self.at)
        if self.at != self.strategy_snapshot.as_of:
            raise ValueError('step and strategy clocks must agree')


def canonical(value):
    if hasattr(value, 'model_dump'):
        return value.model_dump(mode='json')
    if is_dataclass(value):
        return {f.name: canonical(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Mapping):
        return {key: canonical(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [canonical(item) for item in value]
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def content_hash(value):
    return sha256(json.dumps(canonical(value),sort_keys=True,separators=(',',':')).encode()).hexdigest()


def run_replay(steps: tuple[ReplayStep, ...], policy, costs: ReplayCosts) -> dict:
    """Freeze inputs, evaluate all sleeves, reserve pending intents, then simulate.

    Dividends here assume all held quantity qualifies on the supplied effective
    record date. Unknown actions, delisting and a split with pending orders fail
    closed rather than inventing an execution or entitlement.
    """
    if not steps:
        raise ValueError('at least one replay step required')
    if any(right.at < left.at for left, right in zip(steps,steps[1:])):
        raise ValueError('replay steps must be chronological')
    if policy.mode != 'replay' or not policy.fixture:
        raise ValueError('only an explicitly synthetic replay policy is supported')
    portfolio = steps[0].strategy_snapshot.portfolio
    if portfolio.as_of > steps[0].at:
        raise ValueError('future starting portfolio')
    initial_equity = portfolio.equity
    pending = {}
    seen = set()
    actions_seen = {}
    volume_used = {}
    journal, decisions, cards, timeline = [], [], [], []
    fees, slippage_cost, realized = D('0'), D('0'), D('0')
    last_day = steps[0].at.astimezone(timezone.utc).date()
    evidence_by_intent = {}

    def event(kind, at, intent=None, **detail):
        row = {'schema_version':1, 'event_schema':'simulation-event', 'event_id':f'event-{len(journal)+1:04d}', 'kind':kind, 'at':at.isoformat(), **detail}
        if intent:
            row.update(intent_id=intent.intent_id,sleeve=intent.sleeve,symbol=intent.instrument.symbol,side=intent.side)
        journal.append(row)

    def snapshot_at(at, **changes):
        nonlocal portfolio
        portfolio = portfolio.model_copy(update={'snapshot_id':f'snapshot-{at.isoformat()}-{len(journal)}','as_of':at,**changes})
        portfolio = portfolio.model_copy(update={'peak_equity':max(portfolio.peak_equity,portfolio.equity)})

    for step in steps:
        now = step.at
        if now.astimezone(timezone.utc).date() != last_day:
            # Anchor the new day to the prior known equity before opening marks,
            # so an overnight gap remains part of that day's measured loss.
            snapshot_at(now, day_start_equity=portfolio.equity, order_times=())
            last_day = now.astimezone(timezone.utc).date()
        positions = list(portfolio.positions)
        for action in step.corporate_actions:
            if action.action_id in actions_seen:
                if actions_seen[action.action_id] != content_hash(action):
                    raise ValueError('conflicting corporate action identity')
                continue
            if action.effective_at > now:
                continue
            if max(action.published_at, action.available_at, action.ingested_at) > now:
                raise ValueError('effective corporate action unavailable at replay clock')
            if action.kind not in ('split','dividend'):
                raise ValueError(f'unsupported corporate action: {action.kind}')
            if action.kind=='split' and (action.amount<=0 or any(i.instrument.instrument_id==action.instrument_id for i in pending.values())):
                raise ValueError('unsupported corporate action: split with pending order or invalid ratio')
            for index, position in enumerate(positions):
                if position.instrument.instrument_id != action.instrument_id:
                    continue
                if action.kind=='split':
                    positions[index]=position.model_copy(update={'quantity':position.quantity*action.amount,'market_price':position.market_price/action.amount,'cost_basis':position.cost_basis/action.amount})
                else:
                    payout=position.quantity*action.amount
                    portfolio=portfolio.model_copy(update={'cash':portfolio.cash+payout})
                    realized+=payout
            actions_seen[action.action_id] = content_hash(action)
            event('corporate_action',now,action_id=action.action_id,instrument_id=action.instrument_id,action=action.kind,amount=str(action.amount),source_hash=content_hash(action),published_at=action.published_at.isoformat(),available_at=action.available_at.isoformat(),ingested_at=action.ingested_at.isoformat())
        marked=[]
        data_snapshot=replace(step.strategy_snapshot,portfolio=portfolio)
        for position in positions:
            bars=visible_bars(data_snapshot,position.instrument)
            if not bars or now-bars[-1].market_at > timedelta(hours=2):
                raise ValueError(f'missing or stale point-in-time mark: {position.instrument.instrument_id}')
            marked.append(position.model_copy(update={'market_price':bars[-1].price}))
        snapshot_at(now,positions=tuple(marked))
        # Approvals are never reused. A price gap, changed loss state or reserved
        # exposure can deny a fill that had an approved proposal.
        for intent_id, original in tuple(pending.items()):
            if original.expires_at <= now:
                event('expired',now,original,reasons=['intent expired before eligible later sample'])
                pending.pop(intent_id)
                continue
            bars=visible_bars(data_snapshot,original.instrument)
            later=[b for b in bars if b.market_at > original.created_at]
            if not later:
                continue
            bar=later[-1]
            if bar.spread_fraction*10000 > costs.max_spread_bps or bar.volume<=0:
                event('no_fill',now,original,reasons=['spread or liquidity prevents a conservative fill'])
                continue
            volume_key=(original.instrument.instrument_id,bar.market_at)
            quantity=min(original.quantity,max(D('0'),bar.volume*costs.max_participation_fraction-volume_used.get(volume_key,D('0'))))
            if quantity<=0:
                continue
            fill_price=bar.price*(1+costs.slippage_fraction if original.side=='buy' else 1-costs.slippage_fraction)
            # This is a new valuation of the unchanged request ID, tied to a new
            # approval digest. No stale approval authorizes the changed content.
            execution=TradeIntent.model_validate({**original.model_dump(), 'quantity':quantity,
                'reference_price':fill_price,'estimated_cost':costs.fee,'expected_valuation_loss':quantity*abs(fill_price-bar.price),'created_at':now,
                'signal_at':now,'market_data_at':bar.market_at,'market_data_available_at':bar.available_at,
                'daily_volume':bar.volume,'spread_bps':bar.spread_fraction*10000})
            other_pending=tuple(i for key,i in pending.items() if key!=intent_id)
            decision=evaluate_risk(execution,portfolio,policy,now,evidence=evidence_by_intent[intent_id],pending=other_pending,
                seen_intent_ids=tuple(key for key in seen if key not in pending))
            decisions.append(decision.model_dump(mode='json'))
            if not decision.approved:
                event('fill_denied',now,original,reasons=list(decision.reasons),decision_id=decision.decision_id)
                pending.pop(intent_id)
                continue
            pos_by_id={p.instrument.instrument_id:p for p in portfolio.positions}
            old=pos_by_id.get(original.instrument.instrument_id)
            old_quantity=old.quantity if old else D('0')
            notional=quantity*fill_price
            cash=portfolio.cash
            if original.side=='buy':
                cash-=notional+costs.fee
                basis=((old_quantity*old.cost_basis if old else D('0'))+notional+costs.fee)/(old_quantity+quantity)
                new_quantity=old_quantity+quantity
            else:
                if not old or old_quantity<quantity or notional<costs.fee:
                    event('fill_denied',now,original,reasons=['sell quantity or proceeds invalid'])
                    pending.pop(intent_id)
                    continue
                cash+=notional-costs.fee
                basis=old.cost_basis
                realized+=notional-costs.fee-quantity*basis
                new_quantity=old_quantity-quantity
            if cash<0:
                event('fill_denied',now,original,reasons=['actual cash including execution costs insufficient'])
                pending.pop(intent_id)
                continue
            if new_quantity:
                pos_by_id[original.instrument.instrument_id]=Position(instrument=original.instrument,quantity=new_quantity,market_price=bar.price,cost_basis=basis)
            else:
                pos_by_id.pop(original.instrument.instrument_id,None)
            slip=quantity*abs(fill_price-bar.price)
            volume_used[volume_key]=volume_used.get(volume_key,D('0'))+quantity
            fees+=costs.fee
            slippage_cost+=slip
            fill=Fill(fill_id=f'fill-{len(journal)+1}',intent_id=intent_id,instrument_id=original.instrument.instrument_id,
                side=original.side,quantity=quantity,price=fill_price,fee=costs.fee,slippage=slip,filled_at=now)
            event('filled',now,original,quantity=str(quantity),price=str(fill_price),fee=str(costs.fee),slippage_cost=str(slip),
                created_at=original.created_at.isoformat(),market_at=bar.market_at.isoformat(),decision_id=decision.decision_id,
                execution_risk_approved=True,fill=fill.model_dump(mode='json'))
            snapshot_at(now,cash=cash,positions=tuple(pos_by_id[key] for key in sorted(pos_by_id)),order_times=portfolio.order_times+(now,))
            if quantity<original.quantity:
                pending[intent_id]=original.model_copy(update={'quantity':original.quantity-quantity,
                    'estimated_cost':costs.fee+(original.quantity-quantity)*original.reference_price*costs.slippage_fraction})
                event('partial',now,original,remaining_quantity=str(original.quantity-quantity))
            else:
                pending.pop(intent_id)
        fresh=replace(step.strategy_snapshot,portfolio=portfolio,fee=costs.fee,slippage_fraction=costs.slippage_fraction)
        for card in evaluate(fresh):
            cards.append(card)
            if not card.intent:
                event('abstained',now,idea_id=card.idea_id,sleeve=card.sleeve,reasons=[card.abstention_reason])
                continue
            intent=card.intent
            decision=evaluate_risk(intent,portfolio,policy,now,evidence=card.evidence,pending=tuple(pending.values()),seen_intent_ids=tuple(sorted(seen)))
            decisions.append(decision.model_dump(mode='json'))
            seen.add(intent.intent_id)
            event('risk_approved' if decision.approved else 'risk_denied',now,intent,reasons=list(decision.reasons),decision_id=decision.decision_id)
            if decision.approved:
                pending[intent.intent_id]=intent
                evidence_by_intent[intent.intent_id]=card.evidence
        gross=sum((p.market_value for p in portfolio.positions),D('0'))
        unrealized=sum((p.quantity*(p.market_price-p.cost_basis) for p in portfolio.positions),D('0'))
        timeline.append({'at':now.isoformat(),'cash':str(portfolio.cash),'equity':str(portfolio.equity),
            'gross_exposure':str(gross),'exposure':str(gross/portfolio.equity if portfolio.equity else D('0')),
            'drawdown':str(max(D('0'),1-portfolio.equity/portfolio.peak_equity)),'realized_pnl':str(realized),
            'unrealized_pnl':str(unrealized),'pending_count':len(pending)})
    for original in pending.values():
        event('unfilled',steps[-1].at,original,reasons=['end of replay without eligible fill; no fabricated outcome'])
    serialized_portfolio=portfolio.model_dump(mode='json')
    serialized_portfolio['equity']=str(portfolio.equity)
    return {'demo':True,'execution_enabled':False,'policy_label':'Synthetic fixture limits',
        'ideas':[c.model_dump(mode='json') for c in cards],'decisions':decisions,'journal':journal,
        'portfolio':serialized_portfolio,'timeline':timeline,
        'metadata':{'schema_version':1,'journal_schema':'simulation-event-v1; replay outcomes, separate from broker OrderEvent','evidence_level':'synthetic replay fixture','currency':'USD',
            'initial_equity':str(initial_equity),'net_return':str(portfolio.equity/initial_equity-1),
            'fees':str(fees),'slippage_cost':str(slippage_cost),'cost_assumptions':canonical(costs),
            'strategy_hash':content_hash({'parameters':STRATEGY_PARAMETERS,'source_hash':sha256(Path(__file__).with_name('strategies.py').read_bytes()).hexdigest()}),
            'data_hash':content_hash(steps),'policy_hash':digest(policy),'strategy_versions':STRATEGY_PARAMETERS,
            'run_start':steps[0].at.isoformat(),'run_end':steps[-1].at.isoformat(),
            'feeds':sorted({b.feed for s in steps for b in s.strategy_snapshot.bars}),
            'sample_times':sorted({b.market_at.isoformat() for s in steps for b in s.strategy_snapshot.bars}),
            'benchmark':{'definition':'Uninvested cash at the same starting equity; zero interest in fixture','final_equity':str(initial_equity)},
            'sample_size':len([j for j in journal if j['kind']=='filled']),
            'limitations':['Synthetic samples only; no statistical investment edge established.',
                'No order book, latency, market impact or broker observations.',
                'Dividends assume supplied record-date held quantity is eligible.',
                'Corporate action lineage is synthetic event content, not a primary-provider payload.',
                'Delisting and splits with pending orders fail closed.',
                'Cash benchmark only; scored multi-asset benchmarks deferred until real historical catalog.']}}
