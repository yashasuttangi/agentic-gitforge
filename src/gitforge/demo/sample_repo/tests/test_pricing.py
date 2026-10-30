import pytest

from shop.pricing import apply_discount, calculate_price, calculate_tax, round_money


def test_round_money() -> None:
    assert round_money(1.005) == 1.01


def test_apply_discount() -> None:
    assert apply_discount(200, 25) == 150


def test_apply_discount_rejects_out_of_range() -> None:
    with pytest.raises(ValueError):
        apply_discount(100, 120)


def test_calculate_price_with_discount() -> None:
    assert calculate_price(10.0, 3, discount_percent=10) == 27.0


def test_calculate_price_rejects_negative_quantity() -> None:
    with pytest.raises(ValueError):
        calculate_price(10.0, -1)


def test_calculate_tax() -> None:
    assert calculate_tax(100.0, "US-CA") == 7.25
    with pytest.raises(KeyError):
        calculate_tax(100.0, "MARS")
