import pytest

from shop.cart import Cart


def test_add_item_merges_lines() -> None:
    cart = Cart()
    cart.add_item("apple", 0.5, 2)
    cart.add_item("apple", 0.5, 3)
    assert cart.items["apple"].quantity == 5


def test_add_item_rejects_non_positive_quantity() -> None:
    with pytest.raises(ValueError):
        Cart().add_item("apple", 0.5, 0)


def test_subtotal_and_total() -> None:
    cart = Cart()
    cart.add_item("book", 20.0, 2)
    cart.add_item("pen", 1.5, 4)
    assert cart.subtotal() == 46.0
    assert cart.total("US-NY") == 47.84


def test_remove_and_clear() -> None:
    cart = Cart()
    cart.add_item("book", 20.0)
    cart.remove_item("book")
    cart.remove_item("missing")
    assert cart.subtotal() == 0
    cart.add_item("pen", 1.0)
    cart.clear()
    assert not cart.items
