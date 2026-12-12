"""Order management: approved intent -> broker order -> durable journal.

The OMS is the only component allowed to call a broker adapter. It refuses an
intent unless a matching, unexpired approval is presented, derives a
deterministic client order id so retries cannot duplicate an order, and records
every state change in ``order_events``.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Sequence

from psycopg import Connection

from trdr.broker.base import BrokerAdapter, BrokerOrder, OrderRequest
from trdr.clock import Clock, SystemClock
from trdr.decisions import Evidence, RiskDecision, RiskPolicy, TradeIntent, digest
from trdr.guards import MAX_DAY_TRADES_IN_WINDOW, PDT_EQUITY_THRESHOLD
from trdr.risk import _reservation_digest, evaluate_risk


TERMINAL = frozenset({"filled", "cancelled", "rejected", "expired"})

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "proposed": frozenset({"submitted", "acknowledged", "rejected", "unknown"}),
    "submitted": frozenset(
        {"acknowledged", "rejected", "partially_filled", "filled", "cancelled", "expired", "unknown"}
    ),
    "acknowledged": frozenset(
        {"partially_filled", "filled", "cancelled", "rejected", "expired", "unknown"}
    ),
    "partially_filled": frozenset({"partially_filled", "filled", "cancelled", "expired", "unknown"}),
    "unknown": frozenset(
        {"submitted", "acknowledged", "partially_filled", "filled", "cancelled", "rejected", "expired"}
    ),
    "filled": frozenset(),
    "cancelled": frozenset(),
    "rejected": frozenset(),
    "expired": frozenset(),
}

_ORDER_COLUMNS = (
    "order_id, client_order_id, intent_id, risk_decision_id, instrument_id, symbol, "
    "side, quantity, order_type, time_in_force, status, broker_order_id, "
    "filled_quantity, average_price, created_at, updated_at"
)


class OmsError(RuntimeError):
    """A fail-closed OMS refusal."""


class KillSwitchEngaged(OmsError):
    pass


class InvalidTransition(OmsError):
    pass


class BrokerSubmissionError(OmsError):
    pass


@dataclass(frozen=True)
class OrderRecord:
    order_id: str
    client_order_id: str
    intent_id: str
    risk_decision_id: str
    instrument_id: str
    symbol: str
    side: str
    quantity: Decimal
    order_type: str
    time_in_force: str
    status: str
    broker_order_id: str | None
    filled_quantity: Decimal
    average_price: Decimal | None
    created_at: datetime
    updated_at: datetime


def client_order_id(intent: TradeIntent, decision: RiskDecision) -> str:
    payload = f"{digest(intent)}:{decision.decision_id}"
    return "trdr-" + hashlib.sha256(payload.encode()).hexdigest()[:32]


class OrderManager:
    def __init__(
        self,
        conn: Connection,
        broker: BrokerAdapter,
        clock: Clock | None = None,
        *,
        origin: str = "live",
    ):
        if origin not in ("live", "sandbox"):
            raise ValueError("origin must be live or sandbox")
        self.conn = conn
        self.broker = broker
        self.clock = clock or SystemClock()
        self.origin = origin

    def submit(
        self,
        intent: TradeIntent,
        decision: RiskDecision,
        *,
        actor: str,
        portfolio: Any | None = None,
        pending: tuple[TradeIntent, ...] = (),
        policy: RiskPolicy | None = None,
        evidence: tuple[Evidence, ...] = (),
        equity: Decimal | None = None,
        time_in_force: str = "day",
    ) -> OrderRecord:
        now = self._now()
        _validate_approval(intent, decision, now)
        if time_in_force not in ("day", "gtc", "ioc", "fok", "opg", "cls"):
            raise OmsError("unsupported time_in_force")
        if self.origin == "sandbox" and intent.mode != "sim":
            raise OmsError("sandbox executor requires sim mode")
        if self.origin == "live" and intent.mode == "sim":
            raise OmsError("sim intents require a sandbox executor")
        if portfolio is not None and decision.portfolio_digest != digest(portfolio):
            raise OmsError("portfolio changed since approval")
        if pending and decision.reservation_digest != _reservation_digest(
            tuple(pending)
        ):
            raise OmsError("pending reservations changed since approval")
        if self.kill_switch_engaged():
            raise KillSwitchEngaged("kill switch is engaged")
        if policy is not None:
            if portfolio is None:
                raise OmsError("risk re-evaluation requires the portfolio")
            fresh = evaluate_risk(
                intent, portfolio, policy, now, evidence=evidence, pending=pending
            )
            if not fresh.approved:
                raise OmsError(
                    "risk re-evaluation denied: " + ", ".join(fresh.reasons)
                )
        if (
            equity is not None
            and intent.instrument.asset_class in ("equity", "etf")
            and equity < PDT_EQUITY_THRESHOLD
            and self._would_be_day_trade(intent, now.date())
            and len(self._day_trade_instruments(now.date()))
            >= MAX_DAY_TRADES_IN_WINDOW
        ):
            raise OmsError("PDT: fourth day trade below $25,000 equity")

        client_id = client_order_id(intent, decision)
        existing = self.by_client_order_id(client_id)
        if existing is not None:
            return existing

        order_id = "order-" + client_id.removeprefix("trdr-")
        self.conn.execute(
            """INSERT INTO orders
               (order_id, client_order_id, intent_id, risk_decision_id, instrument_id,
                symbol, side, quantity, order_type, time_in_force, status,
                broker_order_id, filled_quantity, average_price, created_at, updated_at,
                sleeve, horizon, origin)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'market', 'day', 'proposed',
                       NULL, 0, NULL, %s, %s, %s, %s, %s)""",
            (
                order_id,
                client_id,
                intent.intent_id,
                decision.decision_id,
                intent.instrument.instrument_id,
                intent.instrument.symbol,
                intent.side,
                intent.quantity,
                now,
                now,
                intent.sleeve,
                intent.horizon,
                self.origin,
            ),
        )
        self._event(order_id, "proposed", now, {"intent_id": intent.intent_id})
        self._audit(actor, "order.proposed", order_id, {"intent_id": intent.intent_id})
        # Persist the attempt before the external call so a crash cannot lose it.
        self.conn.commit()

        try:
            request = OrderRequest(
                client_order_id=client_id,
                instrument_id=intent.instrument.instrument_id,
                symbol=intent.instrument.symbol,
                side=intent.side,
                quantity=intent.quantity,
                time_in_force=time_in_force,
            )
            broker_order = self.broker.submit(request)
        except Exception as exc:
            self._set_status(
                order_id,
                "unknown",
                detail={"broker_error": type(exc).__name__},
                actor=actor,
                now=self._now(),
            )
            self.conn.commit()
            raise BrokerSubmissionError(order_id) from None

        self._apply_broker_order(order_id, broker_order, actor=actor)
        self.conn.commit()
        return self.get(order_id)

    def apply(
        self,
        broker_order: BrokerOrder,
        *,
        actor: str,
        order_id: str | None = None,
    ) -> OrderRecord:
        if order_id is None:
            row = self.conn.execute(
                "SELECT order_id FROM orders WHERE broker_order_id = %s",
                (broker_order.broker_order_id,),
            ).fetchone()
            if row is None:
                raise KeyError(broker_order.broker_order_id)
            order_id = row[0]
        self._apply_broker_order(order_id, broker_order, actor=actor)
        self.conn.commit()
        return self.get(order_id)

    def cancel(self, order_id: str, *, actor: str) -> OrderRecord:
        order = self.get(order_id)
        if order.status in TERMINAL:
            raise InvalidTransition(f"cannot cancel a {order.status} order")
        if order.broker_order_id is None:
            raise OmsError("order has no broker order id")
        broker_order = self.broker.cancel(order.broker_order_id)
        self._apply_broker_order(order_id, broker_order, actor=actor)
        self.conn.commit()
        return self.get(order_id)

    def get(self, order_id: str) -> OrderRecord:
        row = self.conn.execute(
            f"""SELECT {_ORDER_COLUMNS} FROM orders
                WHERE order_id = %s AND origin = %s""",
            (order_id, self.origin),
        ).fetchone()
        if row is None:
            raise KeyError(order_id)
        return OrderRecord(*row)

    def by_client_order_id(self, client_order_id: str) -> OrderRecord | None:
        row = self.conn.execute(
            f"""SELECT {_ORDER_COLUMNS} FROM orders
                WHERE client_order_id = %s AND origin = %s""",
            (client_order_id, self.origin),
        ).fetchone()
        return OrderRecord(*row) if row is not None else None

    def open_orders(self) -> list[OrderRecord]:
        rows = self.conn.execute(
            f"""SELECT {_ORDER_COLUMNS} FROM orders
                WHERE status NOT IN ('filled', 'cancelled', 'rejected', 'expired')
                  AND origin = %s
                ORDER BY created_at""",
            (self.origin,),
        ).fetchall()
        return [OrderRecord(*row) for row in rows]

    def all_orders(self, *, limit: int = 1000) -> list[OrderRecord]:
        if limit < 1:
            raise ValueError("limit must be positive")
        rows = self.conn.execute(
            f"""SELECT {_ORDER_COLUMNS} FROM orders
                WHERE origin = %s
                ORDER BY created_at DESC LIMIT %s""",
            (self.origin, limit),
        ).fetchall()
        return [OrderRecord(*row) for row in rows]

    def mark_unknown(self, order_id: str, *, reason: str, actor: str) -> OrderRecord:
        """Record that the broker outcome cannot be established."""

        if not reason:
            raise ValueError("reason is required")
        self._set_status(
            order_id, "unknown", detail={"reason": reason}, actor=actor, now=self._now()
        )
        self.conn.commit()
        return self.get(order_id)

    def record_incident(
        self, *, kind: str, severity: str, detail: dict[str, Any], actor: str
    ) -> str:
        if severity not in ("info", "warning", "critical"):
            raise ValueError("severity must be info, warning or critical")
        incident_id = "inc-" + uuid.uuid4().hex[:24]
        self.conn.execute(
            """INSERT INTO incidents (incident_id, kind, severity, detail, created_at)
               VALUES (%s, %s, %s, %s, %s)""",
            (
                incident_id,
                kind,
                severity,
                json.dumps(detail, sort_keys=True, separators=(",", ":"), default=str),
                self._now(),
            ),
        )
        self._audit(
            actor, "incident.opened", incident_id, {"kind": kind, "severity": severity}
        )
        return incident_id

    def kill_switch_engaged(self) -> bool:
        row = self.conn.execute(
            "SELECT engaged FROM kill_switch_state WHERE id = 1"
        ).fetchone()
        if row is None:
            return True
        return bool(row[0])

    def engage_kill_switch(
        self, *, reason: str, actor: str, cancel_open_orders: bool = True
    ) -> int:
        if not reason:
            raise ValueError("reason is required")
        self.conn.execute(
            """UPDATE kill_switch_state
               SET engaged = TRUE, reason = %s, actor = %s, updated_at = %s
               WHERE id = 1""",
            (reason, actor, self._now()),
        )
        self._audit(actor, "kill_switch.engaged", "kill-switch", {"reason": reason})
        self.conn.commit()

        cancelled = 0
        if cancel_open_orders:
            for order in self.open_orders():
                if order.broker_order_id is None:
                    continue
                try:
                    broker_order = self.broker.cancel(order.broker_order_id)
                    self._apply_broker_order(
                        order.order_id, broker_order, actor=actor
                    )
                    self.conn.commit()
                    cancelled += 1
                except Exception:
                    self.conn.rollback()
                    self._audit(
                        actor, "kill_switch.cancel_failed", order.order_id
                    )
                    self.conn.commit()
        return cancelled

    def release_kill_switch(self, *, reason: str, actor: str) -> None:
        if not reason:
            raise ValueError("reason is required")
        self.conn.execute(
            """UPDATE kill_switch_state
               SET engaged = FALSE, reason = %s, actor = %s, updated_at = %s
               WHERE id = 1""",
            (reason, actor, self._now()),
        )
        self._audit(actor, "kill_switch.released", "kill-switch", {"reason": reason})
        self.conn.commit()

    def _day_trade_instruments(self, on: Any) -> set[str]:
        rows = self.conn.execute(
            """SELECT instrument_id FROM orders
               WHERE origin = %s
                 AND status IN ('filled', 'partially_filled')
                 AND (created_at AT TIME ZONE 'UTC')::date = %s
               GROUP BY instrument_id
               HAVING COUNT(DISTINCT CASE
                     WHEN side IN ('buy', 'short') THEN 'open'
                     ELSE 'close' END) = 2""",
            (self.origin, on),
        ).fetchall()
        return {row[0] for row in rows}

    def _would_be_day_trade(self, intent: TradeIntent, on: Any) -> bool:
        if intent.side not in ("sell", "cover"):
            return False
        opening = "buy" if intent.side == "sell" else "short"
        row = self.conn.execute(
            """SELECT 1 FROM orders
               WHERE origin = %s AND instrument_id = %s
                 AND status IN ('filled', 'partially_filled')
                 AND (created_at AT TIME ZONE 'UTC')::date = %s
                 AND side = %s
               LIMIT 1""",
            (self.origin, intent.instrument.instrument_id, on, opening),
        ).fetchone()
        return row is not None

    def _apply_broker_order(
        self, order_id: str, broker_order: BrokerOrder, *, actor: str
    ) -> None:
        row = self.conn.execute(
            """SELECT client_order_id, status FROM orders
               WHERE order_id = %s
               FOR UPDATE""",
            (order_id,),
        ).fetchone()
        if row is None:
            raise KeyError(order_id)
        client_id, current = row
        if broker_order.client_order_id != client_id:
            raise OmsError("broker order does not belong to this order")
        new_status = broker_order.status
        if new_status != current and new_status not in ALLOWED_TRANSITIONS.get(current, frozenset()):
            raise InvalidTransition(f"{current} -> {new_status}")
        if new_status == "filled" and (
            broker_order.filled_quantity <= 0 or broker_order.average_price is None
        ):
            raise OmsError("filled broker order must carry quantity and price")
        if new_status == "partially_filled" and broker_order.filled_quantity <= 0:
            raise OmsError("partial fill must carry a filled quantity")

        now = self._now()
        self.conn.execute(
            """UPDATE orders SET
                   status = %s,
                   broker_order_id = %s,
                   filled_quantity = %s,
                   average_price = %s,
                   updated_at = %s
               WHERE order_id = %s""",
            (
                new_status,
                broker_order.broker_order_id,
                broker_order.filled_quantity,
                broker_order.average_price,
                now,
                order_id,
            ),
        )
        self._event(
            order_id,
            new_status,
            now,
            {
                "broker_order_id": broker_order.broker_order_id,
                "filled_quantity": str(broker_order.filled_quantity),
                "average_price": None
                if broker_order.average_price is None
                else str(broker_order.average_price),
                "detail": broker_order.detail,
            },
            raw_payload_hash=broker_order.payload_hash or None,
        )
        self._audit(actor, f"order.{new_status}", order_id)

        if new_status == "filled" and broker_order.average_price is not None:
            fill_id = "fill-" + hashlib.sha256(
                (
                    broker_order.broker_order_id
                    + ":"
                    + str(broker_order.filled_quantity)
                ).encode()
            ).hexdigest()[:24]
            instrument_id = self.conn.execute(
                "SELECT instrument_id FROM orders WHERE order_id = %s", (order_id,)
            ).fetchone()[0]
            self.conn.execute(
                """INSERT INTO fills
                   (fill_id, order_id, instrument_id, side, quantity, price, fee,
                    slippage, filled_at, origin)
                   SELECT %s, %s, %s, side, %s, %s, %s, %s, %s, %s
                   FROM orders WHERE order_id = %s
                   ON CONFLICT (fill_id) DO NOTHING""",
                (
                    fill_id,
                    order_id,
                    instrument_id,
                    broker_order.filled_quantity,
                    broker_order.average_price,
                    broker_order.fee,
                    broker_order.slippage,
                    now,
                    self.origin,
                    order_id,
                ),
            )

    def _set_status(
        self,
        order_id: str,
        new_status: str,
        *,
        detail: dict[str, Any],
        actor: str,
        now: datetime,
    ) -> None:
        row = self.conn.execute(
            "SELECT status FROM orders WHERE order_id = %s FOR UPDATE", (order_id,)
        ).fetchone()
        if row is None:
            raise KeyError(order_id)
        current = row[0]
        if new_status != current and new_status not in ALLOWED_TRANSITIONS.get(current, frozenset()):
            raise InvalidTransition(f"{current} -> {new_status}")
        self.conn.execute(
            "UPDATE orders SET status = %s, updated_at = %s WHERE order_id = %s",
            (new_status, now, order_id),
        )
        self._event(order_id, new_status, now, detail)
        self._audit(actor, f"order.{new_status}", order_id, detail)

    def _event(
        self,
        order_id: str,
        event_type: str,
        occurred_at: datetime,
        detail: dict[str, Any],
        *,
        raw_payload_hash: str | None = None,
    ) -> None:
        encoded = json.dumps(detail, sort_keys=True, separators=(",", ":"), default=str)
        event_id = "evt-" + hashlib.sha256(
            f"{order_id}:{event_type}:{occurred_at.isoformat()}:{encoded}".encode()
        ).hexdigest()[:32]
        self.conn.execute(
            """INSERT INTO order_events
               (event_id, order_id, event_type, occurred_at, detail, raw_payload_hash)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (event_id) DO NOTHING""",
            (event_id, order_id, event_type, occurred_at, encoded, raw_payload_hash),
        )

    def _audit(
        self,
        actor: str,
        action: str,
        subject: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        self.conn.execute(
            """INSERT INTO audit_log (actor, action, subject, detail, created_at)
               VALUES (%s, %s, %s, %s, %s)""",
            (
                actor,
                action,
                subject,
                json.dumps(detail or {}, sort_keys=True, separators=(",", ":"), default=str),
                self._now(),
            ),
        )

    def _now(self) -> datetime:
        now = self.clock.now()
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise ValueError("clock.now() must be timezone-aware")
        return now


def _validate_approval(
    intent: TradeIntent, decision: RiskDecision, now: datetime
) -> None:
    if not isinstance(intent, TradeIntent):
        raise OmsError("intent must be a TradeIntent")
    if not isinstance(decision, RiskDecision):
        raise OmsError("decision must be a RiskDecision")
    if intent.mode not in ("paper", "live", "sim"):
        raise OmsError("intent mode must be paper, live or sim")
    if decision.mode != intent.mode:
        raise OmsError("decision mode must match intent mode")
    if not decision.approved or decision.reasons:
        raise OmsError("risk decision is not an approval")
    if decision.intent_id != intent.intent_id:
        raise OmsError("risk decision does not belong to the intent")
    if now >= decision.valid_until:
        raise OmsError("approval has expired")
    if now >= intent.expires_at:
        raise OmsError("intent has expired")
    if not intent.instrument.active or not intent.instrument.liquid or intent.instrument.leveraged:
        raise OmsError("instrument is not eligible")
    if decision.intent_digest != digest(intent):
        raise OmsError("intent changed since approval")
