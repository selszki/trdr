"""Broker reconciliation: the broker is the source of truth for orders.

On startup and periodically, fetch each open OMS order from the broker and
apply the result. An order the broker does not know becomes ``unknown``;
an unexplained difference (including a broker order the OMS never recorded)
opens an incident and, by default, engages the kill switch.
"""

from __future__ import annotations

from dataclasses import dataclass

from trdr.broker.base import BrokerAdapter
from trdr.oms import OrderManager


@dataclass(frozen=True)
class ReconciliationReport:
    checked: int
    updated: int
    drift: tuple[str, ...]
    incident_id: str | None
    paused: bool


class Reconciler:
    def __init__(self, oms: OrderManager, broker: BrokerAdapter):
        self.oms = oms
        self.broker = broker

    def reconcile(
        self, *, actor: str = "reconciler", pause_on_drift: bool = True
    ) -> ReconciliationReport:
        updated = 0
        drift: list[str] = []
        open_orders = self.oms.open_orders()

        for order in open_orders:
            if order.broker_order_id is None:
                drift.append(f"{order.order_id}: order has no broker id")
                continue
            try:
                broker_order = self.broker.get(order.broker_order_id)
            except KeyError:
                self.oms.mark_unknown(
                    order.order_id, reason="broker order not found", actor=actor
                )
                updated += 1
                continue
            except Exception:
                drift.append(f"{order.order_id}: broker unavailable")
                continue
            if (
                broker_order.status != order.status
                or broker_order.filled_quantity != order.filled_quantity
            ):
                try:
                    self.oms.apply(broker_order, actor=actor)
                    updated += 1
                except Exception:
                    drift.append(f"{order.order_id}: invalid broker transition")

        known = {
            order.broker_order_id
            for order in self.oms.all_orders()
            if order.broker_order_id is not None
        }
        try:
            broker_open = self.broker.open_orders()
        except Exception:
            broker_open = []
            drift.append("broker open-order lookup unavailable")
        for broker_order in broker_open:
            if broker_order.broker_order_id not in known:
                drift.append(
                    f"{broker_order.broker_order_id}: broker order not in OMS"
                )

        incident_id = None
        paused = False
        if drift:
            incident_id = self.oms.record_incident(
                kind="reconciliation_drift",
                severity="critical",
                detail={"drift": list(drift)},
                actor=actor,
            )
            if pause_on_drift:
                self.oms.engage_kill_switch(
                    reason="reconciliation drift", actor=actor
                )
                paused = True
        self.oms.conn.commit()
        return ReconciliationReport(
            checked=len(open_orders),
            updated=updated,
            drift=tuple(drift),
            incident_id=incident_id,
            paused=paused,
        )
