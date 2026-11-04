from shop.cart import Cart
from shop.pricing import calculate_price


def test_rename_landed() -> None:
    assert calculate_price(10.0, 3, discount=10) == 27.0


def test_discounted_subtotal_works() -> None:
    cart = Cart()
    cart.add_item("book", 20.0, 2)
    cart.add_item("pen", 1.5, 4)
    assert cart.discounted_subtotal(50) == 23.0
