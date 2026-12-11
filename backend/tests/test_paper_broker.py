from decimal import Decimal

import pytest

from trdr.broker.base import OrderRequest
from trdr.broker.paper import PaperBroker


def request(client_order_id="c1", symbol="AAPL", quantity="10"):
    return OrderRequest(
        client_order_id=client_order_id,
        instrument_id="AAPL",
        symbol=symbol,
        side="buy",
        quantity=Decimal(quantity),
    )


def broker():
    return PaperBroker(lambda symbol: Decimal("100"))


def test_submit_acknowledges_and_is_idempotent_by_client_id():
    paper = broker()
    first = paper.submit(request())
    second = paper.submit(request())
    assert first.status == "acknowledged"
    assert first.filled_quantity == Decimal("0")
    assert second.broker_order_id == first.broker_order_id
    assert len(paper.open_orders()) == 1


def test_full_fill_sets_average_price_and_becomes_terminal():
    paper = broker()
    order = paper.submit(request())
    filled = paper.fill(order.broker_order_id)
    assert filled.status == "filled"
    assert filled.filled_quantity == Decimal("10")
    assert filled.average_price == Decimal("100")
    assert paper.open_orders() == []
    with pytest.raises(ValueError, match="terminal"):
        paper.fill(order.broker_order_id)


def test_partial_fills_average_weighted_price_then_complete():
    paper = broker()
    order = paper.submit(request(quantity="10"))
    first = paper.fill(order.broker_order_id, quantity="4", price="100")
    assert first.status == "partially_filled"
    second = paper.fill(order.broker_order_id, quantity="6", price="110")
    assert second.status == "filled"
    assert second.average_price == Decimal("106")


def test_cancel_and_reject_are_terminal():
    paper = broker()
    first = paper.submit(request("c1"))
    cancelled = paper.cancel(first.broker_order_id)
    assert cancelled.status == "cancelled"

    second = paper.submit(request("c2"))
    rejected = paper.reject(second.broker_order_id, "broker refused")
    assert rejected.status == "rejected"
    assert rejected.detail == "broker refused"


def test_fill_cannot_exceed_remaining_and_prices_must_be_positive():
    paper = broker()
    order = paper.submit(request(quantity="5"))
    with pytest.raises(ValueError, match="remaining"):
        paper.fill(order.broker_order_id, quantity="6")
    with pytest.raises(ValueError, match="positive"):
        paper.fill(order.broker_order_id, quantity="1", price="0")


def test_short_and_cover_requests_are_supported():
    paper = broker()
    short = OrderRequest(
        client_order_id="s1",
        instrument_id="AAPL",
        symbol="AAPL",
        side="short",
        quantity=Decimal("10"),
    )
    assert short.broker_side == "sell"
    assert short.position_intent == "sell_short"
    order = paper.submit(short)
    assert order.client_order_id == "s1"

    cover = OrderRequest(
        client_order_id="c1",
        instrument_id="AAPL",
        symbol="AAPL",
        side="cover",
        quantity=Decimal("10"),
    )
    assert cover.broker_side == "buy"
    assert cover.position_intent == "buy_to_cover"


def test_fill_records_fee_and_slippage():
    paper = broker()
    order = paper.submit(request())
    filled = paper.fill(order.broker_order_id, fee="1.5", slippage="0.25")
    assert filled.fee == Decimal("1.5")
    assert filled.slippage == Decimal("0.25")
