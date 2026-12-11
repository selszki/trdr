"""Broker adapter boundary.

An adapter submits already risk-approved orders and reports broker state. It
never sizes positions, evaluates risk, or overrides the OMS journal.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Protocol


Side = Literal["buy", "sell", "short", "cover"]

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
    position_intent: str | None = None

    def __post_init__(self) -> None:
        if not self.client_order_id or not self.instrument_id or not self.symbol:
            raise ValueError("client_order_id, instrument_id and symbol are required")
        if self.side not in ("buy", "sell", "short", "cover"):
            raise ValueError("side must be buy, sell, short or cover")
        if self.position_intent is None:
            if self.side == "short":
                object.__setattr__(self, "position_intent", "sell_short")
            elif self.side == "cover":
                object.__setattr__(self, "position_intent", "buy_to_cover")
        if self.position_intent not in (
            None,
            "buy",
            "sell",
            "sell_short",
            "buy_to_cover",
        ):
            raise ValueError("unsupported position_intent")
        if not isinstance(self.quantity, Decimal) or not self.quantity.is_finite():
            raise ValueError("quantity must be an exact decimal")
        if self.quantity <= 0:
            raise ValueError("quantity must be positive")
        if not self.order_type or not self.time_in_force:
            raise ValueError("order_type and time_in_force are required")


    @property
    def broker_side(self) -> str:
        return {"short": "sell", "cover": "buy"}.get(self.side, self.side)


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
    fee: Decimal = Decimal("0")
    slippage: Decimal = Decimal("0")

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
        for name, value in (("fee", self.fee), ("slippage", self.slippage)):
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ValueError(f"{name} must be an exact decimal")
            if value < 0:
                raise ValueError(f"{name} must not be negative")


class BrokerAdapter(Protocol):
    def submit(self, request: OrderRequest) -> BrokerOrder: ...

    def cancel(self, broker_order_id: str) -> BrokerOrder: ...

    def get(self, broker_order_id: str) -> BrokerOrder: ...

    def open_orders(self) -> list[BrokerOrder]: ...
