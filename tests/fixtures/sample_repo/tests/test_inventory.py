import pytest

from shop.inventory import Inventory, OutOfStockError


def test_reserve_and_release() -> None:
    inv = Inventory()
    inv.add_stock("book", 5)
    inv.reserve("book", 3)
    assert inv.available("book") == 2
    inv.release("book", 3)
    assert inv.available("book") == 5


def test_reserve_beyond_stock_fails() -> None:
    inv = Inventory()
    inv.add_stock("book", 1)
    with pytest.raises(OutOfStockError):
        inv.reserve("book", 2)
