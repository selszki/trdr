"""Durable decision journal: intents, risk decisions and portfolio snapshots."""

from __future__ import annotations

from psycopg import Connection
from psycopg.types.json import Jsonb

from trdr.decisions import PortfolioSnapshot, RiskDecision, TradeIntent, digest


class DecisionJournal:
    def __init__(self, conn: Connection):
        self.conn = conn

    def record_portfolio(self, snapshot: PortfolioSnapshot) -> None:
        self.conn.execute(
            """INSERT INTO portfolio_snapshots
               (snapshot_id, as_of, equity, cash, snapshot, created_at)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (snapshot_id) DO NOTHING""",
            (
                snapshot.snapshot_id,
                snapshot.as_of,
                snapshot.equity,
                snapshot.cash,
                Jsonb(snapshot.model_dump(mode="json")),
                snapshot.as_of,
            ),
        )
        for position in snapshot.positions:
            self.conn.execute(
                """INSERT INTO positions
                   (snapshot_id, instrument_id, quantity, market_price, cost_basis, side)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   ON CONFLICT (snapshot_id, instrument_id) DO NOTHING""",
                (
                    snapshot.snapshot_id,
                    position.instrument.instrument_id,
                    position.quantity,
                    position.market_price,
                    position.cost_basis,
                    position.side,
                ),
            )
        self.conn.commit()

    def record_intent(self, intent: TradeIntent) -> None:
        self.conn.execute(
            """INSERT INTO trade_intents
               (intent_id, schema_version, intent, digest, created_at)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (intent_id) DO NOTHING""",
            (
                intent.intent_id,
                intent.schema_version,
                Jsonb(intent.model_dump(mode="json")),
                digest(intent),
                intent.created_at,
            ),
        )
        self.conn.commit()

    def record_risk(self, decision: RiskDecision) -> None:
        self.conn.execute(
            """INSERT INTO risk_decisions
               (decision_id, intent_id, approved, reasons, mode, decision, digest,
                evaluated_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (decision_id) DO NOTHING""",
            (
                decision.decision_id,
                decision.intent_id,
                decision.approved,
                list(decision.reasons),
                decision.mode,
                Jsonb(decision.model_dump(mode="json")),
                digest(decision),
                decision.evaluated_at,
            ),
        )
        self.conn.commit()
