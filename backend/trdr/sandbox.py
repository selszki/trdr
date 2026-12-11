"""Run a deterministic backtest over stored bars and record it as knowledge.

Results are labeled ``estimate``: a simulation is not an observed fill and never
an investment claim.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime

from trdr.backtest import BacktestConfig, BacktestResult, run_backtest
from trdr.knowledge import KnowledgeStore
from trdr.marketdata import BarStore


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
