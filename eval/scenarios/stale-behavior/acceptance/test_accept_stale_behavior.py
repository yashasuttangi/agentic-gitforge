from shop.cart import Cart
from shop.pricing import apply_discount


def test_fraction_landed() -> None:
    assert apply_discount(200, 0.25) == 150


def test_member_total_works() -> None:
    cart = Cart()
    cart.add_item("book", 20.0, 5)
    assert cart.member_total("US-NY") == 98.8
