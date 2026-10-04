"""Frozen synthetic M2 workflow fixture; no actual company recommendation."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json

from trdr.decisions import Evidence, Instrument, PortfolioSnapshot, Position, RiskPolicy
from trdr.replay import ReplayCosts, ReplayStep, run_replay
from trdr.strategies import MarketBar, Metric, StrategySnapshot

D = Decimal
START = datetime(2026,10,1,13,30,tzinfo=timezone.utc)


def demo_evidence() -> list[dict]:
    """Source records include the exact immutable bytes hashed by each claim."""
    payloads = (
        ('fixture-financials','fact',{'synthetic':True,'instrument':'SYNTH','revenue_growth':'0.15','fcf_margin':'0.20','debt_multiple':'1'},
         'Synthetic financial fixture: revenue growth 15%, free cash flow margin 20%, debt multiple 1.'),
        ('fixture-valuation','estimate',{'synthetic':True,'instrument':'SYNTH','fair_value':'150','currency':'USD','method':'declared fixture estimate, not a valuation model'},
         'Synthetic valuation estimate is 150 USD; this is a model estimate, not a reported fact.'),
        ('fixture-market','fact',{'synthetic':True,'equity_feed':'SIP','equity_price':'100','crypto_previous':'19000','crypto_latest':'20000','market_at':(START-timedelta(minutes=15)).isoformat()},
         'Synthetic delayed SIP equity sample 100 USD; spot crypto known samples 19000 and 20000 USD.'),
    )
    rows=[]
    at=START-timedelta(days=1)
    for identity,label,payload,claim in payloads:
        raw=json.dumps(payload,sort_keys=True,separators=(',',':'))
        published=START-timedelta(minutes=15) if identity=='fixture-market' else at
        available=START if identity=='fixture-market' else at+timedelta(minutes=1)
        ingested=START if identity=='fixture-market' else at+timedelta(minutes=2)
        record=Evidence(evidence_id=identity,source_url=f'/api/v1/replay/evidence/{identity}',source_hash=sha256(raw.encode()).hexdigest(),
            label=label,claim=claim,published_at=published,available_at=available,ingested_at=ingested)
        rows.append({**record.model_dump(mode='json'),'payload':raw,'synthetic':True})
    return rows


def demo_inputs():
    stock=Instrument(instrument_id='SYNTH',symbol='SYNTH',asset_class='equity',sector='synthetic-industrials')
    crypto=Instrument(instrument_id='BTC/USD',symbol='BTC/USD',asset_class='crypto',sector='crypto')
    portfolio=PortfolioSnapshot(snapshot_id='fixture-initial',as_of=START,cash=D('9000'),
        positions=(Position(instrument=stock,quantity=D('10'),market_price=D('100'),cost_basis=D('100')),),
        day_start_equity=D('10000'),peak_equity=D('10000'))
    # Strict contracts validate Python timestamps, so decode through JSON mode.
    evidence=tuple(Evidence.model_validate_json(json.dumps({key:value for key,value in row.items() if key not in ('payload','synthetic')}))
                   for row in demo_evidence())
    def bar(identity,instrument,price,market_at):
        return MarketBar(identity,instrument,D(price),market_at,market_at+timedelta(minutes=15),market_at+timedelta(minutes=15),
            'SIP' if instrument=='SYNTH' else 'synthetic_spot',volume=D('1000000'))
    bars=(bar('stock-1','SYNTH','100',START-timedelta(minutes=15)),
        bar('crypto-0','BTC/USD','19000',START-timedelta(hours=1,minutes=15)),
        bar('crypto-1','BTC/USD','20000',START-timedelta(minutes=15)))
    financials=json.loads(next(row['payload'] for row in demo_evidence() if row['evidence_id']=='fixture-financials'))
    valuation=json.loads(next(row['payload'] for row in demo_evidence() if row['evidence_id']=='fixture-valuation'))
    metrics={key:Metric(D(financials[key]),'fixture-financials') for key in ('revenue_growth','fcf_margin','debt_multiple')}
    metrics['fair_value']=Metric(D(valuation['fair_value']),'fixture-valuation')
    snapshot=StrategySnapshot(START,portfolio,stock,crypto,bars,evidence,metrics)
    fill_market=START+timedelta(hours=1)
    fill_bars=bars+(bar('stock-2','SYNTH','100',fill_market),bar('crypto-2','BTC/USD','20000',fill_market))
    final_market=START+timedelta(hours=2)
    final_bars=fill_bars+(bar('stock-3','SYNTH','110',final_market),bar('crypto-3','BTC/USD','22000',final_market))
    steps=(ReplayStep(START,snapshot),
        ReplayStep(fill_market+timedelta(minutes=15),replace(snapshot,as_of=fill_market+timedelta(minutes=15),bars=fill_bars,evaluate_sleeves=False)),
        ReplayStep(final_market+timedelta(minutes=15),replace(snapshot,as_of=final_market+timedelta(minutes=15),bars=final_bars,evaluate_sleeves=False)))
    policy=RiskPolicy(policy_id='synthetic-policy-v1',version=1,fixture=True,mode='replay',allowed_instrument_ids=('SYNTH','BTC/USD'),
        max_order_notional=D('2000'),max_position_fraction=D('0.50'),max_asset_fraction=D('0.70'),max_sector_fraction=D('0.70'),
        max_total_exposure_fraction=D('0.90'),max_spread_bps=D('50'),min_daily_volume=D('100000'),
        market_open_utc_minute=13*60,market_close_utc_minute=21*60,market_weekdays=(0,1,2,3,4),
        max_daily_loss_fraction=D('0.10'),max_drawdown_fraction=D('0.20'),min_cash_fraction=D('0.20'),
        max_orders_per_day=8,max_data_age_seconds=7200,max_portfolio_age_seconds=300,approval_ttl_seconds=60)
    return steps,policy,ReplayCosts()


def run_demo() -> dict:
    steps,policy,costs=demo_inputs()
    report=run_replay(steps,policy,costs)
    report['evidence']=demo_evidence()
    report['policy']=policy.model_dump(mode='json')
    return report
