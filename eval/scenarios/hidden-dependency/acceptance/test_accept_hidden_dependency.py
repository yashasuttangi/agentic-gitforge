from shop.cart import Cart
from shop.pricing import round_money


def test_rounding_policy_landed() -> None:
    assert round_money(1.005) == 1.0


def test_average_follows_the_rounding_policy() -> None:
    cart = Cart()
    cart.add_item("a", 1.0, 1)
    cart.add_item("b", 2.0, 2)
    assert cart.average_unit_price() == 1.66
