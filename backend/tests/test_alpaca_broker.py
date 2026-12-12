from decimal import Decimal

import pytest

from trdr.broker.alpaca import AlpacaBroker, AlpacaError, map_status
from trdr.broker.base import OrderRequest


class FakeResponse:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, headers=None, json=None, params=None, timeout=None):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": headers or {},
                "json": json,
                "params": dict(params or {}),
            }
        )
        return self.responses.pop(0)


def order_payload(**overrides):
    payload = {
        "id": "ord-1",
        "client_order_id": "c1",
        "status": "accepted",
        "qty": "2",
        "filled_qty": "0",
        "filled_avg_price": None,
    }
    payload.update(overrides)
    return payload


def request(client_order_id="c1"):
    return OrderRequest(
        client_order_id=client_order_id,
        instrument_id="AAPL",
        symbol="AAPL",
        side="buy",
        quantity=Decimal("2"),
    )


def broker(*responses, stage="paper"):
    fake = FakeClient(responses)
    return (
        AlpacaBroker("key", "secret", stage=stage, client=fake),
        fake,
    )


def test_submit_sends_an_idempotent_order_and_maps_status():
    client, fake = broker(FakeResponse(200, order_payload()))
    order = client.submit(request())
    assert order.status == "acknowledged"
    assert order.broker_order_id == "ord-1"
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"].startswith("https://paper-api.alpaca.markets")
    assert call["json"] == {
        "symbol": "AAPL",
        "qty": "2",
        "side": "buy",
        "type": "market",
        "time_in_force": "day",
        "client_order_id": "c1",
    }
    assert call["headers"]["APCA-API-KEY-ID"] == "key"
    assert call["headers"]["APCA-API-SECRET-KEY"] == "secret"


def test_short_order_uses_sell_side_and_position_intent():
    client, fake = broker(FakeResponse(200, order_payload()))
    order = client.submit(
        OrderRequest(
            client_order_id="s1",
            instrument_id="AAPL",
            symbol="AAPL",
            side="short",
            quantity=Decimal("2"),
        )
    )
    body = fake.calls[0]["json"]
    assert body["side"] == "sell"
    assert body["position_intent"] == "sell_short"
    assert order.status == "acknowledged"


def test_duplicate_client_id_is_resolved_by_lookup():
    client, fake = broker(
        FakeResponse(422, {"message": "duplicate"}),
        FakeResponse(200, order_payload(status="new")),
    )
    order = client.submit(request())
    assert order.status == "acknowledged"
    assert fake.calls[1]["method"] == "GET"
    assert fake.calls[1]["url"].endswith("/v2/orders:by_client_order_id")
    assert fake.calls[1]["params"]["client_order_id"] == "c1"


def test_duplicate_client_id_without_a_lookup_is_an_error():
    client, _ = broker(FakeResponse(422, {}), FakeResponse(404, None))
    with pytest.raises(AlpacaError, match="rejected"):
        client.submit(request())


def test_get_missing_order_raises_key_error():
    client, _ = broker(FakeResponse(404, None))
    with pytest.raises(KeyError):
        client.get("ord-1")


def test_cancel_returns_the_post_cancel_state():
    client, fake = broker(
        FakeResponse(204, None),
        FakeResponse(200, order_payload(status="canceled")),
    )
    order = client.cancel("ord-1")
    assert order.status == "cancelled"
    assert fake.calls[0]["method"] == "DELETE"
    assert fake.calls[1]["method"] == "GET"


def test_open_orders_maps_a_list():
    client, _ = broker(
        FakeResponse(
            200,
            [
                order_payload(id="a", client_order_id="c-a"),
                order_payload(id="b", client_order_id="c-b", status="partially_filled", filled_qty="1", filled_avg_price="100.5"),
            ],
        )
    )
    orders = client.open_orders()
    assert [order.broker_order_id for order in orders] == ["a", "b"]
    assert orders[1].status == "partially_filled"
    assert orders[1].average_price == Decimal("100.5")


def test_errors_are_redacted_and_stage_selects_the_endpoint():
    client, fake = broker(FakeResponse(500, None), stage="live")
    with pytest.raises(AlpacaError) as error:
        client.submit(request())
    assert "status 500" in str(error.value)
    assert "secret" not in str(error.value)
    assert fake.calls[0]["url"].startswith("https://api.alpaca.markets")


def test_stage_and_credentials_are_validated():
    with pytest.raises(ValueError, match="stage"):
        AlpacaBroker("key", "secret", stage="production")
    with pytest.raises(ValueError, match="key_id"):
        AlpacaBroker("", "secret")


def test_unknown_broker_status_maps_to_unknown():
    assert map_status("something_new") == "unknown"
    assert map_status("new") == "acknowledged"
    assert map_status("canceled") == "cancelled"
