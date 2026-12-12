"""Deterministic in-memory paper broker for tests and the sandbox.

No network, no randomness: fills happen only when the caller triggers them at a
price the caller supplies (or the configured price function returns).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from trdr.broker.base import BrokerOrder, OrderRequest


TERMINAL = frozenset({"filled", "cancelled", "rejected", "expired"})


@dataclass
class _PaperOrder:
    request: OrderRequest
    broker_order_id: str
    status: str
    filled_quantity: Decimal
    average_price: Decimal | None
    fee: Decimal = Decimal("0")
    slippage: Decimal = Decimal("0")


class PaperBroker:
    def __init__(self, price_for: Callable[[str], Decimal]):
        if not callable(price_for):
            raise ValueError("price_for must be callable")
        self._price_for = price_for
        self._orders: dict[str, _PaperOrder] = {}
        self._by_client: dict[str, str] = {}

    def submit(self, request: OrderRequest) -> BrokerOrder:
        if request.client_order_id in self._by_client:
            return self.get(self._by_client[request.client_order_id])
        broker_order_id = "paper-" + hashlib.sha256(
            request.client_order_id.encode()
        ).hexdigest()[:20]
        self._orders[broker_order_id] = _PaperOrder(
            request=request,
            broker_order_id=broker_order_id,
            status="acknowledged",
            filled_quantity=Decimal("0"),
            average_price=None,
        )
        self._by_client[request.client_order_id] = broker_order_id
        return self.get(broker_order_id)

    def fill(
        self,
        broker_order_id: str,
        *,
        quantity: Any | None = None,
        price: Any | None = None,
        fee: Any = Decimal("0"),
        slippage: Any = Decimal("0"),
    ) -> BrokerOrder:
        order = self._get_internal(broker_order_id)
        if order.status in TERMINAL:
            raise ValueError("order is already terminal")
        remaining = order.request.quantity - order.filled_quantity
        qty = remaining if quantity is None else _decimal(quantity, "quantity")
        if qty <= 0 or qty > remaining:
            raise ValueError("fill quantity must be within the remaining quantity")
        unit_price = (
            _decimal(self._price_for(order.request.symbol), "price")
            if price is None
            else _decimal(price, "price")
        )
        if unit_price <= 0:
            raise ValueError("fill price must be positive")
        fee_value = _decimal(fee, "fee")
        slippage_value = _decimal(slippage, "slippage")
        if fee_value < 0 or slippage_value < 0:
            raise ValueError("fee and slippage must not be negative")
        previous_value = (order.average_price or Decimal("0")) * order.filled_quantity
        order.filled_quantity += qty
        order.average_price = (previous_value + unit_price * qty) / order.filled_quantity
        order.fee += fee_value
        order.slippage += slippage_value
        order.status = (
            "filled" if order.filled_quantity == order.request.quantity else "partially_filled"
        )
        return self.get(broker_order_id)

    def cancel(self, broker_order_id: str) -> BrokerOrder:
        order = self._get_internal(broker_order_id)
        if order.status in TERMINAL:
            raise ValueError("order is already terminal")
        order.status = "cancelled"
        return self.get(broker_order_id)

    def reject(self, broker_order_id: str, detail: str = "rejected") -> BrokerOrder:
        order = self._get_internal(broker_order_id)
        if order.status in TERMINAL:
            raise ValueError("order is already terminal")
        order.status = "rejected"
        return BrokerOrder(
            broker_order_id=order.broker_order_id,
            client_order_id=order.request.client_order_id,
            status="rejected",
            quantity=order.request.quantity,
            filled_quantity=order.filled_quantity,
            average_price=order.average_price,
            payload_hash=_payload_hash(order),
            detail=detail,
            fee=order.fee,
            slippage=order.slippage,
        )

    def get(self, broker_order_id: str) -> BrokerOrder:
        order = self._get_internal(broker_order_id)
        return BrokerOrder(
            broker_order_id=order.broker_order_id,
            client_order_id=order.request.client_order_id,
            status=order.status,
            quantity=order.request.quantity,
            filled_quantity=order.filled_quantity,
            average_price=order.average_price,
            payload_hash=_payload_hash(order),
            fee=order.fee,
            slippage=order.slippage,
        )

    def open_orders(self) -> list[BrokerOrder]:
        return [
            self.get(order.broker_order_id)
            for order in self._orders.values()
            if order.status not in TERMINAL
        ]

    def _get_internal(self, broker_order_id: str) -> _PaperOrder:
        try:
            return self._orders[broker_order_id]
        except KeyError:
            raise KeyError(broker_order_id) from None


def _payload_hash(order: _PaperOrder) -> str:
    canonical = json.dumps(
        {
            "broker_order_id": order.broker_order_id,
            "client_order_id": order.request.client_order_id,
            "status": order.status,
            "quantity": str(order.request.quantity),
            "filled_quantity": str(order.filled_quantity),
            "average_price": None if order.average_price is None else str(order.average_price),
            "fee": str(order.fee),
            "slippage": str(order.slippage),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _decimal(value: Any, name: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an exact decimal")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{name} must be an exact decimal") from None
    if not result.is_finite():
        raise ValueError(f"{name} must be finite")
    return result
