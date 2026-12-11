"""Broker adapter boundary.

An adapter submits already risk-approved orders and reports broker state. It
never sizes positions, evaluates risk, or overrides the OMS journal.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Protocol


Side = Literal["buy", "sell"]

ORDER_STATUSES = frozenset(
    {
        "submitted",
        "acknowledged",
        "partially_filled",
        "filled",
        "cancelled",
        "rejected",
        "expired",
        "unknown",
    }
)


@dataclass(frozen=True)
class OrderRequest:
    client_order_id: str
    instrument_id: str
    symbol: str
    side: Side
    quantity: Decimal
    order_type: str = "market"
    time_in_force: str = "day"

    def __post_init__(self) -> None:
        if not self.client_order_id or not self.instrument_id or not self.symbol:
            raise ValueError("client_order_id, instrument_id and symbol are required")
        if self.side not in ("buy", "sell"):
            raise ValueError("side must be buy or sell")
        if not isinstance(self.quantity, Decimal) or not self.quantity.is_finite():
            raise ValueError("quantity must be an exact decimal")
        if self.quantity <= 0:
            raise ValueError("quantity must be positive")
        if not self.order_type or not self.time_in_force:
            raise ValueError("order_type and time_in_force are required")


@dataclass(frozen=True)
class BrokerOrder:
    broker_order_id: str
    client_order_id: str
    status: str
    quantity: Decimal
    filled_quantity: Decimal = Decimal("0")
    average_price: Decimal | None = None
    payload_hash: str = ""
    detail: str = ""

    def __post_init__(self) -> None:
        if not self.broker_order_id or not self.client_order_id:
            raise ValueError("broker_order_id and client_order_id are required")
        if self.status not in ORDER_STATUSES:
            raise ValueError("unknown broker order status")
        if not isinstance(self.quantity, Decimal) or not self.quantity.is_finite():
            raise ValueError("quantity must be an exact decimal")
        if self.quantity <= 0:
            raise ValueError("quantity must be positive")
        if not isinstance(self.filled_quantity, Decimal) or not self.filled_quantity.is_finite():
            raise ValueError("filled_quantity must be an exact decimal")
        if not Decimal("0") <= self.filled_quantity <= self.quantity:
            raise ValueError("filled_quantity must be within quantity")
        if self.average_price is not None:
            if not isinstance(self.average_price, Decimal) or not self.average_price.is_finite():
                raise ValueError("average_price must be an exact decimal")
            if self.average_price <= 0:
                raise ValueError("average_price must be positive")


class BrokerAdapter(Protocol):
    def submit(self, request: OrderRequest) -> BrokerOrder: ...

    def cancel(self, broker_order_id: str) -> BrokerOrder: ...

    def get(self, broker_order_id: str) -> BrokerOrder: ...

    def open_orders(self) -> list[BrokerOrder]: ...
