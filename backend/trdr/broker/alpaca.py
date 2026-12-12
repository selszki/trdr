"""Alpaca trading adapter (paper or live, chosen explicitly).

Speaks the Alpaca Trading API over an injectable httpx client. The caller must
state the stage; there is no implicit paper-to-live switch, and credentials are
never included in an error message.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from trdr.broker.base import BrokerOrder, OrderRequest


PAPER_BASE_URL = "https://paper-api.alpaca.markets"
LIVE_BASE_URL = "https://api.alpaca.markets"

STATUS_MAP = {
    "new": "acknowledged",
    "accepted": "acknowledged",
    "pending_new": "submitted",
    "pending_cancel": "submitted",
    "pending_replace": "submitted",
    "replaced": "submitted",
    "partially_filled": "partially_filled",
    "filled": "filled",
    "canceled": "cancelled",
    "cancelled": "cancelled",
    "expired": "expired",
    "done_for_day": "expired",
    "rejected": "rejected",
    "stopped": "rejected",
    "suspended": "rejected",
}


class AlpacaError(RuntimeError):
    """A redacted Alpaca failure."""


def map_status(raw: Any) -> str:
    return STATUS_MAP.get(str(raw), "unknown")


class AlpacaBroker:
    def __init__(
        self,
        key_id: str,
        secret_key: str,
        *,
        stage: str = "paper",
        base_url: str | None = None,
        client: httpx.Client | None = None,
        timeout: float = 15.0,
    ):
        if not key_id or not secret_key:
            raise ValueError("Alpaca key_id and secret_key are required")
        if stage not in ("paper", "live"):
            raise ValueError("stage must be paper or live")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self._stage = stage
        self._key_id = key_id
        self._secret_key = secret_key
        self._base_url = (
            base_url
            or (PAPER_BASE_URL if stage == "paper" else LIVE_BASE_URL)
        ).rstrip("/")
        self._client = client
        self._timeout = timeout

    def submit(self, request: OrderRequest) -> BrokerOrder:
        body = {
            "symbol": request.symbol,
            "qty": str(request.quantity),
            "side": request.broker_side,
            "type": request.order_type,
            "time_in_force": request.time_in_force,
            "client_order_id": request.client_order_id,
        }
        if request.position_intent is not None:
            body["position_intent"] = request.position_intent
        response = self._request("POST", "/v2/orders", json_body=body)
        if response.status_code == 422:
            existing = self.get_by_client_order_id(request.client_order_id)
            if existing is not None:
                return existing
            raise AlpacaError("Alpaca rejected the order")
        if response.status_code >= 400:
            raise AlpacaError(
                f"Alpaca order submission failed with status {response.status_code}"
            )
        return self._order(response.json())

    def get(self, broker_order_id: str) -> BrokerOrder:
        response = self._request("GET", f"/v2/orders/{broker_order_id}")
        if response.status_code == 404:
            raise KeyError(broker_order_id)
        if response.status_code >= 400:
            raise AlpacaError(
                f"Alpaca order lookup failed with status {response.status_code}"
            )
        return self._order(response.json())

    def get_by_client_order_id(self, client_order_id: str) -> BrokerOrder | None:
        response = self._request(
            "GET",
            "/v2/orders:by_client_order_id",
            params={"client_order_id": client_order_id},
        )
        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            raise AlpacaError(
                f"Alpaca order lookup failed with status {response.status_code}"
            )
        return self._order(response.json())

    def cancel(self, broker_order_id: str) -> BrokerOrder:
        response = self._request("DELETE", f"/v2/orders/{broker_order_id}")
        if response.status_code == 404:
            raise KeyError(broker_order_id)
        if response.status_code >= 400:
            raise AlpacaError(
                f"Alpaca cancel failed with status {response.status_code}"
            )
        return self.get(broker_order_id)

    def open_orders(self) -> list[BrokerOrder]:
        response = self._request(
            "GET", "/v2/orders", params={"status": "open", "limit": 500}
        )
        if response.status_code >= 400:
            raise AlpacaError(
                f"Alpaca open-order lookup failed with status {response.status_code}"
            )
        payload = response.json()
        records = payload.get("orders") if isinstance(payload, dict) else payload
        if not isinstance(records, list):
            raise AlpacaError("Alpaca returned an unexpected order list")
        return [self._order(record) for record in records]

    def _order(self, payload: Any) -> BrokerOrder:
        if not isinstance(payload, dict):
            raise AlpacaError("Alpaca returned an unexpected order payload")
        try:
            broker_order_id = str(payload["id"])
            client_order_id = str(payload["client_order_id"])
            quantity = Decimal(str(payload["qty"]))
        except (KeyError, InvalidOperation):
            raise AlpacaError("Alpaca order payload is missing fields") from None
        filled_raw = payload.get("filled_qty")
        average_raw = payload.get("filled_avg_price")
        try:
            filled = Decimal(str(filled_raw if filled_raw not in (None, "") else "0"))
            average = (
                None
                if average_raw in (None, "")
                else Decimal(str(average_raw))
            )
        except InvalidOperation:
            raise AlpacaError("Alpaca order payload has a non-numeric fill") from None
        return BrokerOrder(
            broker_order_id=broker_order_id,
            client_order_id=client_order_id,
            status=map_status(payload.get("status")),
            quantity=quantity,
            filled_quantity=filled,
            average_price=average,
            payload_hash=_payload_hash(payload),
            detail=str(payload.get("status")),
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> httpx.Response:
        headers = {
            "APCA-API-KEY-ID": self._key_id,
            "APCA-API-SECRET-KEY": self._secret_key,
            "Accept": "application/json",
        }
        url = f"{self._base_url}{path}"
        try:
            if self._client is not None:
                return self._client.request(
                    method,
                    url,
                    headers=headers,
                    json=json_body,
                    params=params,
                    timeout=self._timeout,
                )
            return httpx.request(
                method,
                url,
                headers=headers,
                json=json_body,
                params=params,
                timeout=self._timeout,
            )
        except httpx.HTTPError:
            raise AlpacaError("Alpaca request failed") from None


def _payload_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(canonical.encode()).hexdigest()
