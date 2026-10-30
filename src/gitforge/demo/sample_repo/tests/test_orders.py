import pytest

from shop.cart import Cart
from shop.inventory import Inventory
from shop.orders import OrderStatus, cancel_order, place_order


def _setup() -> tuple[Cart, Inventory]:
    inv = Inventory()
    inv.add_stock("book", 10)
    cart = Cart()
    cart.add_item("book", 20.0, 2)
    return cart, inv


def test_place_order_reserves_stock_and_prices() -> None:
    cart, inv = _setup()
    order = place_order(cart, inv, "US-CA", discount_percent=10)
    assert inv.available("book") == 8
    assert order.subtotal == 36.0
    assert order.total == 38.61


def test_place_empty_order_fails() -> None:
    with pytest.raises(ValueError):
        place_order(Cart(), Inventory(), "US-CA")


def test_cancel_order_releases_stock() -> None:
    cart, inv = _setup()
    order = place_order(cart, inv, "US-OR")
    cancel_order(order, inv)
    assert order.status is OrderStatus.CANCELLED
    assert inv.available("book") == 10
    with pytest.raises(ValueError):
        cancel_order(order, inv)
