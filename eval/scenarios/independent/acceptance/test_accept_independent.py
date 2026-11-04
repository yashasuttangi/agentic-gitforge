from datetime import date

from shop.discounts import Coupon
from shop.inventory import Inventory


def test_both_methods_landed() -> None:
    inventory = Inventory()
    inventory.add_stock("pen", 3)
    assert inventory.reserved("pen") == 0
    assert Coupon("X", 5, date(2026, 1, 1)).is_expired(date(2026, 1, 2))
